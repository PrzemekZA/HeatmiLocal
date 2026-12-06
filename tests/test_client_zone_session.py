"""Verify heating zone control isolation across connection sessions."""

import asyncio

import pytest

from custom_components.heatmi_local.heatmi.decoders.basic import HeatPumpBasicState
from custom_components.heatmi_local.heatmi.exceptions import HeatmiNotReadyError
from custom_components.heatmi_local.heatmi.request_queue import HeatmiRequestPriority as Priority
from tests.test_client_zone_control import client, decode, report  # noqa: F401


def reconnect(heatmi_client):
    """Simulate a new synchronized session without network I/O."""
    state = heatmi_client.state
    basic = HeatPumpBasicState(zone1=state.zone1.data, zone2=state.zone2.data, dhw=state.dhw.data)
    previous = state.session_id
    state.set_disconnected(previous)
    session = state.start_session()
    assert session != previous
    state.update_basic(basic, session)
    state.set_ready(session)
    assert state.is_ready
    return session


@pytest.mark.asyncio
async def test_queued_command_rejected_after_session_change(client):  # noqa: F811
    started = asyncio.Event()
    release = asyncio.Event()

    async def blocker():
        started.set()
        await release.wait()

    future = client.queue.submit("blocker", blocker, Priority.BACKGROUND)
    task = None
    try:
        await asyncio.wait_for(started.wait(), 2)
        task = asyncio.create_task(client.set_zone_temperature(1, 35))
        async with asyncio.timeout(2):
            while not client.queue.pending_count:
                await asyncio.sleep(0)
        reconnect(client)
        release.set()
        await future
        with pytest.raises(HeatmiNotReadyError):
            await task
        client.device.set_dps.assert_not_awaited()
    finally:
        release.set()
        if task is not None:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await asyncio.gather(future, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("matching_report", [False, True])
async def test_new_session_cannot_confirm_old_command(client, matching_report):  # noqa: F811
    async def send(dps, payload):
        assert decode(dps, payload) == (1, False, 30)
        reconnect(client)
        if matching_report:
            report(client, 1, enabled=False)

    client.device.set_dps.side_effect = send
    with pytest.raises(HeatmiNotReadyError):
        await client.set_zone_enabled(1, False)
    client.device.set_dps.assert_awaited_once()
    assert client.state.zone1.data.enabled is (not matching_report)


@pytest.mark.asyncio
async def test_new_command_succeeds_after_session_change(client):  # noqa: F811
    original_confirmation = client.device.set_dps.side_effect

    async def send(dps, payload):
        assert decode(dps, payload) == (1, False, 30)
        reconnect(client)

    client.device.set_dps.side_effect = send
    with pytest.raises(HeatmiNotReadyError):
        await client.set_zone_enabled(1, False)
    client.device.set_dps.assert_awaited_once()
    client.device.set_dps.side_effect = original_confirmation
    await client.set_zone_temperature(1, 35)
    assert client.device.set_dps.await_count == 2
    assert decode(*client.device.set_dps.call_args.args) == (1, True, 35)
    assert client.state.zone1.data.target_temperature == 35
