"""Regression tests for delayed zone limits after curve changes."""

import asyncio
import base64
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from custom_components.heatmi_local.heatmi.exceptions import HeatmiControlValidationError
from tests import test_client_zone_control
from tests.test_client_zone_control import decode, report

heatmi_client_fixture = test_client_zone_control.client


@pytest.mark.asyncio
@pytest.mark.parametrize('curve', [5, 0])
async def test_delayed_limits_after_curve_change(heatmi_client_fixture, curve):
    client = heatmi_client_fixture
    original = 0 if curve else 5
    actual = original
    events = []
    sent = asyncio.Event()
    release = asyncio.Event()
    readback = asyncio.Event()
    if original:
        report(client, 1, min_temperature=30, max_temperature=30)
    rule = SimpleNamespace(group_index=0, parameter_index=26, parameter_id=0x01B5)

    def parameter(*args, **kwargs):
        return SimpleNamespace(id=0x01B5, group_index=0, index=26, raw_value=actual, has_value=True)

    async def read_group(*args, **kwargs):
        events.append(('read', actual))
        if actual != original:
            readback.set()
        return (parameter(),)

    async def send(dps, payload):
        nonlocal actual
        events.append(('write', dps))
        if dps == 140:
            actual = int.from_bytes(base64.b64decode(payload)[9:11], 'big')
            assert actual == curve
            sent.set()
            await asyncio.wait_for(release.wait(), 2)
        else:
            number, enabled, temperature = decode(dps, payload)
            assert number == 1
            report(client, 1, enabled=enabled, target_temperature=temperature)

    client.device.set_dps.side_effect = send
    client.PARAMETER_CONFIRMATION_DELAY = 0
    # Stub only parameter metadata and group I/O; keep actual zone state,
    # control methods and queue. Parameter policy has its own unit tests.
    with patch('custom_components.heatmi_local.heatmi.client.HeatmiParameterWritePolicy.validate', return_value=rule), patch.object(client.state, 'get_parameter', side_effect=parameter), patch.object(client, '_read_parameter_group_for_control', new=AsyncMock(side_effect=read_group)):
        first = asyncio.create_task(client.set_heating_curve(1, curve))
        second = None
        try:
            await asyncio.wait_for(sent.wait(), 2)
            second = asyncio.create_task(client.set_zone_temperature(1, 35))
            async with asyncio.timeout(2):
                while not client.queue.pending_count:
                    await asyncio.sleep(0)
            assert events == [('read', original), ('write', 140)]
            release.set()
            # No new DPS 106 report has arrived yet. Allow the worker to
            # progress, then provide the new limits. A temperature write
            # before this report is unsafe; an early rejection on unlock
            # is also undesirable.
            await asyncio.wait_for(readback.wait(), 2)
            for _ in range(10):
                await asyncio.sleep(0)
            assert ('write', 107) not in events
            report(client, 1, min_temperature=30 if curve else 20, max_temperature=30 if curve else 45)
            await asyncio.wait_for(first, 2)
            if curve:
                with pytest.raises(HeatmiControlValidationError):
                    await asyncio.wait_for(second, 2)
                assert ('write', 107) not in events
            else:
                await asyncio.wait_for(second, 2)
                assert client.state.zone1.data.target_temperature == 35
        finally:
            release.set()
            tasks = [task for task in (first, second) if task is not None]
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
