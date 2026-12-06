"""Integration tests for request queue cleanup and client reconnection."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.heatmi_local.heatmi.decoders.basic import (
    HeatPumpBasicState,
)
from custom_components.heatmi_local.heatmi.request_queue import (
    HeatmiRequestCancelledError,
    HeatmiRequestPriority as Priority,
)
from custom_components.heatmi_local.heatmi.scheduler import (
    HeatmiScheduler,
    HeatmiSchedulerConfig,
)
from tests import test_client_zone_control


heatmi_client_fixture = test_client_zone_control.client


async def wait_until(condition, timeout=5):
    async with asyncio.timeout(timeout):
        while not condition():
            await asyncio.sleep(0.001)


@pytest.mark.asyncio
async def test_disconnect_and_reconnect_with_pending_requests(heatmi_client_fixture):
    client = heatmi_client_fixture
    queue = client.queue

    client.device.add_dps_callback = MagicMock()
    client.device.add_error_callback = MagicMock()
    client.device.remove_dps_callback = MagicMock()
    client.device.remove_error_callback = MagicMock()

    basic = client.state.zone1.data
    dhw = client.state.dhw.data

    started = asyncio.Event()
    cancelled = asyncio.Event()
    reconnect_started = asyncio.Event()
    allow_reconnect = asyncio.Event()

    tasks = []
    order = []
    sessions = []

    original_confirm = client.device.set_dps.side_effect

    async def synchronize():
        session = client.state.session_id
        sessions.append(session)

        if len(sessions) > 1:
            reconnect_started.set()
            await allow_reconnect.wait()

        client.state.update_basic(HeatPumpBasicState(zone1=basic, dhw=dhw), session)

    async def blocker():
        started.set()

        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    async def system():
        order.append(("system", client.state.session_id))
        return {}

    async def control(dps, payload):
        order.append(("control", client.state.session_id))
        await original_confirm(dps, payload)

    client._synchronize = AsyncMock(side_effect=synchronize)
    client._system = AsyncMock(side_effect=system)
    client.device.set_dps.side_effect = control

    await queue.stop()

    scheduler = HeatmiScheduler(client, HeatmiSchedulerConfig(0.02, 0, 0))
    runner = asyncio.create_task(client._run())

    try:
        await wait_until(lambda: len(sessions) == 1 and client.state.is_ready)

        first_session = client.state.session_id

        active = queue.submit("blocker", blocker, Priority.BACKGROUND)

        await asyncio.wait_for(started.wait(), 2)

        await scheduler.start()

        await wait_until(lambda: queue.pending_count == 1)

        old_control = asyncio.create_task(client.set_zone_temperature(1, 35))
        tasks.append(old_control)

        await wait_until(lambda: queue.pending_count == 2)

        assert [r.priority for r in queue.pending_requests] == [
            Priority.CONTROL,
            Priority.SYSTEM_STATUS,
        ]

        client.device.set_dps.assert_not_awaited()

        client._on_error(ConnectionError("Simulated connection loss"))

        await wait_until(lambda: not queue.is_running and queue.is_idle)
        await asyncio.wait_for(cancelled.wait(), 2)

        with pytest.raises(HeatmiRequestCancelledError):
            await active

        with pytest.raises(HeatmiRequestCancelledError):
            await old_control

        assert not client.state.is_ready
        assert queue.pending_count == 0
        assert queue.active_request is None
        assert order == []

        client.device.set_dps.assert_not_awaited()

        await asyncio.wait_for(reconnect_started.wait(), 5)

        assert client.state.session_id != first_session
        assert not client.state.is_ready
        assert queue.is_running
        assert queue.pending_count == 0

        await asyncio.sleep(0.1)

        assert order == []
        client.device.set_dps.assert_not_awaited()

        allow_reconnect.set()

        await wait_until(lambda: client.state.is_ready)

        second_session = client.state.session_id

        await wait_until(lambda: ("system", second_session) in order)

        assert all(session == second_session for _, session in order)

        client.device.set_dps.assert_not_awaited()

        await asyncio.wait_for(client.set_zone_temperature(1, 40), 2)

        assert client.state.zone1.data.target_temperature == 40
        assert ("control", second_session) in order

        client.device.set_dps.assert_awaited_once()

        assert client.device.connect.await_count == 2
        assert client.device.disconnect.await_count >= 1

    finally:
        allow_reconnect.set()

        await scheduler.stop()

        runner.cancel()
        await asyncio.gather(runner, return_exceptions=True)

        for task in tasks:
            if not task.done():
                task.cancel()

        await asyncio.gather(*tasks, return_exceptions=True)

        await queue.stop()

    client.device.add_dps_callback.assert_called_once_with(client._on_dps)
    client.device.add_error_callback.assert_called_once_with(client._on_error)
    client.device.remove_dps_callback.assert_called_once_with(client._on_dps)
    client.device.remove_error_callback.assert_called_once_with(client._on_error)