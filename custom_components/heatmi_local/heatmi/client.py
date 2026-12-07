"""Heatmi session coordinator and control operations."""

import asyncio
import base64
import logging

from collections import OrderedDict

from .collector import HeatPumpResponseCollector
from .decoders.basic import HeatPumpBasicDecoder
from .decoders.configuration import HeatPumpConfigurationDecoder
from .decoders.system_status import HeatPumpSystemStatusDecoder
from .decoders.module_status import HeatPumpModuleStatusDecoder
from .dictionary_resolver import HeatmiDictionaryResolver
from .parameter_write_policy import HeatmiParameterWritePolicy
from .request_queue import HeatmiRequestQueue, HeatmiRequestPriority as Priority
from .requests import HeatmiRequestBuilder as Builder
from .state import HeatmiState
from .exceptions import (
    HeatmiNotReadyError,
    HeatmiControlValidationError,
    HeatmiControlConfirmationError,
)

_LOGGER = logging.getLogger(__name__)


class HeatmiClient:
    """Own one device connection; all methods use one event loop."""

    DHW_CONFIRMATION_TIMEOUT = 10.0
    DHW_MAX_WRITE_ATTEMPTS = 2
    DHW_CONFIRMATION_CHECK_INTERVAL = 0.1

    ZONE_CONFIRMATION_TIMEOUT = 10.0
    ZONE_MAX_WRITE_ATTEMPTS = 2
    ZONE_CONFIRMATION_CHECK_INTERVAL = 0.1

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

        self._task = None
        self._lock = asyncio.Lock()

        self._lost = asyncio.Event()
        self._basic = asyncio.Event()

        self._error = None
        self._active_tx = None
        self._active_response_types = frozenset()
        self._active_group_index = None

        self._external = set()
        self._external_task = None

        self._recent: OrderedDict[int, None] = OrderedDict()
        self._recent_external: OrderedDict[int, None] = OrderedDict()
        self._zone_limits_transitions = {}
        self._parameter_refresh_in_progress = False

    async def start(self):

        async with self._lock:

            if self._task is not None and not self._task.done():
                return

            dictionary = await self.dictionary_storage.load()
            overrides = await self.overrides_storage.load()

            self.resolver = HeatmiDictionaryResolver(dictionary, overrides)

            self.state.set_dictionary_resolver(self.resolver)

            self._task = asyncio.create_task(self._run(), name="heatmi-client")

    async def stop(self):

        async with self._lock:

            cancellation = None

            try:
                if self._task is not None:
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
                        _LOGGER.error("Heatmi worker shutdown failed: %s", result)

            finally:
                self._task = None
                self.state.set_disconnected(self.state.session_id)

            if cancellation is not None:
                raise cancellation

    def _on_error(self, error):

        self._error = str(error)

        self._lost.set()

        self.state.set_disconnected(self.state.session_id, self._error, True)

    def _on_dps(self, response):

        if self._lost.is_set() or not self.state.is_connected:
            return

        session = self.state.session_id

        try:

            basic = HeatPumpBasicDecoder.decode_dps(response)

            self.state.update_basic(basic, session)

            if self.state.zone1.available and self.state.dhw.available:

                self._basic.set()

        except ValueError:

            _LOGGER.exception("Invalid basic report")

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

                tx = int.from_bytes(data[:4], "big")

                if tx == self._active_tx:
                    response_type = data[6]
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

    async def _refresh_external(self):

        while self._external and self.state.is_ready:

            index = self._external.pop()

            if not self.resolver.dictionary.has_parameter_group(index):
                continue

            try:

                await self.read_parameter_group(index, Priority.EXTERNAL_CHANGE, require_fresh=True)

            except Exception:

                _LOGGER.exception("External group refresh failed")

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

        try:

            for i, request in enumerate(requests):

                if i:

                    await asyncio.sleep(1)

                await self.device.set_dps(request.dps_id, request.payload)

            await self.collector.wait_for_responses(tx, types, timeout=30)

            if self._lost.is_set():

                raise ConnectionError("Connection lost")

            return decode(tx)

        finally:

            self._active_tx = None
            self._active_response_types = frozenset()
            self._active_group_index = None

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

    async def _module(self):

        dictionary = self.resolver.dictionary.clone()

        session = self.state.session_id

        def decode(tx):

            return (
                HeatPumpModuleStatusDecoder.decode(self.collector, tx),
                HeatPumpModuleStatusDecoder.decode_module_status_definitions(
                    self.collector, tx
                ),
            )

        values, definitions = await self._exchange(
            (Builder.module_status(transaction_id=self._create_transaction_id(Builder.TRANSACTION_STATUS)),),
            decode,
        )

        dictionary.update_module_status_definitions(definitions)

        if (
            not self.resolver.dictionary.has_module_status_definitions
            or dictionary.module_status != self.resolver.dictionary.module_status
        ):

            await self._commit(dictionary)

        self.state.update_module_status(values, session)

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

            try:

                return await operation()

            except Exception as error:

                if section != "configuration":

                    self.state.set_section_error(section, str(error), session)

                raise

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
                    _LOGGER.warning("Manual refresh of parameter group %s failed: %s", index, error)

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

        for attempt in range(1, self.DHW_MAX_WRITE_ATTEMPTS + 1):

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

            await self.device.set_dps(request.dps_id, request.payload)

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

        async def run():

            await self._execute_dhw_control(enabled, temperature, session_id)

        await self.queue.execute("control:dhw", run, Priority.CONTROL)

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
        if temperature is not None:
            await self._wait_for_zone_limits(zone_number, session_id)
        for attempt in range(1, self.ZONE_MAX_WRITE_ATTEMPTS + 1):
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
            await self.device.set_dps(request.dps_id, request.payload)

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

        async def run():
            await self._execute_zone_control(zone_number, enabled, temperature, session_id)

        await self.queue.execute(f"control:zone:{zone_number}", run, Priority.CONTROL)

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

            self.state.set_section_error(section_name, str(error), session_id)

            raise

    async def _execute_parameter_control(
        self,
        parameter_id: int,
        raw_value: int,
        session_id: int,
    ) -> None:
        """Execute a single parameter write with explicit readback."""

        self._ensure_control_ready(session_id)

        # Validate the current state before sending any requests.

        rule = HeatmiParameterWritePolicy.validate(
            self.state,
            parameter_id,
            raw_value,
        )

        section_name = self.state.parameter_group_section(rule.group_index)

        # Read the complete group before writing.
        # Do not rely exclusively on cached parameter definitions.

        await self._read_parameter_group_for_control(
            rule.group_index,
            session_id,
            force_full=True,
        )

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
        zone_number = HeatmiParameterWritePolicy.HEATING_CURVE_ZONES.get(parameter_id)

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

            await self.device.set_dps(request.dps_id, request.payload)

        except Exception as error:

            message = (
                f"Unable to confirm transmission of parameter "
                f"0x{parameter_id:04X}: {error}. "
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
                f"{error}. The parameter may have been changed."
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

            raise HeatmiControlConfirmationError(message)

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

        HeatmiParameterWritePolicy.validate(
            self.state,
            parameter_id,
            raw_value,
        )

        async def run():

            await self._execute_parameter_control(
                parameter_id,
                raw_value,
                session_id,
            )

        await self.queue.execute(
            f"control:parameter:{parameter_id:04X}",
            run,
            Priority.CONTROL,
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

        await asyncio.wait_for(self._basic.wait(), 30)

        await self._read(
            "configuration",
            self._definitions,
            Priority.BACKGROUND,
        )

        await self.read_system_status(Priority.BACKGROUND)

        await self.read_module_status(Priority.BACKGROUND)

        for group in self.resolver.dictionary.configuration.configuration.groups:

            await self.read_parameter_group(group.index, Priority.BACKGROUND)

            await asyncio.sleep(1)

    # ------------------------------------------------------------------
    # Connection management and automatic reconnect
    # ------------------------------------------------------------------

    async def _run(self):

        delays = (2, 5, 10, 30, 60)

        attempt = 0

        self.device.add_dps_callback(self._on_dps)
        self.device.add_error_callback(self._on_error)

        try:

            while True:

                sync = lost = None

                self._lost.clear()
                self._basic.clear()

                self._error = None

                self.state.set_connecting(attempt > 0)

                try:

                    await self.device.connect(timeout=3)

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

                    self.state.set_ready(session)

                    attempt = 0

                    if self._external:

                        self._external_task = asyncio.create_task(self._refresh_external())

                    await lost

                    raise ConnectionError(
                        self._error or "Connection lost"
                    )

                except Exception as error:

                    self._error = str(error)

                    _LOGGER.warning(
                        "Heatmi session failed: %s",
                        error,
                    )

                finally:

                    self._lost.set()

                    self.state.set_disconnected(
                        self.state.session_id,
                        self._error,
                        True,
                    )

                    tasks = [
                        t
                        for t in (sync, lost, self._external_task)
                        if t is not None
                    ]

                    for task in tasks:

                        task.cancel()

                    await self.queue.stop()

                    await asyncio.gather(*tasks, return_exceptions=True)

                    await self.device.disconnect()

                    self.collector.clear()

                    self._external.clear()
                    # Preserve bounded transaction histories across reconnects.

                    self._external_task = None

                await asyncio.sleep(delays[min(attempt, len(delays) - 1)])

                attempt += 1

        finally:

            self.device.remove_dps_callback(self._on_dps)
            self.device.remove_error_callback(self._on_error)

            self.state.set_disconnected(
                self.state.session_id,
                self._error,
            )