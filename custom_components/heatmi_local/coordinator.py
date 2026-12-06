
"""Runtime coordinator for the Heatmi Local integration."""

import asyncio
import logging

from collections.abc import Callable

from .heatmi.client import HeatmiClient
from .heatmi.scheduler import HeatmiScheduler

_LOGGER = logging.getLogger(__name__)


class HeatmiCoordinator:
    """Manage a Heatmi client and its periodic refresh scheduler."""

    def __init__(self, client: HeatmiClient, scheduler: HeatmiScheduler):
        self.client = client
        self.scheduler = scheduler

        self._lock = asyncio.Lock()
        self._started = False
        self._listeners: list[Callable[[], None]] = []

    @property
    def state(self):
        """Return the current Heatmi state."""
        return self.client.state

    @property
    def is_running(self) -> bool:
        """Return whether the coordinator is running."""
        return self._started

    @property
    def available(self) -> bool:
        """Return whether the heat pump is ready."""
        return self.state.is_ready

    async def async_start(self) -> None:
        """Start the client and scheduler."""

        async with self._lock:
            if self._started:
                return

            self.state.add_callback(self._on_state_changed)

            try:
                await self.client.start()
                await self.scheduler.start()

            except BaseException:
                self.state.remove_callback(self._on_state_changed)

                try:
                    await self.scheduler.stop()
                finally:
                    await self.client.stop()

                raise

            self._started = True

    async def async_stop(self) -> None:
        """Stop the scheduler and client."""

        async with self._lock:
            if not self._started:
                return

            try:
                await self.scheduler.stop()

            finally:
                try:
                    await self.client.stop()

                finally:
                    self.state.remove_callback(self._on_state_changed)
                    self._started = False

    def async_add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Register a state update listener."""

        self._listeners.append(listener)

        def remove_listener():
            if listener in self._listeners:
                self._listeners.remove(listener)

        return remove_listener

    def _on_state_changed(self, sections: frozenset[str]) -> None:
        """Notify listeners about state changes."""

        for listener in tuple(self._listeners):
            try:
                listener()

            except Exception:
                _LOGGER.exception("Heatmi state listener failed")
