"""Defrost decoding and attribution from spontaneous basic DPS reports."""

import base64
from itertools import product

import pytest

from custom_components.heatmi_local.heatmi.decoders.basic import HeatPumpBasicDecoder
from custom_components.heatmi_local.heatmi.state import HeatmiState


SECTIONS = ((106, "zone1"), (108, "zone2"), (110, "dhw"))


def make_report(dps, enabled, heating, flag, size=244):
    """Construct an independent basic report using protocol byte offsets."""
    data = bytearray(size)
    data[0x05] = enabled
    data[0x51] = heating
    if size > 0x57:
        data[0x57] = flag
    return {"dps": {str(dps): base64.b64encode(data).decode("ascii")}}


@pytest.mark.parametrize("dps,section", SECTIONS)
@pytest.mark.parametrize("enabled,heating,flag", list(product((0, 1, 255), repeat=3)))
def test_defrost_attribution(dps, section, enabled, heating, flag):
    decoded = HeatPumpBasicDecoder.decode_dps(make_report(dps, enabled, heating, flag))
    data = getattr(decoded, section)
    assert data.defrost_flag is {0: False, 1: True}.get(flag)
    if flag == 255:
        expected = None
    elif flag == 0 or enabled == 0 or heating == 0:
        expected = False
    elif enabled == 1 and heating == 1:
        expected = True
    else:
        expected = None
    assert data.defrost_active is expected
    assert data.heating_active is {0: False, 1: True}.get(heating)
    assert data.enabled is {0: False, 1: True}.get(enabled)


@pytest.mark.parametrize("dps,section", SECTIONS)
@pytest.mark.parametrize("size", range(0x52, 0x58))
def test_optional_offset_does_not_break_short_reports(dps, section, size):
    decoded = HeatPumpBasicDecoder.decode_dps(make_report(dps, 1, 1, 1, size))
    data = getattr(decoded, section)
    assert data.heating_active is True
    assert data.defrost_flag is (True if size > 0x57 else None)
    assert data.defrost_active is (True if size > 0x57 else None)


@pytest.mark.parametrize("dps,section", SECTIONS)
@pytest.mark.parametrize("flag", [2, 128, 254, 255])
def test_unknown_flag_is_not_inactive(dps, section, flag):
    decoded = HeatPumpBasicDecoder.decode_dps(make_report(dps, 1, 1, flag))
    assert getattr(decoded, section).defrost_active is None


def test_independent_spontaneous_reports_and_session_invalidation():
    state = HeatmiState()
    session = state.start_session()

    def update(dps, enabled, heating, flag):
        report = make_report(dps, enabled, heating, flag)
        state.update_basic(HeatPumpBasicDecoder.decode_dps(report), session)

    update(106, 1, 1, 1)
    update(108, 0, 1, 1)
    update(110, 1, 0, 1)
    state.set_ready(session)
    assert state.zone1.data.defrost_active is True
    assert state.zone2.data.defrost_active is False
    assert state.dhw.data.defrost_active is False

    update(110, 1, 1, 1)
    assert state.zone1.data.defrost_active is True
    assert state.dhw.data.defrost_active is True

    update(106, 1, 1, 0)
    assert state.zone1.data.defrost_active is False
    assert state.dhw.data.defrost_active is True

    state.set_disconnected(session)
    assert not state.zone1.available
    assert not state.zone2.available
    assert not state.dhw.available
    next_session = state.start_session()
    assert next_session != session
    assert not state.update_basic(
        HeatPumpBasicDecoder.decode_dps(make_report(106, 1, 1, 1)), session
    )
    assert not state.zone1.available
