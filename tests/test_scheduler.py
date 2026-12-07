"""Unit tests for the Heatmi periodic refresh scheduler."""

import asyncio

from dataclasses import dataclass
from datetime import datetime, timezone

import pytest

from custom_components.heatmi_local.heatmi.scheduler import (
    HeatmiScheduler,
    HeatmiSchedulerConfig,
)
from custom_components.heatmi_local.heatmi.request_queue import (
    HeatmiRequestPriority,
)


@dataclass
class FakeSection:

    available: bool = False
    last_updated: datetime | None = None


class FakeState:
    """Simulated runtime state for scheduler tests."""

    SECTION_CONNECTION = "connection"

    def __init__(self):

        self.is_ready = False
        self.session_id = 0

        self.system_status = FakeSection()
        self.module_status = FakeSection()
        self.main_parameters = FakeSection()

        self.callbacks = []

    def add_callback(self, callback):

        if callback not in self.callbacks:

            self.callbacks.append(callback)

    def remove_callback(self, callback):

        if callback in self.callbacks:

            self.callbacks.remove(callback)

    def notify(self, *sections):

        for callback in tuple(self.callbacks):

            callback(frozenset(sections))

    def get_parameter_group(self, group_index):

        assert group_index == 0

        return self.main_parameters

    def get_section(self, section):

        if section == HeatmiScheduler.SYSTEM_STATUS:

            return self.system_status

        if section == HeatmiScheduler.MODULE_STATUS:

            return self.module_status

        if section == HeatmiScheduler.MAIN_PARAMETERS:

            return self.main_parameters

        raise ValueError(f"Unknown section: {section}")

    def update_section(self, section):

        state_section = self.get_section(section)

        state_section.available = True
        state_section.last_updated = datetime.now(timezone.utc)

        self.notify(section)

    def connect(self):

        self.session_id += 1
        self.is_ready = False

        self.notify(self.SECTION_CONNECTION)

    def set_ready(self):

        self.is_ready = True

        for section in (
            HeatmiScheduler.SYSTEM_STATUS,
            HeatmiScheduler.MODULE_STATUS,
            HeatmiScheduler.MAIN_PARAMETERS,
        ):

            self.update_section(section)

        self.notify(self.SECTION_CONNECTION)

    def disconnect(self):

        self.is_ready = False

        self.system_status.available = False
        self.module_status.available = False
        self.main_parameters.available = False

        self.notify(self.SECTION_CONNECTION)


class FakeClient:
    """Simulated Heatmi client without network communication."""

    def __init__(self):

        self.state = FakeState()

        self.calls = []

        self.failures = set()

        self.delays = {}

        self.active_requests = {}

        self.max_active_requests = {}

    def count_calls(self, section):

        return sum(
            1
            for called_section, _ in self.calls
            if called_section == section
        )

    async def _read(self, section, priority):

        if not self.state.is_ready:

            raise ConnectionError("Client is not ready.")

        self.calls.append((section, priority))

        active = self.active_requests.get(section, 0) + 1

        self.active_requests[section] = active

        self.max_active_requests[section] = max(
            active,
            self.max_active_requests.get(section, 0),
        )

        try:

            delay = self.delays.get(section, 0)

            if delay > 0:

                await asyncio.sleep(delay)

            if section in self.failures:

                raise RuntimeError(f"Simulated failure: {section}")

            if not self.state.is_ready:

                raise ConnectionError("Connection lost.")

            self.state.update_section(section)

        finally:

            self.active_requests[section] -= 1

    async def read_system_status(
        self,
        priority=HeatmiRequestPriority.MANUAL_REFRESH,
    ):

        await self._read(HeatmiScheduler.SYSTEM_STATUS, priority)

    async def read_module_status(
        self,
        priority=HeatmiRequestPriority.MANUAL_REFRESH,
    ):

        await self._read(HeatmiScheduler.MODULE_STATUS, priority)

    async def read_parameter_group(
        self,
        group_index,
        priority=HeatmiRequestPriority.MANUAL_REFRESH,
    ):

        assert group_index == 0

        await self._read(HeatmiScheduler.MAIN_PARAMETERS, priority)


async def wait_until(predicate, timeout=2.0):
    """Wait for a test condition without a fixed long delay."""

    async with asyncio.timeout(timeout):

        while not predicate():

            await asyncio.sleep(0.005)


def create_ready_client():

    client = FakeClient()

    client.state.connect()
    client.state.set_ready()

    return client


def test_default_config():

    config = HeatmiSchedulerConfig()

    assert config.system_status_interval == 60.0
    assert config.module_status_interval == 60.0
    assert config.main_parameters_interval == 600.0


def test_zero_intervals_are_allowed():

    config = HeatmiSchedulerConfig(
        system_status_interval=0,
        module_status_interval=0,
        main_parameters_interval=0,
    )

    assert config.system_status_interval == 0
    assert config.module_status_interval == 0
    assert config.main_parameters_interval == 0


@pytest.mark.parametrize(
    "value",
    [
        -1,
        -0.5,
        float("inf"),
        float("-inf"),
        float("nan"),
        True,
        False,
        "60",
        None,
    ],
)
@pytest.mark.parametrize(
    "field",
    [
        "system_status_interval",
        "module_status_interval",
        "main_parameters_interval",
    ],
)
def test_invalid_intervals(field, value):

    with pytest.raises(ValueError):

        HeatmiSchedulerConfig(**{field: value})


@pytest.mark.asyncio
async def test_scheduler_start_and_stop():

    client = FakeClient()

    scheduler = HeatmiScheduler(client)

    assert not scheduler.is_running

    await scheduler.start()

    try:

        assert scheduler.is_running
        assert len(client.state.callbacks) == 1

    finally:

        await scheduler.stop()

    assert not scheduler.is_running
    assert len(client.state.callbacks) == 0


@pytest.mark.asyncio
async def test_scheduler_start_is_idempotent():

    client = FakeClient()

    scheduler = HeatmiScheduler(client)

    await scheduler.start()

    try:

        await scheduler.start()
        await scheduler.start()

        assert scheduler.is_running
        assert len(client.state.callbacks) == 1

    finally:

        await scheduler.stop()


@pytest.mark.asyncio
async def test_scheduler_stop_is_idempotent():

    client = FakeClient()

    scheduler = HeatmiScheduler(client)

    await scheduler.start()

    await scheduler.stop()
    await scheduler.stop()

    assert not scheduler.is_running
    assert len(client.state.callbacks) == 0


@pytest.mark.asyncio
async def test_scheduler_can_be_restarted():

    client = create_ready_client()

    scheduler = HeatmiScheduler(
        client,
        HeatmiSchedulerConfig(
            system_status_interval=0.03,
            module_status_interval=0,
            main_parameters_interval=0,
        ),
    )

    await scheduler.start()

    try:

        await wait_until(lambda: len(client.calls) >= 1)

    finally:

        await scheduler.stop()

    previous_count = len(client.calls)

    await scheduler.start()

    try:

        await wait_until(
            lambda: len(client.calls) > previous_count
        )

        assert scheduler.is_running
        assert len(client.state.callbacks) == 1

    finally:

        await scheduler.stop()


@pytest.mark.asyncio
async def test_no_requests_when_disconnected():

    client = FakeClient()

    scheduler = HeatmiScheduler(
        client,
        HeatmiSchedulerConfig(0.02, 0.02, 0.02),
    )

    await scheduler.start()

    try:

        await asyncio.sleep(0.1)

        assert client.calls == []

        for info in scheduler.get_all_refresh_info():

            assert info.seconds_until_refresh is None
            assert not info.in_progress

    finally:

        await scheduler.stop()


@pytest.mark.asyncio
async def test_no_requests_during_synchronization():

    client = FakeClient()

    client.state.connect()

    scheduler = HeatmiScheduler(
        client,
        HeatmiSchedulerConfig(0.02, 0.02, 0.02),
    )

    await scheduler.start()

    try:

        await asyncio.sleep(0.1)

        assert client.calls == []

        client.state.set_ready()

        await wait_until(lambda: len(client.calls) >= 3)

        assert client.calls

    finally:

        await scheduler.stop()


@pytest.mark.asyncio
async def test_periodic_system_status():

    client = create_ready_client()

    scheduler = HeatmiScheduler(
        client,
        HeatmiSchedulerConfig(
            system_status_interval=0.03,
            module_status_interval=0,
            main_parameters_interval=0,
        ),
    )

    await scheduler.start()

    try:

        await wait_until(
            lambda: client.count_calls(
                HeatmiScheduler.SYSTEM_STATUS
            ) >= 3
        )

        assert all(
            section == HeatmiScheduler.SYSTEM_STATUS
            for section, _ in client.calls
        )

        assert all(
            priority == HeatmiRequestPriority.SYSTEM_STATUS
            for _, priority in client.calls
        )

    finally:

        await scheduler.stop()


@pytest.mark.asyncio
async def test_periodic_module_status():

    client = create_ready_client()

    scheduler = HeatmiScheduler(
        client,
        HeatmiSchedulerConfig(
            system_status_interval=0,
            module_status_interval=0.03,
            main_parameters_interval=0,
        ),
    )

    await scheduler.start()

    try:

        await wait_until(
            lambda: client.count_calls(
                HeatmiScheduler.MODULE_STATUS
            ) >= 3
        )

        assert all(
            section == HeatmiScheduler.MODULE_STATUS
            for section, _ in client.calls
        )

        assert all(
            priority == HeatmiRequestPriority.MODULE_STATUS
            for _, priority in client.calls
        )

    finally:

        await scheduler.stop()


@pytest.mark.asyncio
async def test_periodic_main_parameters():

    client = create_ready_client()

    scheduler = HeatmiScheduler(
        client,
        HeatmiSchedulerConfig(
            system_status_interval=0,
            module_status_interval=0,
            main_parameters_interval=0.03,
        ),
    )

    await scheduler.start()

    try:

        await wait_until(
            lambda: client.count_calls(
                HeatmiScheduler.MAIN_PARAMETERS
            ) >= 3
        )

        assert all(
            section == HeatmiScheduler.MAIN_PARAMETERS
            for section, _ in client.calls
        )

        assert all(
            priority == HeatmiRequestPriority.MAIN_PARAMETERS
            for _, priority in client.calls
        )

    finally:

        await scheduler.stop()


@pytest.mark.asyncio
async def test_all_sections_are_refreshed():

    client = create_ready_client()

    scheduler = HeatmiScheduler(
        client,
        HeatmiSchedulerConfig(0.03, 0.04, 0.05),
    )

    await scheduler.start()

    try:

        await wait_until(
            lambda: all(
                client.count_calls(section) >= 2
                for section in (
                    HeatmiScheduler.SYSTEM_STATUS,
                    HeatmiScheduler.MODULE_STATUS,
                    HeatmiScheduler.MAIN_PARAMETERS,
                )
            )
        )

        assert client.calls

    finally:

        await scheduler.stop()


@pytest.mark.asyncio
async def test_disabled_intervals_do_not_generate_requests():

    client = create_ready_client()

    scheduler = HeatmiScheduler(
        client,
        HeatmiSchedulerConfig(0, 0, 0),
    )

    await scheduler.start()

    try:

        await asyncio.sleep(0.1)

        assert client.calls == []

        for info in scheduler.get_all_refresh_info():

            assert not info.enabled
            assert info.seconds_until_refresh is None

    finally:

        await scheduler.stop()


@pytest.mark.asyncio
async def test_disconnect_pauses_scheduler():

    client = create_ready_client()

    scheduler = HeatmiScheduler(
        client,
        HeatmiSchedulerConfig(0.03, 0.03, 0.03),
    )

    await scheduler.start()

    try:

        await wait_until(lambda: len(client.calls) >= 3)

        client.state.disconnect()

        previous_count = len(client.calls)

        await asyncio.sleep(0.15)

        assert len(client.calls) == previous_count

        for info in scheduler.get_all_refresh_info():

            assert info.seconds_until_refresh is None
            assert not info.in_progress

    finally:

        await scheduler.stop()


@pytest.mark.asyncio
async def test_reconnect_resumes_scheduler():

    client = create_ready_client()

    scheduler = HeatmiScheduler(
        client,
        HeatmiSchedulerConfig(0.04, 0.04, 0.04),
    )

    await scheduler.start()

    try:

        await wait_until(lambda: len(client.calls) >= 3)

        client.state.disconnect()

        previous_count = len(client.calls)

        await asyncio.sleep(0.12)

        assert len(client.calls) == previous_count

        client.state.connect()

        await asyncio.sleep(0.12)

        assert len(client.calls) == previous_count

        client.state.set_ready()

        await wait_until(
            lambda: len(client.calls) >= previous_count + 3
        )

    finally:

        await scheduler.stop()


@pytest.mark.asyncio
async def test_no_immediate_refresh_after_synchronization():

    client = FakeClient()

    scheduler = HeatmiScheduler(
        client,
        HeatmiSchedulerConfig(0.2, 0, 0),
    )

    await scheduler.start()

    try:

        client.state.connect()
        client.state.set_ready()

        await wait_until(
            lambda: scheduler.get_refresh_info(
                HeatmiScheduler.SYSTEM_STATUS
            ).seconds_until_refresh is not None
        )

        assert client.calls == []

        await wait_until(lambda: len(client.calls) >= 1)

    finally:

        await scheduler.stop()


@pytest.mark.asyncio
async def test_manual_refresh_resets_countdown():

    client = create_ready_client()

    scheduler = HeatmiScheduler(
        client,
        HeatmiSchedulerConfig(0.5, 0, 0),
    )

    await scheduler.start()

    try:

        await wait_until(
            lambda: scheduler.get_refresh_info(
                HeatmiScheduler.SYSTEM_STATUS
            ).seconds_until_refresh is not None
        )

        await asyncio.sleep(0.1)

        before = scheduler.get_refresh_info(
            HeatmiScheduler.SYSTEM_STATUS
        ).seconds_until_refresh

        await client.read_system_status()

        await wait_until(
            lambda: (
                scheduler.get_refresh_info(
                    HeatmiScheduler.SYSTEM_STATUS
                ).seconds_until_refresh or 0
            ) > before
        )

        after = scheduler.get_refresh_info(
            HeatmiScheduler.SYSTEM_STATUS
        ).seconds_until_refresh

        assert after > before

        assert client.calls == [
            (
                HeatmiScheduler.SYSTEM_STATUS,
                HeatmiRequestPriority.MANUAL_REFRESH,
            )
        ]

    finally:

        await scheduler.stop()


@pytest.mark.asyncio
async def test_external_parameter_update_resets_countdown():

    client = create_ready_client()

    scheduler = HeatmiScheduler(
        client,
        HeatmiSchedulerConfig(0, 0, 0.5),
    )

    await scheduler.start()

    try:

        await wait_until(
            lambda: scheduler.get_refresh_info(
                HeatmiScheduler.MAIN_PARAMETERS
            ).seconds_until_refresh is not None
        )

        await asyncio.sleep(0.1)

        before = scheduler.get_refresh_info(
            HeatmiScheduler.MAIN_PARAMETERS
        ).seconds_until_refresh

        client.state.update_section(
            HeatmiScheduler.MAIN_PARAMETERS
        )

        await wait_until(
            lambda: (
                scheduler.get_refresh_info(
                    HeatmiScheduler.MAIN_PARAMETERS
                ).seconds_until_refresh or 0
            ) > before
        )

        assert client.calls == []

    finally:

        await scheduler.stop()


@pytest.mark.asyncio
async def test_update_config_changes_interval():

    client = create_ready_client()

    scheduler = HeatmiScheduler(
        client,
        HeatmiSchedulerConfig(10, 0, 0),
    )

    await scheduler.start()

    try:

        await wait_until(
            lambda: scheduler.get_refresh_info(
                HeatmiScheduler.SYSTEM_STATUS
            ).seconds_until_refresh is not None
        )

        assert client.calls == []

        scheduler.update_config(
            HeatmiSchedulerConfig(0.03, 0, 0)
        )

        await wait_until(lambda: len(client.calls) >= 2)

        info = scheduler.get_refresh_info(
            HeatmiScheduler.SYSTEM_STATUS
        )

        assert info.interval == 0.03
        assert scheduler.config.system_status_interval == 0.03

    finally:

        await scheduler.stop()


@pytest.mark.asyncio
async def test_update_config_disables_refresh():

    client = create_ready_client()

    scheduler = HeatmiScheduler(
        client,
        HeatmiSchedulerConfig(0.03, 0, 0),
    )

    await scheduler.start()

    try:

        await wait_until(lambda: len(client.calls) >= 2)

        scheduler.update_config(
            HeatmiSchedulerConfig(0, 0, 0)
        )

        previous_count = len(client.calls)

        await asyncio.sleep(0.15)

        assert len(client.calls) == previous_count

        info = scheduler.get_refresh_info(
            HeatmiScheduler.SYSTEM_STATUS
        )

        assert not info.enabled
        assert info.seconds_until_refresh is None

    finally:

        await scheduler.stop()


@pytest.mark.asyncio
async def test_update_config_enables_refresh():

    client = create_ready_client()

    scheduler = HeatmiScheduler(
        client,
        HeatmiSchedulerConfig(0, 0, 0),
    )

    await scheduler.start()

    try:

        await asyncio.sleep(0.05)

        assert client.calls == []

        scheduler.update_config(
            HeatmiSchedulerConfig(0.03, 0, 0)
        )

        await wait_until(lambda: len(client.calls) >= 2)

    finally:

        await scheduler.stop()


@pytest.mark.asyncio
async def test_failed_refresh_does_not_stop_scheduler():

    client = create_ready_client()

    client.failures.add(
        HeatmiScheduler.SYSTEM_STATUS
    )

    scheduler = HeatmiScheduler(
        client,
        HeatmiSchedulerConfig(0.03, 0.03, 0),
    )

    await scheduler.start()

    try:

        await wait_until(
            lambda: scheduler.get_refresh_info(
                HeatmiScheduler.SYSTEM_STATUS
            ).last_error is not None
        )

        info = scheduler.get_refresh_info(
            HeatmiScheduler.SYSTEM_STATUS
        )

        assert info.last_error == "Heatmi operation failed."
        assert info.last_attempt is not None
        assert scheduler.is_running

        await wait_until(
            lambda: client.count_calls(
                HeatmiScheduler.MODULE_STATUS
            ) >= 2
        )

        assert scheduler.is_running

    finally:

        await scheduler.stop()


@pytest.mark.asyncio
async def test_successful_refresh_clears_previous_error():

    client = create_ready_client()

    client.failures.add(
        HeatmiScheduler.SYSTEM_STATUS
    )

    scheduler = HeatmiScheduler(
        client,
        HeatmiSchedulerConfig(0.03, 0, 0),
    )

    await scheduler.start()

    try:

        await wait_until(
            lambda: scheduler.get_refresh_info(
                HeatmiScheduler.SYSTEM_STATUS
            ).last_error is not None
        )

        client.failures.clear()

        await wait_until(
            lambda: (
                client.count_calls(
                    HeatmiScheduler.SYSTEM_STATUS
                ) >= 2
                and scheduler.get_refresh_info(
                    HeatmiScheduler.SYSTEM_STATUS
                ).last_error is None
            )
        )

        info = scheduler.get_refresh_info(
            HeatmiScheduler.SYSTEM_STATUS
        )

        assert info.last_error is None
        assert info.last_success is not None

    finally:

        await scheduler.stop()


@pytest.mark.asyncio
async def test_slow_refresh_does_not_create_duplicate_requests():

    client = create_ready_client()

    client.delays[
        HeatmiScheduler.SYSTEM_STATUS
    ] = 0.1

    scheduler = HeatmiScheduler(
        client,
        HeatmiSchedulerConfig(0.02, 0, 0),
    )

    await scheduler.start()

    try:

        await wait_until(
            lambda: client.count_calls(
                HeatmiScheduler.SYSTEM_STATUS
            ) >= 3
        )

        assert client.max_active_requests[
            HeatmiScheduler.SYSTEM_STATUS
        ] == 1

    finally:

        await scheduler.stop()


@pytest.mark.asyncio
async def test_refresh_in_progress_information():

    client = create_ready_client()

    client.delays[
        HeatmiScheduler.SYSTEM_STATUS
    ] = 0.15

    scheduler = HeatmiScheduler(
        client,
        HeatmiSchedulerConfig(0.03, 0, 0),
    )

    await scheduler.start()

    try:

        await wait_until(
            lambda: scheduler.get_refresh_info(
                HeatmiScheduler.SYSTEM_STATUS
            ).in_progress
        )

        info = scheduler.get_refresh_info(
            HeatmiScheduler.SYSTEM_STATUS
        )

        assert info.in_progress
        assert info.seconds_until_refresh is None
        assert info.last_attempt is not None

        await wait_until(
            lambda: not scheduler.get_refresh_info(
                HeatmiScheduler.SYSTEM_STATUS
            ).in_progress
        )

        info = scheduler.get_refresh_info(
            HeatmiScheduler.SYSTEM_STATUS
        )

        assert info.last_success is not None
        assert info.seconds_until_refresh is not None

    finally:

        await scheduler.stop()


@pytest.mark.asyncio
async def test_disconnect_cancels_active_scheduler_task():

    client = create_ready_client()

    client.delays[
        HeatmiScheduler.SYSTEM_STATUS
    ] = 1.0

    scheduler = HeatmiScheduler(
        client,
        HeatmiSchedulerConfig(0.02, 0, 0),
    )

    await scheduler.start()

    try:

        await wait_until(
            lambda: client.active_requests.get(
                HeatmiScheduler.SYSTEM_STATUS, 0
            ) == 1
        )

        client.state.disconnect()

        await wait_until(
            lambda: client.active_requests.get(
                HeatmiScheduler.SYSTEM_STATUS, 0
            ) == 0
        )

        info = scheduler.get_refresh_info(
            HeatmiScheduler.SYSTEM_STATUS
        )

        assert not info.in_progress
        assert info.seconds_until_refresh is None

    finally:

        await scheduler.stop()


@pytest.mark.asyncio
async def test_stop_cancels_active_scheduler_task():

    client = create_ready_client()

    client.delays[
        HeatmiScheduler.SYSTEM_STATUS
    ] = 1.0

    scheduler = HeatmiScheduler(
        client,
        HeatmiSchedulerConfig(0.02, 0, 0),
    )

    await scheduler.start()

    try:

        await wait_until(
            lambda: client.active_requests.get(
                HeatmiScheduler.SYSTEM_STATUS, 0
            ) == 1
        )

    finally:

        await scheduler.stop()

    assert not scheduler.is_running

    assert client.active_requests.get(
        HeatmiScheduler.SYSTEM_STATUS, 0
    ) == 0

    previous_count = len(client.calls)

    await asyncio.sleep(0.1)

    assert len(client.calls) == previous_count


@pytest.mark.asyncio
async def test_refresh_information():

    client = create_ready_client()

    scheduler = HeatmiScheduler(
        client,
        HeatmiSchedulerConfig(10, 20, 30),
    )

    await scheduler.start()

    try:

        await wait_until(
            lambda: scheduler.get_refresh_info(
                HeatmiScheduler.SYSTEM_STATUS
            ).seconds_until_refresh is not None
        )

        infos = scheduler.get_all_refresh_info()

        assert len(infos) == 3

        expected = {
            HeatmiScheduler.SYSTEM_STATUS: 10,
            HeatmiScheduler.MODULE_STATUS: 20,
            HeatmiScheduler.MAIN_PARAMETERS: 30,
        }

        for info in infos:

            assert info.enabled
            assert info.interval == expected[info.section]
            assert info.seconds_until_refresh is not None

            assert (
                0 < info.seconds_until_refresh <= info.interval
            )

            assert not info.in_progress
            assert info.last_success is not None
            assert info.last_error is None

    finally:

        await scheduler.stop()


def test_unknown_refresh_section():

    client = FakeClient()

    scheduler = HeatmiScheduler(client)

    with pytest.raises(ValueError):

        scheduler.get_refresh_info("unknown_section")