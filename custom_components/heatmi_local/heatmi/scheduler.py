"""Periodic refresh scheduler for Heatmi."""

import asyncio
import logging
import math

from dataclasses import dataclass
from datetime import datetime, timezone

from .client import HeatmiClient
from .error_messages import safe_error_message
from .request_queue import HeatmiRequestPriority


_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class HeatmiSchedulerConfig:
    """Periodic refresh configuration in seconds.

    Zero disables periodic refresh for a section.
    """

    system_status_interval: float = 60.0
    module_status_interval: float = 60.0
    main_parameters_interval: float = 600.0

    def __post_init__(self) -> None:

        for name in (
            "system_status_interval",
            "module_status_interval",
            "main_parameters_interval",
        ):

            value = getattr(self, name)

            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value < 0
            ):

                raise ValueError(f"Invalid scheduler interval: {name}")


@dataclass(frozen=True, slots=True)
class HeatmiScheduledRefreshInfo:
    """Public information about a scheduled refresh."""

    section: str
    interval: float
    enabled: bool
    seconds_until_refresh: float | None
    in_progress: bool
    last_attempt: datetime | None
    last_success: datetime | None
    last_error: str | None


@dataclass(slots=True)
class _ScheduledRefresh:
    """Internal refresh state."""

    section: str
    interval: float
    priority: HeatmiRequestPriority

    next_due: float | None = None

    last_attempt: datetime | None = None
    last_success: datetime | None = None
    last_error: str | None = None

    observed_update: datetime | None = None

    task: asyncio.Task | None = None


class HeatmiScheduler:
    """Schedule periodic reads through the Heatmi client."""

    SYSTEM_STATUS = "system_status"
    MODULE_STATUS = "module_status"
    MAIN_PARAMETERS = "parameter_group:0"

    def __init__(
        self,
        client: HeatmiClient,
        config: HeatmiSchedulerConfig | None = None,
    ) -> None:

        self.client = client
        self.state = client.state

        self._config = config or HeatmiSchedulerConfig()

        self._wake_event = asyncio.Event()
        self._lifecycle_lock = asyncio.Lock()

        self._task: asyncio.Task | None = None

        self._session_id: int | None = None

        self._refreshes = {
            self.SYSTEM_STATUS: _ScheduledRefresh(
                section=self.SYSTEM_STATUS,
                interval=self._config.system_status_interval,
                priority=HeatmiRequestPriority.SYSTEM_STATUS,
            ),
            self.MODULE_STATUS: _ScheduledRefresh(
                section=self.MODULE_STATUS,
                interval=self._config.module_status_interval,
                priority=HeatmiRequestPriority.MODULE_STATUS,
            ),
            self.MAIN_PARAMETERS: _ScheduledRefresh(
                section=self.MAIN_PARAMETERS,
                interval=self._config.main_parameters_interval,
                priority=HeatmiRequestPriority.MAIN_PARAMETERS,
            ),
        }

    @property
    def config(self) -> HeatmiSchedulerConfig:

        return self._config

    @property
    def is_running(self) -> bool:

        return self._task is not None and not self._task.done()

    @staticmethod
    def _utc_now() -> datetime:

        return datetime.now(timezone.utc)

    @staticmethod
    def _monotonic() -> float:

        return asyncio.get_running_loop().time()

    async def start(self) -> None:
        """Start periodic scheduling."""

        async with self._lifecycle_lock:

            if self.is_running:
                return

            self._session_id = None

            self._wake_event.clear()

            self.state.add_callback(self._on_state_changed)

            self._task = asyncio.create_task(
                self._run(),
                name="heatmi-scheduler",
            )

    async def stop(self) -> None:
        """Stop periodic scheduling."""

        async with self._lifecycle_lock:

            self.state.remove_callback(self._on_state_changed)

            task = self._task

            if task is not None:

                task.cancel()

                await asyncio.gather(task, return_exceptions=True)

            self._task = None

            await self._cancel_refresh_tasks()

            self._session_id = None

            for refresh in self._refreshes.values():

                refresh.next_due = None

            self._wake_event.clear()

    def update_config(self, config: HeatmiSchedulerConfig) -> None:
        """Apply new polling intervals."""

        self._config = config

        intervals = {
            self.SYSTEM_STATUS: config.system_status_interval,
            self.MODULE_STATUS: config.module_status_interval,
            self.MAIN_PARAMETERS: config.main_parameters_interval,
        }

        for section, interval in intervals.items():

            refresh = self._refreshes[section]

            if refresh.interval == interval:
                continue

            refresh.interval = interval

            if self.is_running and self.state.is_ready and interval > 0:

                refresh.next_due = self._monotonic() + interval

            else:

                refresh.next_due = None

        self._wake_event.set()

    def _get_state_section(self, section: str):

        if section == self.SYSTEM_STATUS:

            return self.state.system_status

        if section == self.MODULE_STATUS:

            return self.state.module_status

        if section == self.MAIN_PARAMETERS:

            return self.state.get_parameter_group(0)

        raise ValueError(f"Unknown refresh section: {section}")

    def _on_state_changed(self, sections: frozenset[str]) -> None:
        """Wake scheduler when relevant state changes."""

        if self.state.SECTION_CONNECTION in sections:

            self._wake_event.set()

        elif any(section in sections for section in self._refreshes):

            self._wake_event.set()

    def _initialize_session(self) -> None:
        """Reset deadlines after successful synchronization."""

        self._session_id = self.state.session_id

        now = self._monotonic()

        for refresh in self._refreshes.values():

            section = self._get_state_section(refresh.section)

            refresh.observed_update = section.last_updated

            refresh.last_success = (
                section.last_updated if section.available else None
            )

            refresh.last_attempt = None
            refresh.last_error = None

            refresh.next_due = (
                now + refresh.interval
                if refresh.interval > 0
                else None
            )

    def _observe_updates(self) -> None:
        """Include successful manual and external refreshes."""

        now = self._monotonic()

        for refresh in self._refreshes.values():

            section = self._get_state_section(refresh.section)

            if not section.available:
                continue

            updated = section.last_updated

            if updated is None or updated == refresh.observed_update:
                continue

            refresh.observed_update = updated

            refresh.last_success = updated
            refresh.last_error = None

            refresh.next_due = (
                now + refresh.interval
                if refresh.interval > 0
                else None
            )

    async def _cancel_refresh_tasks(self) -> None:

        tasks = []

        for refresh in self._refreshes.values():

            if refresh.task is not None:

                if not refresh.task.done():

                    refresh.task.cancel()

                tasks.append(refresh.task)

                refresh.task = None

        if tasks:

            await asyncio.gather(*tasks, return_exceptions=True)

    async def _pause(self) -> None:
        """Pause scheduling while the client is unavailable."""

        await self._cancel_refresh_tasks()

        self._session_id = None

        for refresh in self._refreshes.values():

            refresh.next_due = None

    async def _execute_refresh(
        self,
        refresh: _ScheduledRefresh,
        session_id: int,
    ) -> None:

        try:

            if not self.state.is_ready:
                return

            if self.state.session_id != session_id:
                return

            if refresh.section == self.SYSTEM_STATUS:

                await self.client.read_system_status(refresh.priority)

            elif refresh.section == self.MODULE_STATUS:

                await self.client.read_module_status(refresh.priority)

            elif refresh.section == self.MAIN_PARAMETERS:

                await self.client.read_parameter_group(0, refresh.priority)

            if (
                self.state.is_ready
                and self.state.session_id == session_id
            ):

                section = self._get_state_section(refresh.section)

                refresh.last_success = section.last_updated

                refresh.observed_update = section.last_updated

                refresh.last_error = None

        except asyncio.CancelledError:

            raise

        except Exception as error:

            if (
                self.state.is_ready
                and self.state.session_id == session_id
            ):

                refresh.last_error = safe_error_message(error)

                _LOGGER.warning(
                    "Scheduled refresh failed for %s: %s",
                    refresh.section,
                    refresh.last_error,
                )

        finally:

            if (
                self.state.is_ready
                and self.state.session_id == session_id
                and refresh.interval > 0
            ):

                refresh.next_due = self._monotonic() + refresh.interval

            else:

                refresh.next_due = None

            self._wake_event.set()

    def _schedule_due_refreshes(self) -> None:

        now = self._monotonic()

        for refresh in self._refreshes.values():

            if refresh.task is not None:

                if not refresh.task.done():
                    continue

                refresh.task = None

            if refresh.interval <= 0:
                continue

            if refresh.next_due is None:
                continue

            if refresh.next_due > now:
                continue

            refresh.next_due = None

            refresh.last_attempt = self._utc_now()

            refresh.task = asyncio.create_task(
                self._execute_refresh(refresh, self.state.session_id),
                name=f"heatmi-refresh-{refresh.section}",
            )

    def _get_wait_timeout(self) -> float | None:

        deadlines = [
            refresh.next_due
            for refresh in self._refreshes.values()
            if refresh.next_due is not None
            and (
                refresh.task is None
                or refresh.task.done()
            )
        ]

        if not deadlines:
            return None

        return max(0.0, min(deadlines) - self._monotonic())

    async def _wait(self, timeout: float | None) -> None:

        if timeout is None:

            await self._wake_event.wait()

            return

        if timeout <= 0:

            await asyncio.sleep(0)

            return

        try:

            await asyncio.wait_for(
                self._wake_event.wait(),
                timeout=timeout,
            )

        except TimeoutError:

            pass

    async def _run(self) -> None:
        """Main scheduler loop."""

        try:

            while True:

                self._wake_event.clear()

                if not self.state.is_ready:

                    if self._session_id is not None:

                        await self._pause()

                    if self.state.is_ready:
                        continue

                    await self._wait(None)

                    continue

                if self._session_id != self.state.session_id:

                    await self._cancel_refresh_tasks()

                    self._initialize_session()

                self._observe_updates()

                self._schedule_due_refreshes()

                await self._wait(self._get_wait_timeout())

        finally:

            await self._cancel_refresh_tasks()

    def get_refresh_info(
        self,
        section: str,
    ) -> HeatmiScheduledRefreshInfo:

        if section not in self._refreshes:

            raise ValueError(f"Unknown refresh section: {section}")

        refresh = self._refreshes[section]

        in_progress = (
            refresh.task is not None
            and not refresh.task.done()
        )

        seconds_until_refresh = None

        if (
            self.is_running
            and self.state.is_ready
            and refresh.next_due is not None
            and refresh.interval > 0
            and not in_progress
        ):

            seconds_until_refresh = max(
                0.0,
                refresh.next_due - self._monotonic(),
            )

        return HeatmiScheduledRefreshInfo(
            section=section,
            interval=refresh.interval,
            enabled=refresh.interval > 0,
            seconds_until_refresh=seconds_until_refresh,
            in_progress=in_progress,
            last_attempt=refresh.last_attempt,
            last_success=refresh.last_success,
            last_error=refresh.last_error,
        )

    def get_all_refresh_info(
        self,
    ) -> tuple[HeatmiScheduledRefreshInfo, ...]:

        return tuple(
            self.get_refresh_info(section)
            for section in self._refreshes
        )