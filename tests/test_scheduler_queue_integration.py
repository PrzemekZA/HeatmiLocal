"""Integration tests for the scheduler and request queue."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.heatmi_local.heatmi.request_queue import (
    HeatmiRequestPriority as Priority,
)
from custom_components.heatmi_local.heatmi.scheduler import (
    HeatmiScheduler,
    HeatmiSchedulerConfig,
)
from tests import test_client_zone_control


heatmi_client_fixture = test_client_zone_control.client


async def wait_until(condition, timeout=2):
    async with asyncio.timeout(timeout):
        while not condition():
            await asyncio.sleep(0.001)


@pytest.mark.asyncio
async def test_manual_refresh_promotes_scheduled_request(heatmi_client_fixture):
    client = heatmi_client_fixture
    queue = client.queue
    started = asyncio.Event()
    release = asyncio.Event()
    order = []
    tasks = []

    async def blocker():
        started.set()
        await release.wait()

    async def system():
        order.append("system")
        return {}

    async def module():
        order.append("module")
        return {}

    client._system = AsyncMock(side_effect=system)
    client._module = AsyncMock(side_effect=module)

    scheduler = HeatmiScheduler(client, HeatmiSchedulerConfig(0.02, 0.02, 0))

    try:
        active = queue.submit("blocker", blocker, Priority.BACKGROUND)
        await asyncio.wait_for(started.wait(), 2)

        await scheduler.start()
        await wait_until(lambda: queue.pending_count == 2)

        assert [r.priority for r in queue.pending_requests] == [
            Priority.SYSTEM_STATUS,
            Priority.MODULE_STATUS,
        ]

        manual = asyncio.create_task(client.read_module_status())
        tasks.append(manual)

        await wait_until(lambda: queue.pending_requests[0].priority == Priority.MANUAL_REFRESH)

        assert queue.pending_count == 2
        assert queue.pending_requests[0].key == client.state.SECTION_MODULE_STATUS

        scheduler.update_config(HeatmiSchedulerConfig(0, 0, 0))

        release.set()

        await asyncio.wait_for(active, 2)
        await asyncio.wait_for(manual, 2)
        await wait_until(lambda: queue.is_idle)

        assert order == ["module", "system"]

        client._module.assert_awaited_once()
        client._system.assert_awaited_once()

        assert queue.statistics.deduplicated == 1

    finally:
        release.set()
        await scheduler.stop()

        for task in tasks:
            if not task.done():
                task.cancel()

        await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.asyncio
async def test_control_precedes_pending_scheduled_reads(heatmi_client_fixture):
    client = heatmi_client_fixture
    queue = client.queue
    started = asyncio.Event()
    release = asyncio.Event()
    order = []
    tasks = []

    async def blocker():
        started.set()
        await release.wait()

    async def system():
        order.append("system")
        return {}

    async def module():
        order.append("module")
        return {}

    original_confirm = client.device.set_dps.side_effect

    async def control(dps, payload):
        order.append("control")
        await original_confirm(dps, payload)

    client._system = AsyncMock(side_effect=system)
    client._module = AsyncMock(side_effect=module)
    client.device.set_dps.side_effect = control

    scheduler = HeatmiScheduler(client, HeatmiSchedulerConfig(0.02, 0.02, 0))

    try:
        active = queue.submit("blocker", blocker, Priority.BACKGROUND)
        await asyncio.wait_for(started.wait(), 2)

        await scheduler.start()
        await wait_until(lambda: queue.pending_count == 2)

        write = asyncio.create_task(client.set_zone_temperature(1, 35))
        tasks.append(write)

        await wait_until(lambda: queue.pending_count == 3)

        assert [r.priority for r in queue.pending_requests] == [
            Priority.CONTROL,
            Priority.SYSTEM_STATUS,
            Priority.MODULE_STATUS,
        ]

        scheduler.update_config(HeatmiSchedulerConfig(0, 0, 0))

        release.set()

        await asyncio.wait_for(active, 2)
        await asyncio.wait_for(write, 2)
        await wait_until(lambda: queue.is_idle)

        assert order == ["control", "system", "module"]
        assert client.state.zone1.data.target_temperature == 35

        client.device.set_dps.assert_awaited_once()
        client._system.assert_awaited_once()
        client._module.assert_awaited_once()

    finally:
        release.set()
        await scheduler.stop()

        for task in tasks:
            if not task.done():
                task.cancel()

        await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.asyncio
async def test_external_change_promotes_scheduled_parameter_read(heatmi_client_fixture):
    client = heatmi_client_fixture
    queue = client.queue
    started = asyncio.Event()
    release = asyncio.Event()
    order = []
    tasks = []

    async def blocker():
        started.set()
        await release.wait()

    async def system():
        order.append("system")
        return {}

    async def group(index):
        assert index == 0
        order.append("group")
        return {}

    client._system = AsyncMock(side_effect=system)
    client._group = AsyncMock(side_effect=group)

    client.resolver = MagicMock()
    client.resolver.dictionary.has_parameter_group.side_effect = lambda index: index == 0

    scheduler = HeatmiScheduler(client, HeatmiSchedulerConfig(0.02, 0, 0.02))

    try:
        active = queue.submit("blocker", blocker, Priority.BACKGROUND)
        await asyncio.wait_for(started.wait(), 2)

        await scheduler.start()
        await wait_until(lambda: queue.pending_count == 2)

        assert [r.priority for r in queue.pending_requests] == [
            Priority.SYSTEM_STATUS,
            Priority.MAIN_PARAMETERS,
        ]

        client._external.add(0)

        external = asyncio.create_task(client._refresh_external())
        tasks.append(external)

        await wait_until(lambda: queue.pending_requests[0].priority == Priority.EXTERNAL_CHANGE)

        assert queue.pending_count == 2
        assert queue.pending_requests[0].key == client.state.parameter_group_section(0)

        scheduler.update_config(HeatmiSchedulerConfig(0, 0, 0))

        release.set()

        await asyncio.wait_for(active, 2)
        await asyncio.wait_for(external, 2)
        await wait_until(lambda: queue.is_idle)

        assert order == ["group", "system"]

        client._group.assert_awaited_once_with(0)
        client._system.assert_awaited_once()

        assert queue.statistics.deduplicated == 1

    finally:
        release.set()
        await scheduler.stop()

        for task in tasks:
            if not task.done():
                task.cancel()

        await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.asyncio
async def test_long_control_does_not_accumulate_scheduled_requests(heatmi_client_fixture):
    client = heatmi_client_fixture
    queue = client.queue
    started = asyncio.Event()
    release = asyncio.Event()
    order = []

    async def control():
        order.append("control_started")
        started.set()
        await release.wait()
        order.append("control_completed")

    async def system():
        order.append("system")
        return {}

    async def module():
        order.append("module")
        return {}

    async def group(index):
        assert index == 0
        order.append("group")
        return {}

    client._system = AsyncMock(side_effect=system)
    client._module = AsyncMock(side_effect=module)
    client._group = AsyncMock(side_effect=group)

    scheduler = HeatmiScheduler(client, HeatmiSchedulerConfig(0.01, 0.01, 0.01))

    try:
        active = queue.submit("long_control", control, Priority.CONTROL)
        await asyncio.wait_for(started.wait(), 2)

        await scheduler.start()
        await wait_until(lambda: queue.pending_count == 3)

        for _ in range(10):
            await asyncio.sleep(0.02)

            assert queue.pending_count == 3
            assert queue.active_request.priority == Priority.CONTROL

            assert [r.priority for r in queue.pending_requests] == [
                Priority.SYSTEM_STATUS,
                Priority.MODULE_STATUS,
                Priority.MAIN_PARAMETERS,
            ]

            assert all(info.in_progress for info in scheduler.get_all_refresh_info())

        assert order == ["control_started"]
        assert queue.statistics.submitted == 4
        assert queue.statistics.deduplicated == 0

        scheduler.update_config(HeatmiSchedulerConfig(0, 0, 0))

        release.set()

        await asyncio.wait_for(active, 2)
        await wait_until(lambda: queue.is_idle)

        assert order == [
            "control_started",
            "control_completed",
            "system",
            "module",
            "group",
        ]

        client._system.assert_awaited_once()
        client._module.assert_awaited_once()
        client._group.assert_awaited_once_with(0)

        assert queue.statistics.completed == 4

    finally:
        release.set()
        await scheduler.stop()