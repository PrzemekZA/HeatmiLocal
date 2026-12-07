"""Tests for independent heating curve control in both zones."""

import asyncio
import base64
from dataclasses import replace
from types import SimpleNamespace

import pytest

from custom_components.heatmi_local.heatmi.exceptions import (
    HeatmiControlConfirmationError,
    HeatmiControlValidationError,
)
from tests.test_client_parameter_control import (
    running_client,
    enable_confirmation,
    get_write_data,
)
from tests.test_parameter_write_policy import (
    create_state,
    change_parameter,
    FLOOR_CURVES,
    RADIATOR_CURVES,
    Policy,
)


ZONES = [(1, 0x01B5, 26), (2, 0x01B7, 28)]


@pytest.mark.parametrize("zone_number,parameter_id,parameter_index", ZONES)
def test_heating_curve_write_rule(zone_number, parameter_id, parameter_index):
    rule = Policy.get_rule(parameter_id)
    assert rule.parameter_id == parameter_id
    assert rule.group_index == 0
    assert rule.parameter_index == parameter_index
    assert rule.enum_dictionary_id == 0x23
    assert Policy.HEATING_CURVE_ZONES[parameter_id] == zone_number


@pytest.mark.asyncio
@pytest.mark.parametrize("zone_number,parameter_id,parameter_index", ZONES)
async def test_heating_curve_write_payload(zone_number, parameter_id, parameter_index):
    async with running_client() as client:
        change_parameter(client.state, id=parameter_id, index=parameter_index)
        enable_confirmation(client)
        await client.set_heating_curve(zone_number, 5)
        data = get_write_data(client)
        assert data[7] == 0
        assert data[8] == parameter_index
        assert data[9:11] == bytes.fromhex("00 05")
        assert client.state.get_parameter.return_value.raw_value == 5


@pytest.mark.parametrize("zone_number,parameter_id,parameter_index", ZONES)
@pytest.mark.parametrize("allowed_curves,raw_value,valid", [
    (FLOOR_CURVES, 5, True), (FLOOR_CURVES, 11, False),
    (RADIATOR_CURVES, 11, True), (RADIATOR_CURVES, 5, False), ((), 5, False),
])
def test_zone_emitter_validation(zone_number, parameter_id, parameter_index, allowed_curves, raw_value, valid):
    state = create_state(allowed_curves)
    change_parameter(state, id=parameter_id, index=parameter_index)
    if valid:
        Policy.validate(state, parameter_id, raw_value)
    else:
        with pytest.raises(HeatmiControlValidationError):
            Policy.validate(state, parameter_id, raw_value)
    state.get_allowed_heating_curves.assert_called_with(zone_number)


@pytest.mark.asyncio
@pytest.mark.parametrize("blocked_zone,other_zone", [(1, 2), (2, 1)])
async def test_uncertain_curve_does_not_block_other_zone(blocked_zone, other_zone):
    async with running_client() as client:
        session_id = client.state.session_id
        client._zone_limits_transitions[blocked_zone] = (session_id, None, None)
        await client._wait_for_zone_limits(other_zone, session_id)
        with pytest.raises(HeatmiControlConfirmationError):
            await client._wait_for_zone_limits(blocked_zone, session_id)
        assert blocked_zone in client._zone_limits_transitions
        assert other_zone not in client._zone_limits_transitions


@pytest.mark.asyncio
@pytest.mark.parametrize("zone_number", [1, 2])
async def test_previous_session_transition_is_removed(zone_number):
    async with running_client() as client:
        session_id = client.state.session_id
        client._zone_limits_transitions[zone_number] = (session_id - 1, None, None)
        await client._wait_for_zone_limits(zone_number, session_id)
        assert zone_number not in client._zone_limits_transitions


def configure_two_zones(client, initial=(0, 0)):
    """Simulate a shared parameter group and independent basic reports."""
    state = client.state
    template = state.get_parameter.return_value
    actual = {index: raw for (_, _, index), raw in zip(ZONES, initial)}
    parameters = {}
    sections = {
        zone: SimpleNamespace(available=True, session_id=state.session_id, last_updated=object(),
                              data=SimpleNamespace(min_temperature=20, max_temperature=45, enabled=True, target_temperature=30))
        for zone, _, _ in ZONES
    }
    state.get_zone.side_effect = sections.__getitem__
    state.get_allowed_heating_curves.side_effect = {1: FLOOR_CURVES, 2: RADIATOR_CURVES}.__getitem__
    state.get_parameter.side_effect = lambda group, index: parameters.get(index) if group == 0 else None
    state.is_zone_temperature_writable.side_effect = lambda zone: sections[zone].data.min_temperature < sections[zone].data.max_temperature
    events = []

    def publish():
        for zone, parameter_id, index in ZONES:
            raw = actual[index]
            parameters[index] = replace(template, id=parameter_id, index=index, name=f"Zone {zone} heating curve", raw_value=raw, value=str(raw))
        section = state.get_parameter_group.return_value
        section.data = tuple(parameters.values())
        section.available = True
        return section.data

    async def read_group(index, force_full=False):
        assert index == 0
        events.append(("read", force_full))
        return publish()

    async def send(dps_id, payload):
        assert dps_id == 140
        data = base64.b64decode(payload)
        assert data[7] == 0
        index = data[8]
        raw = int.from_bytes(data[9:11], "big")
        events.append(("write", index, raw))
        actual[index] = raw

    publish()
    client._group.side_effect = read_group
    client.device.set_dps.side_effect = send
    client.ZONE_LIMITS_TIMEOUT = 0.02
    client.ZONE_LIMITS_CHECK_INTERVAL = 0.001
    return actual, sections, events, publish


@pytest.mark.asyncio
async def test_concurrent_curves_are_serialized():
    async with running_client() as client:
        actual, sections, events, _ = configure_two_zones(client)
        await asyncio.gather(client.set_heating_curve(1, 5), client.set_heating_curve(2, 11))
        assert actual == {26: 5, 28: 11}
        chunks = [events[:3], events[3:]]
        assert all(chunk[0] == ("read", True) and chunk[2] == ("read", False) for chunk in chunks)
        assert {chunk[1] for chunk in chunks} == {("write", 26, 5), ("write", 28, 11)}
        assert client._zone_limits_transitions == {
            zone: (client.state.session_id, sections[zone].last_updated, True) for zone in (1, 2)
        }


@pytest.mark.asyncio
@pytest.mark.parametrize("zone_number,parameter_id,parameter_index", ZONES)
@pytest.mark.parametrize("active", [True, False])
async def test_curve_transition_requires_fresh_matching_limits(zone_number, parameter_id, parameter_index, active):
    async with running_client() as client:
        curve = 5 if zone_number == 1 else 11
        initial = [0, 0]
        initial[zone_number - 1] = 0 if active else curve
        actual, sections, _, _ = configure_two_zones(client, initial)
        section = sections[zone_number]
        previous = section.last_updated
        await client.set_parameter(parameter_id, curve if active else 0)
        assert actual[parameter_index] == (curve if active else 0)
        assert client._zone_limits_transitions[zone_number] == (client.state.session_id, previous, active)
        # A fresh report from the other zone cannot confirm this transition.
        sections[3 - zone_number].last_updated = object()
        section.data.max_temperature = 20 if active else 45
        with pytest.raises(HeatmiControlConfirmationError):
            await client._wait_for_zone_limits(zone_number, client.state.session_id)
        # Fresh but mode-inconsistent limits must also be rejected.
        section.last_updated = object()
        section.data.max_temperature = 45 if active else 20
        with pytest.raises(HeatmiControlConfirmationError):
            await client._wait_for_zone_limits(zone_number, client.state.session_id)
        section.last_updated = object()
        section.data.max_temperature = 20 if active else 45
        await client._wait_for_zone_limits(zone_number, client.state.session_id)
        assert zone_number not in client._zone_limits_transitions
        client.device.set_dps.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("zone_number,parameter_id,parameter_index", ZONES)
@pytest.mark.parametrize("failure", ["send", "readback"])
async def test_failed_curve_write_and_recovery(zone_number, parameter_id, parameter_index, failure):
    async with running_client() as client:
        actual, sections, _, publish = configure_two_zones(client)
        curve = 5 if zone_number == 1 else 11
        send = client.device.set_dps.side_effect
        read = client._group.side_effect

        async def fail_send(dps_id, payload):
            await send(dps_id, payload)
            raise ConnectionError("Simulated uncertain transmission")

        async def fail_read(index, force_full=False):
            if not force_full:
                raise TimeoutError("Simulated readback failure")
            return await read(index, force_full=force_full)

        if failure == "send":
            client.device.set_dps.side_effect = fail_send
        else:
            client._group.side_effect = fail_read
        with pytest.raises(HeatmiControlConfirmationError):
            await client.set_parameter(parameter_id, curve)
        client.device.set_dps.assert_awaited_once()
        assert actual[parameter_index] == curve
        assert client._zone_limits_transitions[zone_number] == (client.state.session_id, sections[zone_number].last_updated, None)
        with pytest.raises(HeatmiControlConfirmationError):
            await client.set_zone_temperature(zone_number, 30)
        # The other zone's unchanged target remains usable even with group unavailable.
        await client.set_zone_temperature(3 - zone_number, 30)
        client.device.set_dps.assert_awaited_once()
        client.device.set_dps.side_effect = send
        client._group.side_effect = read
        publish()
        await client.set_parameter(parameter_id, curve)
        client.device.set_dps.assert_awaited_once()
        assert client._zone_limits_transitions[zone_number][2] is True
        sections[zone_number].last_updated = object()
        sections[zone_number].data.max_temperature = 20
        with pytest.raises(HeatmiControlValidationError):
            await client.set_zone_temperature(zone_number, 30)
        assert zone_number not in client._zone_limits_transitions
        client.device.set_dps.assert_awaited_once()
