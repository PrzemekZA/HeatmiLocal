from dataclasses import replace
from unittest.mock import patch

import pytest

from custom_components.heatmi_local.heatmi.decoders.basic import (
    HeatPumpBasicState,
    HeatPumpZoneState,
)
from custom_components.heatmi_local.heatmi.state import HeatmiState


def update_zone(state, zone_number, minimum=20, maximum=45, enabled=True):
    zone = HeatPumpZoneState(
        dps_id=106 if zone_number == 1 else 108,
        zone_number=zone_number,
        enabled=enabled,
        target_temperature=30,
        max_temperature=maximum,
        min_temperature=minimum,
        measured_temperature=25.0,
        heating_emitter_type=None,
        heating_active=None,
        raw_data=bytes(244),
    )
    report = HeatPumpBasicState(**{f"zone{zone_number}": zone})
    assert state.update_basic(report, state.session_id)


def ready_state():
    state = HeatmiState()
    state.start_session()
    assert state.set_ready(state.session_id)
    return state


@pytest.mark.parametrize("zone_number", [1, 2])
@pytest.mark.parametrize(
    ("minimum", "maximum", "expected"),
    [(20, 45, True), (30, 30, False), (45, 20, False),
     (None, 45, False), (20, None, False)],
)
def test_limits(zone_number, minimum, maximum, expected):
    state = ready_state()
    update_zone(state, zone_number, minimum, maximum)
    assert state.is_zone_temperature_writable(zone_number) is expected


@pytest.mark.parametrize("zone_number", [1, 2])
def test_disabled_zone(zone_number):
    state = ready_state()
    update_zone(state, zone_number, enabled=False)
    assert state.is_zone_temperature_writable(zone_number)


@pytest.mark.parametrize("zone_number", [1, 2])
def test_connection_lifecycle(zone_number):
    state = HeatmiState()
    assert not state.is_zone_temperature_writable(zone_number)
    session = state.start_session()
    update_zone(state, zone_number)
    assert not state.is_zone_temperature_writable(zone_number)
    assert state.set_ready(session)
    assert state.is_zone_temperature_writable(zone_number)
    assert state.set_disconnected(session)
    assert not state.is_zone_temperature_writable(zone_number)
    new_session = state.start_session()
    assert state.set_ready(new_session)
    assert not state.is_zone_temperature_writable(zone_number)
    update_zone(state, zone_number)
    assert state.is_zone_temperature_writable(zone_number)


@pytest.mark.parametrize("zone_number", [1, 2])
def test_unavailable_and_old_session(zone_number):
    state = ready_state()
    assert not state.is_zone_temperature_writable(zone_number)
    update_zone(state, zone_number)
    old = replace(state.get_zone(zone_number), session_id=0)
    with patch.object(state, "get_zone", return_value=old):
        assert not state.is_zone_temperature_writable(zone_number)
    assert state.set_section_error(f"zone{zone_number}", "test", state.session_id)
    assert not state.is_zone_temperature_writable(zone_number)


def test_dynamic_independent_limits():
    state = ready_state()
    update_zone(state, 1, 30, 30)
    update_zone(state, 2)
    assert not state.is_zone_temperature_writable(1)
    assert state.is_zone_temperature_writable(2)
    update_zone(state, 1)
    update_zone(state, 2, 30, 30)
    assert state.is_zone_temperature_writable(1)
    assert not state.is_zone_temperature_writable(2)


@pytest.mark.parametrize("zone_number", [1, 2])
def test_cached_curve_is_not_consulted(zone_number):
    state = ready_state()
    update_zone(state, zone_number)
    with patch.object(state, "get_heating_curve", side_effect=AssertionError):
        assert state.is_zone_temperature_writable(zone_number)


@pytest.mark.parametrize("zone_number", [0, 3, True, "1"])
def test_invalid_zone(zone_number):
    state = ready_state()
    with pytest.raises(ValueError):
        state.is_zone_temperature_writable(zone_number)
