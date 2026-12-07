"""Concurrent DHW and zone 1 control tests."""

import asyncio
import base64
from dataclasses import replace

import pytest

from custom_components.heatmi_local.heatmi.decoders.basic import HeatPumpBasicState
from custom_components.heatmi_local.heatmi.exceptions import HeatmiControlConfirmationError
from tests import test_client_zone_control
from tests.test_client_zone_control import decode, report

heatmi_client_fixture = test_client_zone_control.client


def confirm_dhw(heatmi_client, payload):
    data = base64.b64decode(payload, validate=True)
    assert len(data) == 244
    assert data[0] == 0 and data[1] in (0, 1)
    assert data[4:] == bytes(240)
    dhw = replace(heatmi_client.state.dhw.data, enabled=bool(data[1]), target_temperature=int.from_bytes(data[2:4], 'big'))
    heatmi_client.state.update_basic(HeatPumpBasicState(dhw=dhw), heatmi_client.state.session_id)


def confirm_zone(heatmi_client, dps, payload):
    number, enabled, temperature = decode(dps, payload)
    assert number == 1
    report(heatmi_client, number, enabled=enabled, target_temperature=temperature)


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', ['temperature', 'enabled'])
async def test_concurrent_dhw_and_zone(heatmi_client_fixture, operation):
    if operation == 'enabled':
        dhw = replace(heatmi_client_fixture.state.dhw.data, enabled=False)
        heatmi_client_fixture.state.update_basic(HeatPumpBasicState(dhw=dhw), heatmi_client_fixture.state.session_id)
    async def confirm(dps, payload):
        if dps == 111:
            before = heatmi_client_fixture.state.zone1
            confirm_dhw(heatmi_client_fixture, payload)
            assert heatmi_client_fixture.state.zone1 == before
        else:
            before = heatmi_client_fixture.state.dhw
            confirm_zone(heatmi_client_fixture, dps, payload)
            assert heatmi_client_fixture.state.dhw == before
    heatmi_client_fixture.device.set_dps.side_effect = confirm
    if operation == 'temperature':
        await asyncio.gather(heatmi_client_fixture.set_dhw_temperature(50), heatmi_client_fixture.set_zone_temperature(1, 35))
        assert heatmi_client_fixture.state.dhw.data.target_temperature == 50
        assert heatmi_client_fixture.state.zone1.data.target_temperature == 35
        assert heatmi_client_fixture.state.dhw.data.enabled is True
        assert heatmi_client_fixture.state.zone1.data.enabled is True
    else:
        await asyncio.gather(heatmi_client_fixture.set_dhw_enabled(True), heatmi_client_fixture.set_zone_enabled(1, False))
        assert heatmi_client_fixture.state.dhw.data.enabled is True
        assert heatmi_client_fixture.state.zone1.data.enabled is False
        assert heatmi_client_fixture.state.dhw.data.target_temperature == 45
        assert heatmi_client_fixture.state.zone1.data.target_temperature == 30
    assert heatmi_client_fixture.device.set_dps.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize('first_dps', [107, 111])
async def test_wait_for_confirmation_before_next_write(heatmi_client_fixture, first_dps):
    sent = asyncio.Event()
    payloads = []
    heatmi_client_fixture.ZONE_CONFIRMATION_TIMEOUT = 2.0
    heatmi_client_fixture.DHW_CONFIRMATION_TIMEOUT = 2.0
    async def send(dps, payload):
        payloads.append((dps, payload))
        if len(payloads) == 1:
            sent.set()
        elif dps == 111:
            confirm_dhw(heatmi_client_fixture, payload)
        else:
            confirm_zone(heatmi_client_fixture, dps, payload)
    heatmi_client_fixture.device.set_dps.side_effect = send
    async def zone():
        await heatmi_client_fixture.set_zone_temperature(1, 35)
    async def dhw():
        await heatmi_client_fixture.set_dhw_temperature(50)
    first, second = (zone, dhw) if first_dps == 107 else (dhw, zone)
    tasks = [asyncio.create_task(first())]
    try:
        await asyncio.wait_for(sent.wait(), 1)
        tasks.append(asyncio.create_task(second()))
        async with asyncio.timeout(1):
            while not heatmi_client_fixture.queue.pending_count:
                await asyncio.sleep(0)
        assert heatmi_client_fixture.device.set_dps.await_count == 1
        assert payloads[0][0] == first_dps
        assert not tasks[0].done()
        assert not tasks[1].done()
        dps, payload = payloads[0]
        if dps == 111:
            confirm_dhw(heatmi_client_fixture, payload)
        else:
            confirm_zone(heatmi_client_fixture, dps, payload)
        await asyncio.wait_for(asyncio.gather(*tasks), 3)
        assert [dps for dps, _ in payloads] == [first_dps, 218 - first_dps]
        assert heatmi_client_fixture.state.dhw.data.target_temperature == 50
        assert heatmi_client_fixture.state.zone1.data.target_temperature == 35
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.asyncio
async def test_confirmation_failure_does_not_block_next_control(heatmi_client_fixture):
    sent = asyncio.Event()
    writes = []
    async def send(dps, payload):
        writes.append(dps)
        if dps == 107:
            sent.set()
        else:
            assert dps == 111
            confirm_dhw(heatmi_client_fixture, payload)
    heatmi_client_fixture.device.set_dps.side_effect = send
    tasks = [asyncio.create_task(heatmi_client_fixture.set_zone_temperature(1, 35))]
    try:
        await asyncio.wait_for(sent.wait(), 1)
        tasks.append(asyncio.create_task(heatmi_client_fixture.set_dhw_temperature(50)))
        results = await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), 3)
        assert isinstance(results[0], HeatmiControlConfirmationError)
        assert results[1] is None
        assert writes == [107, 107, 107, 111]
        assert heatmi_client_fixture.state.zone1.data.target_temperature == 30
        assert heatmi_client_fixture.state.dhw.data.target_temperature == 50
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
