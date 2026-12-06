"""Tests for heating zone command encoding."""

import base64

import pytest

from custom_components.heatmi_local.heatmi.requests import HeatmiRequestBuilder


@pytest.mark.parametrize("zone_number,dps_id", [(1, 107), (2, 109)])
@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("temperature,encoded", [(30, b"\x00\x1e"), (0, b"\x00\x00"), (-5, b"\xff\xfb"), (-32768, b"\x80\x00"), (32767, b"\x7f\xff")])
def test_zone_command(zone_number, dps_id, enabled, temperature, encoded):
    request = HeatmiRequestBuilder.set_zone(zone_number, enabled, temperature)
    expected = bytes([0, int(enabled)]) + encoded + bytes(240)
    assert request.dps_id == dps_id
    assert request.data == expected
    assert base64.b64decode(request.payload) == expected
    assert request.transaction_id is None
    assert request.response_types == ()


@pytest.mark.parametrize("zone_number", [0, 3, -1])
def test_invalid_zone_number(zone_number):
    with pytest.raises(ValueError):
        HeatmiRequestBuilder.set_zone(zone_number, True, 30)


@pytest.mark.parametrize("zone_number", [True, False, 1.0, "1", None])
def test_invalid_zone_type(zone_number):
    with pytest.raises(TypeError):
        HeatmiRequestBuilder.set_zone(zone_number, True, 30)


@pytest.mark.parametrize("enabled", [0, 1, "true", None])
def test_invalid_enabled_type(enabled):
    with pytest.raises(TypeError):
        HeatmiRequestBuilder.set_zone(1, enabled, 30)


@pytest.mark.parametrize("temperature", [-32769, 32768])
def test_invalid_temperature_range(temperature):
    with pytest.raises(ValueError):
        HeatmiRequestBuilder.set_zone(1, True, temperature)


@pytest.mark.parametrize("temperature", [True, False, 30.0, "30", None])
def test_invalid_temperature_type(temperature):
    with pytest.raises(TypeError):
        HeatmiRequestBuilder.set_zone(1, True, temperature)


def test_dhw_command_unchanged():
    request = HeatmiRequestBuilder.set_dhw(True, 45)
    assert request.dps_id == 111
    assert request.data == bytes([0, 1, 0, 45]) + bytes(240)
