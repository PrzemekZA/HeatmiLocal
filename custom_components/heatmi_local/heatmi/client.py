"""Heatmi session coordinator and control operations."""

import asyncio
import base64
import logging
import time

from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from .collector import HeatPumpResponseCollector, HeatPumpResponseTimeout
from .decoders.basic import HeatPumpBasicDecoder
from .decoders.configuration import HeatPumpConfigurationDecoder
from .decoders.system_status import HeatPumpSystemStatusDecoder
from .decoders.module_status import HeatPumpModuleStatusDecoder, HeatPumpModuleStatusError
from .dictionary_resolver import HeatmiDictionaryResolver
from .dictionary import HeatmiDictionaryVersionError
from .dictionary_overrides import HeatmiDictionaryOverrides
from .dictionary_storage import HeatmiDictionaryStorageError
from .device import TuyaConnectionError, TuyaSendLockTimeoutError
from .parameter_write_policy import HeatmiParameterWritePolicy
from .request_queue import (
    HeatmiRequestQueue,
    HeatmiRequestPriority as Priority,
    HeatmiRequestCancelledError,
    HeatmiRequestTimeoutError,
)
from .requests import HeatmiRequestBuilder as Builder
from .state import HeatmiConnectionStatus, HeatmiState
from .error_messages import safe_error_message
from .exceptions import (
    HeatmiNotReadyError,
    HeatmiControlValidationError,
    HeatmiControlConfirmationError,
    HeatmiAuthenticationError,
    HeatmiConnectionRejectedError,
    HeatmiUnsupportedDeviceError,
)

_LOGGER = logging.getLogger(__name__)


class _VerifiedParameterMismatch(HeatmiControlConfirmationError):
    """A fresh readback verified a different value for the same parameter."""


@dataclass(slots=True)
class _ControlOperation:
    """One logical control, independent of the lifetime of a TCP session."""

    name: str
    execute: Callable[[int], Awaitable[None]]
    max_attempts: int
    result: asyncio.Future[None]
    deadline: float | None = None
    attempts: int = 0
    generation: int = 0
    suspended: bool = False
    recovering: bool = False
    expiry: asyncio.TimerHandle | None = None


@dataclass(slots=True)
class _ReadStatistics:
    """Aggregate executed reads, excluding time spent waiting in the queue."""

    completed: int = 0
    failed: int = 0
    cancelled: int = 0
    total_success_seconds: float = 0.0
    max_success_seconds: float = 0.0

    def snapshot(self) -> dict:
        return {
            "completed": self.completed,
            "failed": self.failed,
            "cancelled": self.cancelled,
            "mean_success_seconds": self.total_success_seconds / self.completed if self.completed else None,
            "max_success_seconds": self.max_success_seconds if self.completed else None,
        }


class HeatmiClient:
    """Own one device connection; all methods use one event loop."""

    CONTROL_OPERATION_TIMEOUT = 300.0
    RECONNECT_DELAYS = (2, 5, 10, 30, 60)
    BASIC_SYNC_TIMEOUT = 30.0
    BASIC_REPORT_TIMEOUT = 60.0
    BASIC_REPORT_CHECK_INTERVAL = 5.0
    BASIC_RECOVERY_RESPONSE_TIMEOUT = 10.0
    BASIC_RECOVERY_RETRY_INTERVAL = 60.0
    BASIC_RECOVERY_RECONNECT_COOLDOWN = 300.0
    BASIC_REPORT_SECTIONS = (("zone1", 106), ("zone2", 108), ("dhw", 110))

    DHW_CONFIRMATION_TIMEOUT = 10.0
    DHW_MAX_WRITE_ATTEMPTS = 3
    DHW_CONFIRMATION_CHECK_INTERVAL = 0.1

    ZONE_CONFIRMATION_TIMEOUT = 10.0
    ZONE_MAX_WRITE_ATTEMPTS = 3
    ZONE_CONFIRMATION_CHECK_INTERVAL = 0.1

    PARAMETER_MAX_WRITE_ATTEMPTS = 3
    PARAMETER_CONFIRMATION_DELAY = 1.0
    ZONE_LIMITS_TIMEOUT = 20.0
    ZONE_LIMITS_CHECK_INTERVAL = 0.1

    def __init__(self, device, dictionary_storage, overrides_storage):

        self.device = device
        self.dictionary_storage = dictionary_storage
        self.overrides_storage = overrides_storage

        self.state = HeatmiState()
        self.queue = HeatmiRequestQueue()
        self.collector = HeatPumpResponseCollector()

        self.resolver = None
        self.overrides_error = False

        self._task = None
        self._lock = asyncio.Lock()

        self._lost = asyncio.Event()
        self._basic = asyncio.Event()
        self._basic_report_times: dict[str, tuple[int, float]] = {}
        self._basic_report_received = asyncio.Event()
        self._basic_recovery_not_before = 0.0
        self._basic_report_counts = {section: 0 for section, _ in self.BASIC_REPORT_SECTIONS}
        self._basic_timeout_counts = dict.fromkeys(self._basic_report_counts, 0)
        self._basic_recovery_counts = dict.fromkeys(("attempts", "restored", "send_lock_timeouts", "interrupted", "reconnect_requests"), 0)
        self._read_statistics = {kind: _ReadStatistics() for kind in ("configuration", "system_status", "module_status", "parameter_group")}
        self._response_timeouts = 0
        self._partial_response_timeouts = 0
        self._missing_response_types: dict[int, int] = {}
        self._module_full_fallbacks = 0
        self._session_failure_reason: str | None = None
        self._last_session_failure_reason: str | None = None
        self._session_failure_counts: dict[str, int] = {}

        self._error = None
        self._terminal_error: HeatmiConnectionRejectedError | None = None
        self._active_tx = None
        self._active_response_types = frozenset()
        self._active_group_index = None
        self._active_module_full_response = False
        self._module_baseline_session: int | None = None
        self._module_baseline: frozenset[tuple[int, int, int]] = frozenset()
        self._module_full_only_session: int | None = None

        self._external = set()
        self._external_task = None

        self._recent: OrderedDict[int, None] = OrderedDict()
        self._recent_external: OrderedDict[int, None] = OrderedDict()
        self._zone_limits_transitions = {}
        self._parameter_refresh_in_progress = False
        self._successful_sessions = 0
        self._ended_sessions = 0
        self._ready_since = None
        self._total_ready_seconds = 0.0
        self._failed_reads = 0
        self._failed_controls = 0
        self._write_attempts = 0
        self._write_retries = 0
        self._control_write_count = 0
        self._active_control: _ControlOperation | None = None
        self._executing_control: _ControlOperation | None = None
        self._recovery_enabled = False
        self._cleanup_failed = False
        self._configuration_failed_session: int | None = None

    @property
    def connection_statistics(self):
        """Return in-memory statistics for synchronized sessions."""
        current = 0.0 if self._ready_since is None else time.monotonic() - self._ready_since
        return {
            "successful_sessions": self._successful_sessions,
            "ended_sessions": self._ended_sessions,
            "current_ready_seconds": current,
            "total_ready_seconds": self._total_ready_seconds + current,
        }

    @property
    def operation_statistics(self):
        """Count executed operations, not individual queue waiters."""
        return {
            "failed_reads": self._failed_reads,
            "failed_controls": self._failed_controls,
            "write_attempts": self._write_attempts,
            "write_retries": self._write_retries,
        }

    @property
    def communication_details(self) -> dict:
        """Return a bounded, detached snapshot of communication diagnostics."""
        now = time.monotonic()
        basic = {}
        for section, dps in self.BASIC_REPORT_SECTIONS:
            report = self._basic_report_times.get(section)
            age = None
            if self.state.is_connected and not self._lost.is_set() and report is not None and report[0] == self.state.session_id:
                age = max(0.0, now - report[1])
            basic[section] = {
                "dps_id": dps,
                "reports_received": self._basic_report_counts[section],
                "watchdog_timeouts": self._basic_timeout_counts[section],
                "last_report_age_seconds": age,
            }
        return {
            "basic_reports": basic,
            "basic_recovery": dict(self._basic_recovery_counts),
            "basic_recovery_cooldown_remaining_seconds": max(0.0, self._basic_recovery_not_before - now),
            "read_operations": {kind: stats.snapshot() for kind, stats in self._read_statistics.items()},
            "response_timeouts": self._response_timeouts,
            "partial_response_timeouts": self._partial_response_timeouts,
            "missing_response_types": {f"0x{kind:02X}": count for kind, count in sorted(self._missing_response_types.items())},
            "module_values_only_fallbacks": self._module_full_fallbacks,
            "last_session_failure_reason": self._last_session_failure_reason,
            "session_failures_by_reason": dict(self._session_failure_counts),
        }

    @staticmethod
    def _failure_reason(error: BaseException) -> str:
        """Classify errors without exposing exception messages or credentials."""
        if isinstance(error, HeatmiAuthenticationError):
            return "authentication_failed"
        if isinstance(error, HeatmiUnsupportedDeviceError):
            return "unsupported_device"
        if isinstance(error, HeatPumpResponseTimeout):
            return "response_timeout"
        if isinstance(error, (TimeoutError, HeatmiRequestTimeoutError)):
            return "timeout"
        if isinstance(error, ConnectionRefusedError):
            return "connection_refused"
        if isinstance(error, asyncio.IncompleteReadError):
            return "connection_eof"
        if isinstance(error, (OSError, TuyaConnectionError)):
            return "connection_io"
        if isinstance(error, (ValueError, TypeError)):
            return "invalid_data"
        return "other"

    def _record_session_failure(self, error: BaseException) -> None:
        reason = self._failure_reason(self._terminal_error) if self._terminal_error is not None else (self._session_failure_reason or self._failure_reason(error))
        self._last_session_failure_reason = reason
        self._session_failure_counts[reason] = self._session_failure_counts.get(reason, 0) + 1

    async def _run_control(self, operation):
        context = self._executing_control
        self._control_write_count = context.attempts if context is not None else 0
        try:
            return await operation()
        except (Exception, asyncio.CancelledError):
            if context is None:
                self._failed_controls += 1
            raise
        finally:
            self._control_write_count = 0

    def _used_write_attempts(self) -> int:
        context = self._executing_control
        return context.attempts if context is not None else 0

    def _recovering_control(self) -> bool:
        context = self._executing_control
        return context is not None and context.recovering

    def _ensure_write_budget(self) -> None:
        context = self._executing_control
        if context is None:
            return
        if context.deadline is None or asyncio.get_running_loop().time() >= context.deadline:
            raise HeatmiRequestTimeoutError("Control operation timed out.")
        if context.attempts >= context.max_attempts:
            raise HeatmiControlConfirmationError("Control write attempts exhausted.")

    async def _send_control(self, request):
        self._ensure_write_budget()
        # Count before sending: an interrupted transmission may reach the device.
        if self._control_write_count:
            self._write_retries += 1
        self._control_write_count += 1
        self._write_attempts += 1
        context = self._executing_control
        if context is not None:
            context.attempts += 1
        try:
            await self.device.set_dps(request.dps_id, request.payload)
        except TuyaSendLockTimeoutError:
            # Contention alone is not proof of a disconnected device.
            raise
        except (TuyaConnectionError, OSError) as error:
            if self._recovery_enabled and not self._lost.is_set():
                self._on_error(error)
            raise

    @staticmethod
    def _observe_control_result(result: asyncio.Future) -> None:
        if not result.cancelled():
            result.exception()

    def _finish_control(self, context: _ControlOperation, error: Exception | None = None) -> None:
        if context.result.done():
            return
        if context.expiry is not None:
            context.expiry.cancel()
            context.expiry = None
        context.suspended = False
        if self._active_control is context:
            self._active_control = None
        if error is None:
            context.result.set_result(None)
        else:
            if context.deadline is not None:
                self._failed_controls += 1
            if isinstance(error, HeatmiRequestTimeoutError):
                _LOGGER.error("Heatmi control operation timed out.")
            context.result.set_exception(error)

    def _expire_suspended_control(self, context: _ControlOperation) -> None:
        if context.suspended:
            self._finish_control(context, HeatmiRequestTimeoutError("Control operation timed out while reconnecting."))

    def _suspend_control(self, context: _ControlOperation) -> bool:
        if (
            not self._recovery_enabled
            or not self._lost.is_set()
            or context.deadline is None
            or asyncio.get_running_loop().time() >= context.deadline
        ):
            return False
        context.suspended = True
        if context.expiry is None:
            context.expiry = asyncio.get_running_loop().call_at(context.deadline, self._expire_suspended_control, context)
        _LOGGER.warning("Active Heatmi control interrupted; will verify after reconnect.")
        return True

    def _control_segment_done(self, context: _ControlOperation, generation: int, waiter: asyncio.Future) -> None:
        # Always observe the queue result, even if an old segment completed late.
        if waiter.cancelled():
            if context.deadline is not None:
                # Cancelling the caller's queue waiter does not cancel an
                # already running control. Its segment owns the result.
                return
            error = HeatmiRequestCancelledError("Control request cancelled.")
        else:
            error = waiter.exception()
        if generation != context.generation or context.result.done() or context.suspended:
            return
        self._finish_control(context, error)

    def _enqueue_control_segment(self, context: _ControlOperation, session_id: int) -> asyncio.Future:
        context.generation += 1
        generation = context.generation
        waiter = self.queue.submit(context.name, lambda: self._execute_control_segment(context, session_id), Priority.CONTROL)
        waiter.add_done_callback(lambda future: self._control_segment_done(context, generation, future))
        return waiter

    async def _submit_control(self, name: str, execute: Callable[[int], Awaitable[None]], max_attempts: int, session_id: int) -> None:
        self._ensure_control_ready(session_id)
        result = asyncio.get_running_loop().create_future()
        result.add_done_callback(self._observe_control_result)
        context = _ControlOperation(name, execute, max_attempts, result)
        waiter = self._enqueue_control_segment(context, session_id)
        try:
            # Await the initial queue waiter directly, so caller cancellation
            # immediately removes its interest in a still-pending command.
            await waiter
        except asyncio.CancelledError:
            if context.deadline is None:
                result.cancel()
            raise
        except Exception:
            # The segment or its completion callback forwards the exception
            # to the logical result, unless the operation was suspended.
            pass
        # Any later segments belong to the same logical operation. Caller
        # cancellation must not cancel an already started control.
        await asyncio.shield(result)

    async def _execute_control_segment(self, context: _ControlOperation, session_id: int) -> None:
        if context.result.done():
            return
        self._ensure_control_ready(session_id)
        if self._active_control is not None and self._active_control is not context:
            raise HeatmiNotReadyError("An interrupted control must be resolved first.")

        loop = asyncio.get_running_loop()
        if context.deadline is None:
            context.deadline = loop.time() + self.CONTROL_OPERATION_TIMEOUT
        elif loop.time() >= context.deadline:
            error = HeatmiRequestTimeoutError("Control operation timed out before resuming.")
            self._finish_control(context, error)
            raise error

        context.recovering = context.suspended
        context.suspended = False
        if context.expiry is not None:
            context.expiry.cancel()
            context.expiry = None
        self._active_control = context
        self._executing_control = context
        timeout = asyncio.timeout_at(context.deadline)

        try:
            async with timeout:
                await self._run_control(lambda: context.execute(session_id))
                if loop.time() >= context.deadline:
                    raise HeatmiRequestTimeoutError("Control operation timed out.")
        except asyncio.CancelledError:
            if not self._suspend_control(context):
                if loop.time() >= context.deadline or (self.queue.is_running and not self._lost.is_set()):
                    # The queue's execution timeout may fire just before the
                    # logical deadline on the initial segment.
                    error = HeatmiRequestTimeoutError("Control operation timed out.")
                else:
                    error = HeatmiRequestCancelledError("Control request cancelled.")
                self._finish_control(context, error)
                # Do not keep using a transport with an interrupted operation.
                if self._recovery_enabled and not self._lost.is_set():
                    self._on_error(ConnectionError("Active control interrupted."))
            raise
        except Exception as error:
            if timeout.expired() or isinstance(error, HeatmiRequestTimeoutError):
                failure = HeatmiRequestTimeoutError("Control operation timed out.")
                if self._recovery_enabled and not self._lost.is_set():
                    self._on_error(failure)
                self._finish_control(context, failure)
                raise failure from error
            if not self._suspend_control(context):
                self._finish_control(context, error)
            raise
        else:
            self._finish_control(context)
        finally:
            self._executing_control = None

    def _resume_control(self, session_id: int) -> None:
        context = self._active_control
        if context is None or not context.suspended:
            return
        if context.deadline is None or asyncio.get_running_loop().time() >= context.deadline:
            self._expire_suspended_control(context)
            return
        # Submit synchronously before publishing the ready state. The new
        # session's synchronization has already completed; the queue worker
        # cannot start this segment until the event loop next yields.
        self._enqueue_control_segment(context, session_id)

    def _record_session_end(self):
        if self._ready_since is not None:
            self._total_ready_seconds += time.monotonic() - self._ready_since
            self._ready_since = None
            self._ended_sessions += 1

    async def start(self):

        async with self._lock:

            if self._task is not None and not self._task.done():
                return
            if self._cleanup_failed:
                raise RuntimeError("Previous Heatmi session shutdown could not be verified.")

            dictionary = await self.dictionary_storage.load()
            self.overrides_error = False
            try:
                overrides = await self.overrides_storage.load()
            except (HeatmiDictionaryStorageError, HeatmiDictionaryVersionError):
                # Preserve the stored user names; only use a temporary empty overlay.
                self.overrides_error = True
                overrides = HeatmiDictionaryOverrides(device_id=dictionary.device_id)
                _LOGGER.warning("User dictionary unavailable; original names will be used.")

            self.resolver = HeatmiDictionaryResolver(dictionary, overrides)

            self.state.set_dictionary_resolver(self.resolver)

            self._task = asyncio.create_task(self._run(), name="heatmi-client")
            _LOGGER.info("Heatmi client started.")

    async def stop(self):

        async with self._lock:

            cancellation = None

            try:
                if self._task is not None:
                    self._recovery_enabled = False
                    self._task.cancel()
                    completion = asyncio.gather(self._task, return_exceptions=True)

                    while not completion.done():
                        try:
                            await asyncio.shield(completion)
                        except asyncio.CancelledError as error:
                            cancellation = error

                    result = completion.result()[0]

                    if isinstance(result, BaseException) and not isinstance(result, asyncio.CancelledError):
                        if cancellation is None:
                            raise result
                        _LOGGER.error("Heatmi worker shutdown failed (%s)", type(result).__name__)

            finally:
                self._task = None
                self.state.set_disconnected(self.state.session_id)

            if cancellation is not None:
                raise cancellation

    def _publish_connection_failure(self, reconnecting: bool = False) -> None:
        if self._terminal_error is not None:
            status = HeatmiConnectionStatus.AUTHENTICATION_FAILED if isinstance(self._terminal_error, HeatmiAuthenticationError) else HeatmiConnectionStatus.UNSUPPORTED_DEVICE
            self.state.set_connection_failure(self.state.session_id, status, safe_error_message(self._terminal_error))
        else:
            self.state.set_disconnected(self.state.session_id, self._error, reconnecting)

    def _on_error(self, error):
        if self._session_failure_reason is None:
            self._session_failure_reason = self._failure_reason(error)
        if isinstance(error, HeatmiConnectionRejectedError):
            self._terminal_error = type(error)(safe_error_message(error))
            self._recovery_enabled = False
        self._error = safe_error_message(error)
        self._record_session_end()
        self._lost.set()
        self._publish_connection_failure(True)

    def _on_dps(self, response):

        if self._lost.is_set() or not self.state.is_connected:
            return

        rejection = getattr(self.device, "query_rejection", None)
        if isinstance(rejection, HeatmiAuthenticationError):
            self._on_error(rejection)
            return

        session = self.state.session_id

        try:

            basic = HeatPumpBasicDecoder.decode_dps(response)

            if self.state.update_basic(basic, session):
                now = time.monotonic()
                for section, _ in self.BASIC_REPORT_SECTIONS:
                    if getattr(basic, section) is not None:
                        self._basic_report_times[section] = (session, now)
                        self._basic_report_counts[section] += 1
                self._basic_report_received.set()

            if self.state.zone1.available and self.state.dhw.available:

                self._basic.set()

        except ValueError:

            _LOGGER.warning("Invalid basic report")

        # Only collect pages belonging to our active transaction.
        # Unknown parameter reports trigger a fresh group read,
        # not a partial merge.

        for key, value in response.get("dps", {}).items():

            try:

                dps = int(key)

                if not 118 <= dps <= 123 or not isinstance(value, str):
                    continue

                data = base64.b64decode(value, validate=True)

                if len(data) < 9 or not data[4] or data[5] >= data[4]:
                    continue

                # An optional module response is normal and carries no required data.
                if data[6] == Builder.RESPONSE_MODULE_ADDITIONAL:
                    continue

                tx = int.from_bytes(data[:4], "big")

                if tx == self._active_tx:
                    response_type = data[6]
                    if (
                        response_type == Builder.RESPONSE_MODULE_DEFINITIONS
                        and self._active_response_types == frozenset((Builder.RESPONSE_MODULE_VALUES,))
                    ):
                        # Some firmware may ignore values-only and send a full response.
                        self._active_module_full_response = True
                        continue
                    group_matches = (
                        self._active_group_index is None
                        or response_type not in (Builder.RESPONSE_PARAMETER_NAMES, Builder.RESPONSE_PARAMETER_VALUES)
                        or data[7] == self._active_group_index
                    )
                    if response_type in self._active_response_types and group_matches:
                        self.collector.process_page(dps, data)
                        continue

                    _LOGGER.warning(
                        "Possible transaction collision: tx=%08X, response_type=%s, group=%s",
                        tx, response_type, data[7],
                    )

                if tx not in self._recent:

                    self._remember_external_transaction(tx)

                    if data[6] != 5:
                        continue

                    self._external.add(data[7])

                    if self.state.is_ready and (
                        self._external_task is None
                        or self._external_task.done()
                    ):

                        self._external_task = asyncio.create_task(self._refresh_external())

            except (ValueError, TypeError):

                _LOGGER.debug("Invalid response page")

    def _expire_basic_reports(self, session: int) -> None:
        """Invalidate only received sections that have stopped reporting."""
        if self._lost.is_set() or not self.state.is_ready or self.state.session_id != session:
            return

        now = time.monotonic()
        for section, dps in self.BASIC_REPORT_SECTIONS:
            report = self._basic_report_times.get(section)
            if report is None or report[0] != session:
                continue
            if now - report[1] < self.BASIC_REPORT_TIMEOUT or not getattr(self.state, section).available:
                continue
            if self.state.set_section_error(section, "Basic DPS report timeout.", session):
                self._basic_timeout_counts[section] += 1
                _LOGGER.warning("Basic DPS %d report timeout; %s data unavailable.", dps, section)

    def _all_basic_reports_stale(self, session: int) -> bool:
        """Recover only when all previously reporting sections have gone silent."""
        if self._lost.is_set() or not self.state.is_ready or self.state.session_id != session:
            return False
        reports = {
            section: timestamp
            for section, (report_session, timestamp) in self._basic_report_times.items()
            if report_session == session
        }
        # Zone 2 is optional. Do not recover based on a single known section
        # or on sections that have never provided a valid report this session.
        if not {"zone1", "dhw"}.issubset(reports):
            return False
        now = time.monotonic()
        return all(now - timestamp >= self.BASIC_REPORT_TIMEOUT for timestamp in reports.values())

    async def _recover_basic_reports(self, session: int) -> None:
        """Attempt one read-only DPS query before reconnecting a silent session."""
        async def probe():
            # The request may have waited behind a control or transaction.
            if not self._all_basic_reports_stale(session) or time.monotonic() < self._basic_recovery_not_before:
                return
            self._basic_recovery_not_before = time.monotonic() + self.BASIC_RECOVERY_RETRY_INTERVAL
            self._basic_report_received.clear()
            self._basic_recovery_counts["attempts"] += 1
            _LOGGER.info("All basic DPS reports are stale; requesting current DPS.")
            try:
                await self.device.get_dps()
                if self._all_basic_reports_stale(session):
                    await asyncio.wait_for(self._basic_report_received.wait(), self.BASIC_RECOVERY_RESPONSE_TIMEOUT)
            except asyncio.CancelledError:
                self._basic_recovery_counts["interrupted"] += 1
                raise
            except TuyaSendLockTimeoutError:
                self._basic_recovery_counts["send_lock_timeouts"] += 1
                # No query was sent. Let normal transport handling continue.
                _LOGGER.debug("Basic DPS recovery postponed: send lock timeout.")
                return
            except (TimeoutError, OSError, TuyaConnectionError) as error:
                _LOGGER.debug("Basic DPS recovery query failed (%s).", type(error).__name__)

            # A single fresh valid report is enough to avoid reconnecting;
            # other sections remain unavailable until their own reports return.
            # The device may also have reported a transport/authentication error.
            if not self._all_basic_reports_stale(session):
                if self.state.is_ready and not self._lost.is_set() and self.state.session_id == session:
                    self._basic_recovery_counts["restored"] += 1
                    _LOGGER.info("Basic DPS reports recovered without reconnecting.")
                else:
                    self._basic_recovery_counts["interrupted"] += 1
                return
            self._basic_recovery_not_before = time.monotonic() + self.BASIC_RECOVERY_RECONNECT_COOLDOWN
            self._basic_recovery_counts["reconnect_requests"] += 1
            self._session_failure_reason = "basic_dps_recovery_failed"
            _LOGGER.warning("Basic DPS recovery failed; reconnecting Heatmi session.")
            self._on_error(ConnectionError("Basic DPS recovery failed."))

        if self._all_basic_reports_stale(session) and time.monotonic() >= self._basic_recovery_not_before:
            # Prioritize controls and confirmations, but not routine polling.
            # Sending and waiting are serialized with the other read operations.
            await self.queue.execute("basic_dps_recovery", probe, Priority.EXTERNAL_CHANGE, key="basic_dps_recovery")

    async def _watch_basic_reports(self, session: int) -> None:
        """Expire stale sections and schedule at most one recovery per session."""
        recovery = None
        try:
            while not self._lost.is_set() and self.state.is_connected and self.state.session_id == session:
                self._expire_basic_reports(session)
                if recovery is not None and recovery.done():
                    await recovery
                    recovery = None
                if recovery is None and self._all_basic_reports_stale(session) and time.monotonic() >= self._basic_recovery_not_before:
                    recovery = asyncio.create_task(self._recover_basic_reports(session), name="heatmi-basic-recovery")
                await asyncio.sleep(self.BASIC_REPORT_CHECK_INTERVAL)
        finally:
            if recovery is not None:
                recovery.cancel()
                await asyncio.gather(recovery, return_exceptions=True)

    async def _refresh_external(self):

        while self._external and self.state.is_ready:

            index = self._external.pop()

            if not self.resolver.dictionary.has_parameter_group(index):
                continue

            try:

                await self.read_parameter_group(index, Priority.EXTERNAL_CHANGE, require_fresh=True)

            except Exception:

                _LOGGER.warning("External group refresh failed")

    def _create_transaction_id(self, transaction_type):
        """Generate a transaction ID not used by an active or recent exchange."""

        for _ in range(32):
            transaction_id = Builder.create_transaction_id(transaction_type)

            if (
                transaction_id == self._active_tx
                or transaction_id in self._recent
                or transaction_id in self._recent_external
            ):
                continue

            return transaction_id

        raise RuntimeError("Unable to generate a unique transaction ID.")

    def _remember_transaction(self, transaction_id):

        if transaction_id is None:
            return

        if transaction_id in self._recent:
            return

        if len(self._recent) >= 1024:

            self._recent.popitem(last=False)

        self._recent[transaction_id] = None

    def _remember_external_transaction(self, transaction_id):
        if transaction_id is None or transaction_id in self._recent_external:
            return

        if len(self._recent_external) >= 1024:
            self._recent_external.popitem(last=False)

        self._recent_external[transaction_id] = None

    async def _exchange(self, requests, decode):

        tx = requests[0].transaction_id

        types = tuple(t for request in requests for t in request.response_types)
        group_index = None
        for request in requests:
            if Builder.RESPONSE_PARAMETER_NAMES in request.response_types or Builder.RESPONSE_PARAMETER_VALUES in request.response_types:
                group_index = request.data[7]
                break

        self._active_tx = tx
        self._active_response_types = frozenset(types)
        self._active_group_index = group_index
        self._active_module_full_response = False

        try:

            for i, request in enumerate(requests):

                if i:

                    await asyncio.sleep(1)

                await self.device.set_dps(request.dps_id, request.payload)

            try:
                await self.collector.wait_for_responses(tx, types, timeout=30)
            except HeatPumpResponseTimeout as error:
                self._response_timeouts += 1
                if any(self.collector.get_pages(tx, kind) for kind in types):
                    self._partial_response_timeouts += 1
                for kind in dict.fromkeys(error.missing_types):
                    if kind in types:
                        self._missing_response_types[kind] = self._missing_response_types.get(kind, 0) + 1
                raise

            if self._lost.is_set():

                raise ConnectionError("Connection lost")

            return decode(tx)

        finally:

            self._active_tx = None
            self._active_response_types = frozenset()
            self._active_group_index = None
            self._active_module_full_response = False

            self.collector.remove_transaction(tx)

            self._remember_transaction(tx)

    async def _commit(self, dictionary):

        await self.dictionary_storage.save(dictionary)

        if self._lost.is_set():

            raise ConnectionError("Connection lost")

        self.resolver.replace_dictionary(dictionary)

        self.state.notify_dictionary_changed()

    # ------------------------------------------------------------------
    # Configuration definitions
    # ------------------------------------------------------------------

    async def _definitions(self):

        dictionary = self.resolver.dictionary.clone()

        configuration = await self._exchange(
            Builder.configuration_definitions(transaction_id=self._create_transaction_id(Builder.TRANSACTION_CONFIGURATION)),
            lambda tx: HeatPumpConfigurationDecoder.decode(
                self.collector, tx
            ),
        )

        dictionary.update_configuration_definitions(configuration)

        await self._commit(dictionary)

    # ------------------------------------------------------------------
    # Configuration parameter groups
    # ------------------------------------------------------------------

    async def _group(self, index, force_full=False):

        dictionary = self.resolver.dictionary.clone()

        session = self.state.session_id

        if not force_full and dictionary.has_parameter_group(index):

            try:

                values = await self._exchange(
                    (Builder.parameter_group(index, True, transaction_id=self._create_transaction_id(Builder.TRANSACTION_CONFIGURATION)),),
                    lambda tx: HeatPumpConfigurationDecoder.decode_parameter_group_values(
                        self.collector,
                        tx,
                        index,
                        dictionary.configuration,
                    ),
                )

            except (ValueError, TimeoutError):

                values = None

        else:

            values = None

        if values is None:

            values = await self._exchange(
                (Builder.parameter_group(index, transaction_id=self._create_transaction_id(Builder.TRANSACTION_CONFIGURATION)),),
                lambda tx: HeatPumpConfigurationDecoder.decode_parameter_group(
                    self.collector,
                    tx,
                    index,
                    dictionary.configuration.configuration,
                ),
            )

            dictionary.update_parameter_group(index, values)

            await self._commit(dictionary)

        self.state.update_parameter_group(index, values, session)

        return values

    # ------------------------------------------------------------------
    # System status
    # ------------------------------------------------------------------

    async def _system(self):

        dictionary = self.resolver.dictionary.clone()

        session = self.state.session_id

        def decode(tx):

            values = HeatPumpSystemStatusDecoder.decode(self.collector, tx)

            enums = HeatPumpSystemStatusDecoder.decode_system_status_enums(
                self.collector, tx
            )

            return values, enums

        values, enums = await self._exchange(
            (Builder.system_status(transaction_id=self._create_transaction_id(Builder.TRANSACTION_STATUS)),),
            decode,
        )

        dictionary.update_system_status_definitions(values, enums)

        if (
            not self.resolver.dictionary.has_system_status_definitions
            or dictionary.system_status != self.resolver.dictionary.system_status
        ):

            await self._commit(dictionary)

        self.state.update_system_status(values, session)

        return values

    # ------------------------------------------------------------------
    # Module status
    # ------------------------------------------------------------------

    @staticmethod
    def _module_signature(values):
        """Compare reported IDs and numeric formats, not definition-only IDs or live flags."""
        return frozenset((item.id, item.precision, item.unit_code) for item in values)

    def _ensure_module_session(self, session):
        if self._lost.is_set() or not self.state.is_connected or self.state.session_id != session:
            raise ConnectionError("Connection lost")

    async def _module(self):
        dictionary = self.resolver.dictionary.clone()
        session = self.state.session_id

        # A successful full read in this session establishes which definitions
        # actually have values. Some definitions (e.g. BAK) have no value record.
        if (
            self._module_baseline_session == session
            and self._module_full_only_session != session
            and self._module_baseline
            and dictionary.has_module_status_definitions
        ):
            def decode_values(tx):
                if self._active_module_full_response:
                    raise HeatPumpModuleStatusError("Module returned definitions to a values-only request.")
                values = HeatPumpModuleStatusDecoder.decode_values_only(self.collector, tx, dictionary.module_status)
                if self._module_signature(values) != self._module_baseline:
                    raise HeatPumpModuleStatusError("Module status values differ from the full read.")
                return values

            try:
                values = await self._exchange(
                    (Builder.module_status(transaction_id=self._create_transaction_id(Builder.TRANSACTION_STATUS), values_only=True),),
                    decode_values,
                )
            except (HeatPumpResponseTimeout, HeatPumpModuleStatusError) as error:
                self._ensure_module_session(session)
                # Do not keep probing a potentially unsupported mode every cycle.
                self._module_full_only_session = session
                self._module_full_fallbacks += 1
                _LOGGER.debug("Module values-only read failed (%s); using full reads for this session.", type(error).__name__)
            else:
                self._ensure_module_session(session)
                self.state.update_module_status(values, session)
                return values

        def decode(tx):
            return (
                HeatPumpModuleStatusDecoder.decode(self.collector, tx),
                HeatPumpModuleStatusDecoder.decode_module_status_definitions(self.collector, tx),
            )

        values, definitions = await self._exchange(
            (Builder.module_status(transaction_id=self._create_transaction_id(Builder.TRANSACTION_STATUS)),),
            decode,
        )
        self._ensure_module_session(session)
        dictionary.update_module_status_definitions(definitions)

        if (
            not self.resolver.dictionary.has_module_status_definitions
            or dictionary.module_status != self.resolver.dictionary.module_status
        ):
            await self._commit(dictionary)

        self._ensure_module_session(session)
        if self.state.update_module_status(values, session):
            self._module_baseline_session = session
            self._module_baseline = self._module_signature(values) if all(item.id in definitions for item in values) else frozenset()

        return values

    # ------------------------------------------------------------------
    # Public read operations
    # ------------------------------------------------------------------

    async def _read(self, section, operation, priority, *, require_fresh: bool = False):

        if not self.state.is_connected or self._lost.is_set():

            raise ConnectionError("Heatmi is disconnected")

        session = self.state.session_id

        async def run():

            if not self.state.is_connected or self._lost.is_set() or self.state.session_id != session:
                raise HeatmiNotReadyError("Heatmi read belongs to an inactive session.")

            kind = "parameter_group" if section.startswith(self.state.PARAMETER_GROUP_PREFIX) else section
            stats = self._read_statistics.get(kind)
            started = time.monotonic()
            try:
                result = await operation()

            except (Exception, asyncio.CancelledError) as error:
                self._failed_reads += 1
                if stats is not None:
                    if isinstance(error, asyncio.CancelledError):
                        stats.cancelled += 1
                    else:
                        stats.failed += 1

                if section != "configuration" and not isinstance(error, asyncio.CancelledError):
                    self.state.set_section_error(section, safe_error_message(error), session)
                raise
            else:
                if stats is not None:
                    elapsed = max(0.0, time.monotonic() - started)
                    stats.completed += 1
                    stats.total_success_seconds += elapsed
                    stats.max_success_seconds = max(stats.max_success_seconds, elapsed)
                return result

        return await self.queue.execute(section, run, priority, key=section, require_fresh=require_fresh)

    async def read_system_status(self, priority=Priority.MANUAL_REFRESH):

        return await self._read(
            self.state.SECTION_SYSTEM_STATUS,
            self._system,
            priority,
        )

    async def read_module_status(self, priority=Priority.MANUAL_REFRESH):

        return await self._read(
            self.state.SECTION_MODULE_STATUS,
            self._module,
            priority,
        )

    async def read_parameter_group(self, index, priority=Priority.MANUAL_REFRESH, *, require_fresh: bool = False):

        return await self._read(
            self.state.parameter_group_section(index),
            lambda: self._group(index),
            priority,
            require_fresh=require_fresh,
        )

    async def refresh_all_parameter_groups(self) -> None:
        """Refresh all configuration groups sequentially in the current session."""

        session_id = self.state.session_id
        self._ensure_control_ready(session_id)

        if self._parameter_refresh_in_progress:
            raise RuntimeError("Configuration parameter refresh is already in progress.")

        self._parameter_refresh_in_progress = True

        try:
            if self.resolver is None:
                raise HeatmiNotReadyError("Configuration dictionary is not available.")

            indices = tuple(group.index for group in self.resolver.dictionary.configuration.configuration.groups)
            if not indices:
                raise HeatmiNotReadyError("Configuration parameter groups are not available.")

            errors = []

            for index in indices:
                self._ensure_control_ready(session_id)

                try:
                    await self.read_parameter_group(index, Priority.MANUAL_REFRESH, require_fresh=True)
                except Exception as error:
                    self._ensure_control_ready(session_id)
                    errors.append(error)
                    _LOGGER.warning("Manual refresh of parameter group %s failed (%s)", index, type(error).__name__)

                self._ensure_control_ready(session_id)

            if errors:
                raise ExceptionGroup("Configuration parameter refresh failed for one or more groups.", errors)

        finally:
            self._parameter_refresh_in_progress = False

    # ------------------------------------------------------------------
    # Common control operations
    # ------------------------------------------------------------------

    def _ensure_control_ready(self, session_id: int) -> None:
        """Verify that control operations are allowed."""

        if (
            not self.state.is_ready
            or self._lost.is_set()
            or self.state.session_id != session_id
        ):

            raise HeatmiNotReadyError(
                "Heatmi client is not ready for control operations."
            )

    # ------------------------------------------------------------------
    # DHW control
    # ------------------------------------------------------------------

    def _get_dhw_control_state(self, session_id: int):
        """Return the current available DHW state."""

        self._ensure_control_ready(session_id)

        section = self.state.dhw

        if not section.available or section.data is None:

            raise HeatmiNotReadyError(
                "DHW state is not available."
            )

        if section.session_id != session_id:

            raise HeatmiNotReadyError(
                "DHW state belongs to a previous session."
            )

        return section.data

    @staticmethod
    def _validate_dhw_temperature(temperature: int, dhw) -> None:
        """Validate temperature against current DHW limits."""

        if not isinstance(temperature, int) or isinstance(temperature, bool):

            raise HeatmiControlValidationError(
                "DHW temperature must be an integer."
            )

        minimum = dhw.min_temperature
        maximum = dhw.max_temperature

        if not 0 <= minimum <= maximum <= 0xFFFF:

            raise HeatmiControlValidationError(
                "Invalid DHW temperature limits reported by the heat pump."
            )

        if not minimum <= temperature <= maximum:

            raise HeatmiControlValidationError(
                f"DHW temperature must be between {minimum} and {maximum} °C."
            )

    async def _wait_for_dhw_confirmation(
        self,
        enabled: bool,
        temperature: int,
        previous_update,
        session_id: int,
    ) -> None:
        """Wait for a new DPS 110 report confirming the command."""

        try:

            async with asyncio.timeout(self.DHW_CONFIRMATION_TIMEOUT):

                while True:

                    dhw = self._get_dhw_control_state(session_id)

                    section = self.state.dhw

                    if (
                        section.last_updated is not None
                        and section.last_updated != previous_update
                        and dhw.enabled == enabled
                        and dhw.target_temperature == temperature
                    ):

                        return

                    await asyncio.sleep(self.DHW_CONFIRMATION_CHECK_INTERVAL)

        except TimeoutError as error:

            raise HeatmiControlConfirmationError(
                f"DHW change not confirmed: "
                f"enabled={enabled}, temperature={temperature} °C."
            ) from error

    async def _execute_dhw_control(
        self,
        enabled: bool | None,
        temperature: int | None,
        session_id: int,
    ) -> None:
        """Execute a DHW command inside the request queue."""

        dhw = self._get_dhw_control_state(session_id)

        if self._recovering_control() and (
            (enabled is None or dhw.enabled == enabled)
            and (temperature is None or dhw.target_temperature == temperature)
        ):
            return

        requested_enabled = (
            dhw.enabled if enabled is None else enabled
        )

        requested_temperature = (
            dhw.target_temperature if temperature is None else temperature
        )

        if not isinstance(requested_enabled, bool):

            raise HeatmiControlValidationError(
                "Current DHW enabled state is unknown."
            )

        self._validate_dhw_temperature(requested_temperature, dhw)

        # Do not send a command if both values are already correct.

        if (
            dhw.enabled == requested_enabled
            and dhw.target_temperature == requested_temperature
        ):

            return

        self._ensure_write_budget()
        for attempt in range(self._used_write_attempts() + 1, self.DHW_MAX_WRITE_ATTEMPTS + 1):

            dhw = self._get_dhw_control_state(session_id)

            self._validate_dhw_temperature(requested_temperature, dhw)

            # The previous command may have been confirmed after timeout.

            if (
                dhw.enabled == requested_enabled
                and dhw.target_temperature == requested_temperature
            ):

                return

            previous_update = self.state.dhw.last_updated

            request = Builder.set_dhw(requested_enabled, requested_temperature)

            _LOGGER.debug(
                "Sending DHW command: enabled=%s, temperature=%s, attempt=%s",
                requested_enabled,
                requested_temperature,
                attempt,
            )

            await self._send_control(request)

            try:

                await self._wait_for_dhw_confirmation(
                    requested_enabled,
                    requested_temperature,
                    previous_update,
                    session_id,
                )

                _LOGGER.debug("DHW command confirmed.")

                return

            except HeatmiControlConfirmationError:

                self._ensure_control_ready(session_id)

                if attempt >= self.DHW_MAX_WRITE_ATTEMPTS:

                    raise

                _LOGGER.warning(
                    "DHW command not confirmed. Retrying (%s/%s).",
                    attempt + 1,
                    self.DHW_MAX_WRITE_ATTEMPTS,
                )

    async def _queue_dhw_control(
        self,
        enabled: bool | None,
        temperature: int | None,
    ) -> None:
        """Submit a DHW control operation without deduplication."""

        session_id = self.state.session_id

        self._ensure_control_ready(session_id)

        await self._submit_control(
            "control:dhw",
            lambda session: self._execute_dhw_control(enabled, temperature, session),
            self.DHW_MAX_WRITE_ATTEMPTS,
            session_id,
        )

    # ------------------------------------------------------------------
    # Public DHW control operations
    # ------------------------------------------------------------------

    async def set_dhw_enabled(self, enabled: bool) -> None:
        """Enable or disable DHW without changing its target temperature."""

        if not isinstance(enabled, bool):

            raise HeatmiControlValidationError(
                "DHW enabled must be a boolean."
            )

        await self._queue_dhw_control(enabled, None)

    async def set_dhw_temperature(self, temperature: int) -> None:
        """Change DHW target temperature without changing its enabled state."""

        if not isinstance(temperature, int) or isinstance(temperature, bool):

            raise HeatmiControlValidationError(
                "DHW temperature must be an integer."
            )

        await self._queue_dhw_control(None, temperature)

    async def set_dhw(self, enabled: bool, temperature: int) -> None:
        """Change DHW enabled state and target temperature together."""

        if not isinstance(enabled, bool):

            raise HeatmiControlValidationError(
                "DHW enabled must be a boolean."
            )

        if not isinstance(temperature, int) or isinstance(temperature, bool):

            raise HeatmiControlValidationError(
                "DHW temperature must be an integer."
            )

        await self._queue_dhw_control(enabled, temperature)

    # ------------------------------------------------------------------
    # Heating zone control
    # ------------------------------------------------------------------

    @staticmethod
    def _validate_zone_number(zone_number: int) -> None:
        if type(zone_number) is not int or zone_number not in (1, 2):
            raise HeatmiControlValidationError("Zone number must be 1 or 2.")

    def _get_zone_control_state(self, zone_number, session_id):
        self._ensure_control_ready(session_id)
        section = self.state.get_zone(zone_number)
        if not section.available or section.data is None or section.session_id != session_id:
            raise HeatmiNotReadyError(f"Zone {zone_number} state is not available.")
        return section.data

    def _validate_zone_temperature(self, zone_number, temperature, zone):
        if type(temperature) is not int or not -32768 <= temperature <= 32767:
            raise HeatmiControlValidationError("Zone temperature must be a signed 16-bit integer.")
        if not self.state.is_zone_temperature_writable(zone_number):
            raise HeatmiControlValidationError(f"Zone {zone_number} temperature is not writable.")
        if not zone.min_temperature <= temperature <= zone.max_temperature:
            raise HeatmiControlValidationError(
                f"Zone {zone_number} temperature must be between {zone.min_temperature} and {zone.max_temperature} °C."
            )

    async def _wait_for_zone_confirmation(self, zone_number, enabled, temperature, previous_update, session_id):
        try:
            async with asyncio.timeout(self.ZONE_CONFIRMATION_TIMEOUT):
                while True:
                    zone = self._get_zone_control_state(zone_number, session_id)
                    section = self.state.get_zone(zone_number)
                    if (
                        section.last_updated is not None
                        and section.last_updated != previous_update
                        and zone.enabled == enabled
                        and (temperature is None or zone.target_temperature == temperature)
                    ):
                        return
                    await asyncio.sleep(self.ZONE_CONFIRMATION_CHECK_INTERVAL)
        except TimeoutError as error:
            raise HeatmiControlConfirmationError(f"Zone {zone_number} change not confirmed.") from error

    async def _wait_for_zone_limits(self, zone_number, session_id):
        """Require fresh, mode-consistent limits after a local curve transition."""
        self._ensure_control_ready(session_id)
        transition = self._zone_limits_transitions.get(zone_number)
        if transition is None:
            return
        transition_session, previous_update, curve_active = transition
        if transition_session != session_id:
            self._zone_limits_transitions.pop(zone_number, None)
            return
        if curve_active is None:
            raise HeatmiControlConfirmationError("Heating curve outcome is unknown; refresh or reconnect before changing temperature.")
        try:
            async with asyncio.timeout(self.ZONE_LIMITS_TIMEOUT):
                while True:
                    zone = self._get_zone_control_state(zone_number, session_id)
                    section = self.state.get_zone(zone_number)
                    minimum, maximum = zone.min_temperature, zone.max_temperature
                    if (
                        section.last_updated is not None
                        and section.last_updated != previous_update
                        and type(minimum) is int and type(maximum) is int
                        and (minimum == maximum if curve_active else minimum < maximum)
                    ):
                        self._zone_limits_transitions.pop(zone_number, None)
                        return
                    await asyncio.sleep(self.ZONE_LIMITS_CHECK_INTERVAL)
        except TimeoutError as error:
            raise HeatmiControlConfirmationError(f"Zone {zone_number} limits not confirmed after heating curve change.") from error

    async def _execute_zone_control(self, zone_number, enabled, temperature, session_id):
        if self._recovering_control():
            zone = self._get_zone_control_state(zone_number, session_id)
            if (enabled is None or zone.enabled == enabled) and (temperature is None or zone.target_temperature == temperature):
                return
        if temperature is not None:
            await self._wait_for_zone_limits(zone_number, session_id)
        self._ensure_write_budget()
        for attempt in range(self._used_write_attempts() + 1, self.ZONE_MAX_WRITE_ATTEMPTS + 1):
            zone = self._get_zone_control_state(zone_number, session_id)
            requested_enabled = zone.enabled if enabled is None else enabled
            requested_temperature = zone.target_temperature if temperature is None else temperature

            if type(requested_enabled) is not bool:
                raise HeatmiControlValidationError("Zone enabled state is unknown.")
            if temperature is not None:
                self._validate_zone_temperature(zone_number, temperature, zone)
            if type(requested_temperature) is not int or not -32768 <= requested_temperature <= 32767:
                raise HeatmiControlValidationError("Zone target temperature is invalid.")

            if zone.enabled == requested_enabled and (temperature is None or zone.target_temperature == temperature):
                return

            previous_update = self.state.get_zone(zone_number).last_updated
            request = Builder.set_zone(zone_number, requested_enabled, requested_temperature)
            _LOGGER.debug(
                "Sending zone %s command: enabled=%s, temperature=%s, attempt=%s",
                zone_number, requested_enabled, requested_temperature, attempt,
            )
            await self._send_control(request)

            try:
                await self._wait_for_zone_confirmation(
                    zone_number, requested_enabled, temperature, previous_update, session_id
                )
                _LOGGER.debug("Zone %s command confirmed.", zone_number)
                return
            except HeatmiControlConfirmationError:
                self._ensure_control_ready(session_id)
                if attempt >= self.ZONE_MAX_WRITE_ATTEMPTS:
                    raise
                _LOGGER.warning("Zone %s command not confirmed. Retrying.", zone_number)

    async def _queue_zone_control(self, zone_number, enabled, temperature):
        self._validate_zone_number(zone_number)
        session_id = self.state.session_id
        self._ensure_control_ready(session_id)

        await self._submit_control(
            f"control:zone:{zone_number}",
            lambda session: self._execute_zone_control(zone_number, enabled, temperature, session),
            self.ZONE_MAX_WRITE_ATTEMPTS,
            session_id,
        )

    async def set_zone_enabled(self, zone_number: int, enabled: bool) -> None:
        """Enable or disable a zone while preserving its current target."""
        if type(enabled) is not bool:
            raise HeatmiControlValidationError("Zone enabled must be a boolean.")
        await self._queue_zone_control(zone_number, enabled, None)

    async def set_zone_temperature(self, zone_number: int, temperature: int) -> None:
        """Change a zone target while preserving its enabled state."""
        if type(temperature) is not int:
            raise HeatmiControlValidationError("Zone temperature must be an integer.")
        await self._queue_zone_control(zone_number, None, temperature)

    async def set_zone(self, zone_number: int, enabled: bool, temperature: int) -> None:
        """Change a zone enabled state and target together."""
        if type(enabled) is not bool:
            raise HeatmiControlValidationError("Zone enabled must be a boolean.")
        if type(temperature) is not int:
            raise HeatmiControlValidationError("Zone temperature must be an integer.")
        await self._queue_zone_control(zone_number, enabled, temperature)

    # ------------------------------------------------------------------
    # Configuration parameter control
    # ------------------------------------------------------------------

    async def _read_parameter_group_for_control(
        self,
        group_index: int,
        session_id: int,
        force_full: bool = False,
    ):
        """Read a parameter group directly inside a control operation."""

        self._ensure_control_ready(session_id)

        section_name = self.state.parameter_group_section(group_index)

        try:

            values = await self._group(group_index, force_full=force_full)

            self._ensure_control_ready(session_id)

            section = self.state.get_parameter_group(group_index)

            if (
                not section.available
                or section.data is None
                or section.session_id != session_id
            ):

                raise HeatmiNotReadyError(
                    "Parameter group is not available after refresh."
                )

            return values

        except Exception as error:

            self.state.set_section_error(section_name, safe_error_message(error), session_id)

            raise

    def _ensure_current_configuration(self, session_id: int) -> None:
        if self._configuration_failed_session == session_id:
            raise HeatmiNotReadyError("Current session configuration definitions are unavailable.")

    def _reconcile_recovered_curve_limits(self, zone_number: int, raw_value: int, session_id: int) -> None:
        """Keep an interrupted curve change from permitting stale limits."""
        section = self.state.get_zone(zone_number)
        zone = section.data
        active = bool(raw_value)
        if zone is not None and section.available and section.session_id == session_id:
            minimum, maximum = zone.min_temperature, zone.max_temperature
            if type(minimum) is int and type(maximum) is int and (minimum == maximum if active else minimum < maximum):
                self._zone_limits_transitions.pop(zone_number, None)
                return
        self._zone_limits_transitions[zone_number] = (session_id, section.last_updated, active)

    async def _execute_parameter_control(
        self,
        parameter_id: int,
        raw_value: int,
        session_id: int,
    ) -> None:
        """Execute a single parameter write with explicit readback."""

        self._ensure_control_ready(session_id)

        # During recovery, read the supported parameter again before deciding
        # whether a write is necessary. A failed optional synchronization read
        # must not turn a stale group into permission to write.
        zone_number = HeatmiParameterWritePolicy.HEATING_CURVE_ZONES.get(parameter_id)
        recovering = self._recovering_control()
        uncertain_curve = recovering and zone_number is not None and zone_number in self._zone_limits_transitions
        if recovering:
            rule = HeatmiParameterWritePolicy.get_rule(parameter_id)
            if uncertain_curve:
                # Until fresh readback establishes the actual curve mode, do
                # not allow a queued manual temperature command to use limits.
                self._zone_limits_transitions[zone_number] = (session_id, self.state.get_zone(zone_number).last_updated, None)
        else:
            self._ensure_current_configuration(session_id)
            rule = HeatmiParameterWritePolicy.validate(self.state, parameter_id, raw_value)

        section_name = self.state.parameter_group_section(rule.group_index)

        # Read the complete group before writing.
        # Do not rely exclusively on cached parameter definitions.

        await self._read_parameter_group_for_control(
            rule.group_index,
            session_id,
            force_full=True,
        )

        if recovering:
            parameter = self.state.get_parameter(rule.group_index, rule.parameter_index)
            if (
                parameter is None
                or parameter.id != rule.parameter_id
                or parameter.group_index != rule.group_index
                or parameter.index != rule.parameter_index
                or not parameter.has_value
            ):
                raise HeatmiControlConfirmationError("Unable to verify parameter identity after reconnect.")
            if uncertain_curve:
                self._reconcile_recovered_curve_limits(zone_number, parameter.raw_value, session_id)
            if parameter.raw_value == raw_value:
                return

        self._ensure_current_configuration(session_id)
        # Validate again using freshly received parameter data.

        rule = HeatmiParameterWritePolicy.validate(
            self.state,
            parameter_id,
            raw_value,
        )

        parameter = self.state.get_parameter(
            rule.group_index,
            rule.parameter_index,
        )

        if parameter is None:

            raise HeatmiControlValidationError(
                "Parameter is not available after refresh."
            )

        original_raw_value = parameter.raw_value

        # Do not write a parameter that already has the requested value.

        if original_raw_value == raw_value:
            transition = self._zone_limits_transitions.get(zone_number)
            if transition is not None:
                transition_session, previous_update, expected = transition
                if transition_session == session_id and expected is None:
                    self._zone_limits_transitions[zone_number] = (session_id, previous_update, bool(raw_value))

            _LOGGER.debug(
                "Parameter 0x%04X already has requested value %s.",
                parameter_id,
                raw_value,
            )

            return

        self._ensure_write_budget()
        request = Builder.set_parameter(
            rule.group_index,
            rule.parameter_index,
            raw_value,
            transaction_id=self._create_transaction_id(Builder.TRANSACTION_CONFIGURATION),
        )

        self._ensure_control_ready(session_id)

        # Ignore spontaneous reports belonging to our own write transaction.
        # Confirmation is performed using a separate explicit read request.

        self._remember_transaction(request.transaction_id)

        _LOGGER.info(
            "Writing parameter 0x%04X: group=%s, index=%s, old=%s, new=%s, tx=%s",
            parameter_id,
            rule.group_index,
            rule.parameter_index,
            original_raw_value,
            raw_value,
            request.transaction_id_hex,
        )

        # Mark the outcome uncertain before transmission, including failed sends.
        if zone_number is not None:
            previous_update = self.state.get_zone(zone_number).last_updated
            previous_transition = self._zone_limits_transitions.get(zone_number)
            self._zone_limits_transitions[zone_number] = (session_id, previous_update, None)

        # The command is sent exactly once.
        # A communication failure does not prove that the write failed.

        try:

            await self._send_control(request)

        except Exception as error:

            message = (
                f"Unable to confirm transmission of parameter "
                f"0x{parameter_id:04X}: {safe_error_message(error)} "
                f"The parameter may have been changed."
            )

            self.state.set_section_error(section_name, message, session_id)

            raise HeatmiControlConfirmationError(message) from error

        # Do not expose the old group values as current while the write
        # is awaiting confirmation.

        self.state.set_section_error(
            section_name,
            "Parameter write awaiting confirmation.",
            session_id,
        )

        try:

            await asyncio.sleep(self.PARAMETER_CONFIRMATION_DELAY)

            self._ensure_control_ready(session_id)

            # Read back the parameter values using the definitions
            # refreshed immediately before the write.

            await self._read_parameter_group_for_control(
                rule.group_index,
                session_id,
            )

        except Exception as error:

            message = (
                f"Unable to confirm parameter 0x{parameter_id:04X}: "
                f"{safe_error_message(error)} The parameter may have been changed."
            )

            self.state.set_section_error(section_name, message, session_id)

            raise HeatmiControlConfirmationError(message) from error

        self._ensure_control_ready(session_id)

        confirmed_parameter = self.state.get_parameter(
            rule.group_index,
            rule.parameter_index,
        )

        # Verify that the returned parameter still has the expected identity.

        if (
            confirmed_parameter is None
            or confirmed_parameter.id != rule.parameter_id
            or confirmed_parameter.group_index != rule.group_index
            or confirmed_parameter.index != rule.parameter_index
            or not confirmed_parameter.has_value
        ):

            message = (
                f"Unable to verify parameter identity after writing "
                f"0x{parameter_id:04X}."
            )

            self.state.set_section_error(section_name, message, session_id)

            raise HeatmiControlConfirmationError(message)

        # A valid readback always remains in the state, even when the
        # returned value differs from the requested value.

        if zone_number is not None:
            actual_curve = confirmed_parameter.raw_value
            if bool(original_raw_value) != bool(actual_curve) or (
                previous_transition is not None and previous_transition[0] == session_id
            ):
                self._zone_limits_transitions[zone_number] = (session_id, previous_update, bool(actual_curve))
            else:
                self._zone_limits_transitions.pop(zone_number, None)

        if confirmed_parameter.raw_value != raw_value:

            message = (
                f"Parameter 0x{parameter_id:04X} change not confirmed. "
                f"Original value: {original_raw_value}, "
                f"requested value: {raw_value}, "
                f"actual value: {confirmed_parameter.raw_value}."
            )

            _LOGGER.warning(message)

            raise _VerifiedParameterMismatch(message)

        _LOGGER.info(
            "Parameter 0x%04X write confirmed: %s -> %s.",
            parameter_id,
            original_raw_value,
            confirmed_parameter.raw_value,
        )

    # ------------------------------------------------------------------
    # Public configuration parameter control operations
    # ------------------------------------------------------------------

    async def set_parameter(
        self,
        parameter_id: int,
        raw_value: int,
    ) -> None:
        """Write an explicitly supported configuration parameter."""

        session_id = self.state.session_id

        self._ensure_control_ready(session_id)

        # Reject unsupported or invalid writes before entering the queue.

        self._ensure_current_configuration(session_id)
        HeatmiParameterWritePolicy.validate(
            self.state,
            parameter_id,
            raw_value,
        )

        async def execute(session):
            # Even with no remaining writes, recovery must first verify whether
            # the last transmission actually succeeded.
            remaining = max(1, self.PARAMETER_MAX_WRITE_ATTEMPTS - self._used_write_attempts())
            for attempt in range(remaining):
                try:
                    await self._execute_parameter_control(parameter_id, raw_value, session)
                    return
                except _VerifiedParameterMismatch:
                    self._ensure_control_ready(session)
                    if attempt + 1 == remaining:
                        raise
                    _LOGGER.warning("Parameter readback differs; retrying after fresh validation.")

        await self._submit_control(
            f"control:parameter:{parameter_id:04X}",
            execute,
            self.PARAMETER_MAX_WRITE_ATTEMPTS,
            session_id,
        )

    async def set_heating_curve(
        self,
        zone_number: int,
        raw_value: int,
    ) -> None:
        """Change the heating curve of an explicitly supported zone."""

        if not isinstance(zone_number, int) or isinstance(zone_number, bool):

            raise HeatmiControlValidationError(
                "Heating zone number must be an integer."
            )

        for parameter_id, zone in HeatmiParameterWritePolicy.HEATING_CURVE_ZONES.items():
            if zone == zone_number:
                await self.set_parameter(parameter_id, raw_value)
                return

        raise HeatmiControlValidationError(
            f"Heating curve writes are not supported for zone {zone_number}."
        )

    # ------------------------------------------------------------------
    # Initial synchronization
    # ------------------------------------------------------------------

    async def _synchronize(self):

        await self.device.get_dps()

        try:
            await asyncio.wait_for(self._basic.wait(), self.BASIC_SYNC_TIMEOUT)
        except TimeoutError:
            rejection = getattr(self.device, "query_rejection", None)
            if isinstance(rejection, HeatmiUnsupportedDeviceError) and not self._lost.is_set() and self.state.is_connected and not self.state.zone1.available and not self.state.dhw.available:
                raise rejection from None
            raise

        async def optional_read(section, operation):
            try:
                await operation()
            except Exception:
                if self._lost.is_set() or not self.state.is_connected:
                    raise
                _LOGGER.warning("Initial synchronization failed for %s", section)
                return False
            return True

        configuration_ready = await optional_read("configuration", lambda: self._read("configuration", self._definitions, Priority.BACKGROUND))
        self._configuration_failed_session = None if configuration_ready else self.state.session_id
        await optional_read("system_status", lambda: self.read_system_status(Priority.BACKGROUND))
        await optional_read("module_status", lambda: self.read_module_status(Priority.BACKGROUND))

        for group in self.resolver.dictionary.configuration.configuration.groups:
            await optional_read(f"parameter_group:{group.index}", lambda: self.read_parameter_group(group.index, Priority.BACKGROUND))
            await asyncio.sleep(1)

    # ------------------------------------------------------------------
    # Connection management and automatic reconnect
    # ------------------------------------------------------------------

    async def _cleanup_session(self, tasks) -> None:
        """Complete cleanup before another TCP session can begin."""

        async def cleanup():
            failed = False
            try:
                try:
                    await self.queue.stop()
                except Exception:
                    failed = True
                    _LOGGER.error("Request queue shutdown failed")
            finally:
                try:
                    await asyncio.gather(*tasks, return_exceptions=True)
                finally:
                    try:
                        await self.device.disconnect()
                    except Exception:
                        failed = True
                        _LOGGER.error("Device shutdown failed")
                    finally:
                        self.collector.clear()
                        self._external.clear()
                        self._external_task = None
            if failed or self.queue.is_running:
                self._cleanup_failed = True
                self._error = "Unable to verify previous Heatmi session shutdown."
                raise RuntimeError(self._error)

        completion = asyncio.create_task(cleanup(), name="heatmi-session-cleanup")
        cancellation = None
        while not completion.done():
            try:
                await asyncio.shield(completion)
            except asyncio.CancelledError as error:
                cancellation = error
                self._recovery_enabled = False
            except Exception:
                # Read the task's result below; do not skip caller cancellation.
                break
        if cancellation is not None:
            if not completion.cancelled() and completion.exception() is not None:
                _LOGGER.error("Session cleanup failed during shutdown.")
            raise cancellation
        completion.result()

    async def _run(self):

        delays = self.RECONNECT_DELAYS

        attempt = 0
        self._terminal_error = None
        self._recovery_enabled = True

        self.device.add_dps_callback(self._on_dps)
        self.device.add_error_callback(self._on_error)

        try:

            while True:

                sync = lost = watchdog = None

                self._lost.clear()
                self._basic.clear()

                self._error = None
                self._session_failure_reason = None

                self.state.set_connecting(attempt > 0)
                _LOGGER.info("Connecting Heatmi session.")

                try:

                    await self.device.connect(timeout=3)

                    self._basic_report_times.clear()
                    self._basic_report_received.clear()
                    session = self.state.start_session()

                    await self.queue.start()

                    await self.device.start_communication()

                    sync = asyncio.create_task(self._synchronize())

                    lost = asyncio.create_task(self._lost.wait())

                    await asyncio.wait(
                        (sync, lost),
                        return_when=asyncio.FIRST_COMPLETED,
                    )

                    if self._lost.is_set():

                        raise ConnectionError(
                            self._error or "Connection lost"
                        )

                    await sync

                    self._resume_control(session)
                    self.state.set_ready(session)
                    self._successful_sessions += 1
                    self._ready_since = time.monotonic()
                    _LOGGER.info("Heatmi session synchronized.")

                    attempt = 0

                    if self._external:

                        self._external_task = asyncio.create_task(self._refresh_external())

                    watchdog = asyncio.create_task(self._watch_basic_reports(session), name="heatmi-basic-watchdog")
                    await asyncio.wait((lost, watchdog), return_when=asyncio.FIRST_COMPLETED)
                    if watchdog.done():
                        await watchdog

                    raise ConnectionError(
                        self._error or "Connection lost"
                    )

                except asyncio.CancelledError:
                    self._recovery_enabled = False
                    raise

                except Exception as error:

                    if isinstance(error, HeatmiConnectionRejectedError):
                        self._terminal_error = type(error)(safe_error_message(error))
                    self._record_session_failure(error)
                    if self._terminal_error is not None:
                        self._recovery_enabled = False
                        self._error = safe_error_message(self._terminal_error)
                        _LOGGER.error("Heatmi connection rejected: %s", self._error)
                    else:
                        self._error = safe_error_message(error)
                        _LOGGER.warning("Heatmi session failed (%s)", type(error).__name__)

                finally:

                    self._lost.set()
                    self._record_session_end()

                    self._publish_connection_failure(True)

                    tasks = [
                        t
                        for t in (sync, lost, watchdog, self._external_task)
                        if t is not None
                    ]

                    for task in tasks:

                        task.cancel()

                    await self._cleanup_session(tasks)

                if self._terminal_error is not None:
                    break

                delay = delays[min(attempt, len(delays) - 1)]
                _LOGGER.info("Heatmi reconnect scheduled in %s seconds.", delay)
                await asyncio.sleep(delay)

                attempt += 1

        finally:

            self._recovery_enabled = False
            if self._active_control is not None:
                self._finish_control(self._active_control, self._terminal_error or HeatmiRequestCancelledError("Heatmi client stopped."))

            self.device.remove_dps_callback(self._on_dps)
            self.device.remove_error_callback(self._on_error)

            self._publish_connection_failure()