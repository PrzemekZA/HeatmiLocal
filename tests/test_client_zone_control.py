"""Unit tests for heating zone control."""

import asyncio
import base64
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

from custom_components.heatmi_local.heatmi.client import HeatmiClient
from custom_components.heatmi_local.heatmi.decoders.basic import (
    HeatPumpBasicState, HeatPumpZoneState, HeatPumpDhwState, HeatingEmitterType,
)
from custom_components.heatmi_local.heatmi.exceptions import (
    HeatmiControlConfirmationError, HeatmiControlValidationError, HeatmiNotReadyError,
)
from custom_components.heatmi_local.heatmi.request_queue import HeatmiRequestPriority as Priority


def report(client, number, **changes):
    zone = replace(client.state.get_zone(number).data, **changes)
    client.state.update_basic(HeatPumpBasicState(**{f"zone{number}": zone}), client.state.session_id)


def decode(dps, payload):
    assert dps in (107, 109)
    data = base64.b64decode(payload, validate=True)
    assert len(data) == 244
    assert data[0] == 0 and data[1] in (0, 1)
    assert data[4:] == bytes(240)
    return (dps - 105) // 2, bool(data[1]), int.from_bytes(data[2:4], "big", signed=True)


@pytest_asyncio.fixture
async def client():
    device = AsyncMock()
    client = HeatmiClient(device, AsyncMock(), AsyncMock())
    client.ZONE_CONFIRMATION_TIMEOUT = 0.08
    client.ZONE_CONFIRMATION_CHECK_INTERVAL = 0.005
    session = client.state.start_session()
    zone = HeatPumpZoneState(
        dps_id=106, zone_number=1, enabled=True, target_temperature=30,
        min_temperature=20, max_temperature=45, measured_temperature=27.0,
        heating_emitter_type=HeatingEmitterType.FLOOR_HEATING,
        heating_active=False, raw_data=bytes(244),
    )
    dhw = HeatPumpDhwState(dps_id=110, enabled=True, target_temperature=45,
                          min_temperature=30, max_temperature=60, current_temperature=42.0,
                          heating_active=False, raw_data=bytes(244))
    client.state.update_basic(HeatPumpBasicState(zone1=zone, zone2=replace(zone, dps_id=108, zone_number=2), dhw=dhw), session)
    client.state.set_ready(session)
    async def confirm(dps, payload):
        number, enabled, temperature = decode(dps, payload)
        report(client, number, enabled=enabled, target_temperature=temperature)
    device.set_dps.side_effect = confirm
    await client.queue.start()
    try:
        yield client
    finally:
        await client.queue.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("number", [1, 2])
@pytest.mark.parametrize("operation", ["enable", "disable", "temperature", "combined"])
async def test_control(client, number, operation):
    other = client.state.get_zone(3 - number)
    dhw = client.state.dhw
    if operation == "enable":
        report(client, number, enabled=False)
        await client.set_zone_enabled(number, True)
        expected = (number, True, 30)
    elif operation == "disable":
        await client.set_zone_enabled(number, False)
        expected = (number, False, 30)
    elif operation == "temperature":
        report(client, number, enabled=False)
        await client.set_zone_temperature(number, 35)
        expected = (number, False, 35)
    else:
        await client.set_zone(number, False, 35)
        expected = (number, False, 35)
    client.device.set_dps.assert_awaited_once()
    assert decode(*client.device.set_dps.call_args.args) == expected
    assert client.state.get_zone(3 - number) == other
    assert client.state.dhw == dhw


@pytest.mark.asyncio
@pytest.mark.parametrize("number", [0, 3, -1, True, "1", None, 1.0])
async def test_invalid_zone(client, number):
    with pytest.raises(HeatmiControlValidationError):
        await client.set_zone_enabled(number, False)
    client.device.set_dps.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("value", [19, 46, True, None, "30", 30.5, 32768, -32769])
async def test_invalid_temperature(client, value):
    with pytest.raises(HeatmiControlValidationError):
        await client.set_zone_temperature(1, value)
    client.device.set_dps.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("value", [0, 1, None, "true"])
async def test_invalid_enabled(client, value):
    with pytest.raises(HeatmiControlValidationError):
        await client.set_zone_enabled(1, value)
    client.device.set_dps.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("value", [20, 45])
async def test_limits(client, value):
    await client.set_zone_temperature(1, value)
    assert client.state.zone1.data.target_temperature == value


@pytest.mark.asyncio
async def test_noop(client):
    await client.set_zone_enabled(1, True)
    await client.set_zone_temperature(1, 30)
    await client.set_zone(1, True, 30)
    client.device.set_dps.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("minimum,maximum", [(30, 30), (45, 20)])
async def test_locked_temperature(client, minimum, maximum):
    report(client, 1, min_temperature=minimum, max_temperature=maximum)
    with pytest.raises(HeatmiControlValidationError):
        await client.set_zone_temperature(1, 30)
    with pytest.raises(HeatmiControlValidationError):
        await client.set_zone(1, False, 30)
    client.device.set_dps.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("number", [1, 2])
async def test_curve_changes_target_during_confirmation(client, number):
    report(client, number, min_temperature=30, max_temperature=30)
    async def confirm(dps, payload):
        assert decode(dps, payload) == (number, False, 30)
        report(client, number, enabled=False, target_temperature=32, min_temperature=32, max_temperature=32)
    client.device.set_dps.side_effect = confirm
    await client.set_zone_enabled(number, False)
    client.device.set_dps.assert_awaited_once()


@pytest.mark.asyncio
async def test_retry_uses_latest_curve_target(client):
    report(client, 1, min_temperature=30, max_temperature=30)
    async def confirm(dps, payload):
        if client.device.set_dps.await_count == 1:
            assert decode(dps, payload) == (1, False, 30)
            report(client, 1, target_temperature=32, min_temperature=32, max_temperature=32)
        else:
            assert decode(dps, payload) == (1, False, 32)
            report(client, 1, enabled=False)
    client.device.set_dps.side_effect = confirm
    await client.set_zone_enabled(1, False)
    assert client.device.set_dps.await_count == 2


@pytest.mark.asyncio
async def test_retry_revalidates_limits(client):
    async def confirm(dps, payload):
        report(client, 1, min_temperature=30, max_temperature=30)
    client.device.set_dps.side_effect = confirm
    with pytest.raises(HeatmiControlValidationError):
        await client.set_zone_temperature(1, 35)
    client.device.set_dps.assert_awaited_once()


@pytest.mark.asyncio
async def test_wrong_zone_cannot_confirm(client):
    async def confirm(dps, payload):
        report(client, 2, enabled=False, target_temperature=35)
    client.device.set_dps.side_effect = confirm
    with pytest.raises(HeatmiControlConfirmationError):
        await client.set_zone(1, False, 35)
    assert client.device.set_dps.await_count == 3
    assert client.state.zone1.data.enabled is True
    assert client.state.zone1.data.target_temperature == 30


@pytest.mark.asyncio
async def test_no_optimistic_update_or_confirmation(client):
    client.device.set_dps.side_effect = None
    before = client.state.zone1
    with pytest.raises(HeatmiControlConfirmationError):
        await client.set_zone_temperature(1, 35)
    assert client.device.set_dps.await_count == 3
    assert client.state.zone1 == before


@pytest.mark.asyncio
async def test_send_error_not_retried(client):
    client.device.set_dps.side_effect = OSError("send failed")
    with pytest.raises(OSError):
        await client.set_zone_enabled(1, False)
    client.device.set_dps.assert_awaited_once()


@pytest.mark.asyncio
async def test_disconnect(client):
    client.state.set_disconnected(client.state.session_id)
    with pytest.raises(HeatmiNotReadyError):
        await client.set_zone_enabled(1, False)
    client.device.set_dps.assert_not_awaited()


@pytest.mark.asyncio
async def test_disconnect_after_send(client):
    async def disconnect(dps, payload):
        client.state.set_disconnected(client.state.session_id)
    client.device.set_dps.side_effect = disconnect
    with pytest.raises(HeatmiNotReadyError):
        await client.set_zone_enabled(1, False)
    client.device.set_dps.assert_awaited_once()


@pytest.mark.asyncio
async def test_limits_changed_while_queued(client):
    started = asyncio.Event()
    release = asyncio.Event()
    async def blocker():
        started.set()
        await release.wait()
    future = client.queue.submit("blocker", blocker, Priority.BACKGROUND)
    await asyncio.wait_for(started.wait(), 2)
    task = asyncio.create_task(client.set_zone_temperature(1, 35))
    try:
        async with asyncio.timeout(2):
            while not client.queue.pending_count:
                await asyncio.sleep(0)
        report(client, 1, min_temperature=30, max_temperature=30)
        release.set()
        await future
        with pytest.raises(HeatmiControlValidationError):
            await task
        client.device.set_dps.assert_not_awaited()
    finally:
        release.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, future, return_exceptions=True)


@pytest.mark.asyncio
async def test_concurrent_controls(client):
    await asyncio.gather(client.set_zone_enabled(1, False), client.set_zone_temperature(1, 35), client.set_zone_temperature(2, 40))
    assert client.state.zone1.data.enabled is False
    assert client.state.zone1.data.target_temperature == 35
    assert client.state.zone2.data.target_temperature == 40
    assert client.device.set_dps.await_count == 3
