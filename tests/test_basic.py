
"""Tests for the Heatmi basic DPS decoder."""

import base64
import struct

import pytest

from custom_components.heatmi_local.heatmi.decoders.basic import (
    HeatPumpBasicDecoder,
    HeatPumpBasicState,
    HeatPumpDhwState,
    HeatPumpZoneState,
)


def create_payload(
    enabled: int = 1,
    target: int = 50,
    additional1: int = 60,
    additional2: int = 20,
    current: int = 458,
    heating: int = 0,
    size: int = 244,
) -> bytes:

    data = bytearray(size)

    data[0x05] = enabled

    struct.pack_into(">h", data, 0x0E, target)
    struct.pack_into(">h", data, 0x10, additional1)
    struct.pack_into(">h", data, 0x12, additional2)
    struct.pack_into(">h", data, 0x1C, current)

    data[0x51] = heating

    return bytes(data)


def encode_payload(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def test_decode_dhw():
    data = create_payload()

    result = HeatPumpBasicDecoder.decode_dhw(data)

    assert isinstance(result, HeatPumpDhwState)
    assert result.dps_id == 110
    assert result.enabled is True
    assert result.target_temperature == 50
    assert result.max_temperature == 60
    assert result.min_temperature == 20
    assert result.current_temperature == pytest.approx(45.8)
    assert result.heating_active is False
    assert result.raw_data == data


def test_decode_dhw_disabled():
    data = create_payload(enabled=0)

    result = HeatPumpBasicDecoder.decode_dhw(data)

    assert result.enabled is False


def test_decode_dhw_heating():
    data = create_payload(heating=1)

    result = HeatPumpBasicDecoder.decode_dhw(data)

    assert result.heating_active is True


def test_decode_dhw_negative_temperature():
    data = create_payload(current=-55)

    result = HeatPumpBasicDecoder.decode_dhw(data)

    assert result.current_temperature == pytest.approx(-5.5)


def test_decode_dhw_unsigned_target():
    data = bytearray(create_payload())

    struct.pack_into(">H", data, 0x0E, 0xFFFF)

    result = HeatPumpBasicDecoder.decode_dhw(data)

    assert result.target_temperature == 65535


def test_decode_zone1():
    data = create_payload(
        target=35,
        additional1=45,
        additional2=25,
        current=327,
        heating=1,
    )

    result = HeatPumpBasicDecoder.decode_zone(106, data)

    assert isinstance(result, HeatPumpZoneState)
    assert result.dps_id == 106
    assert result.zone_number == 1
    assert result.enabled is True
    assert result.target_temperature == 35
    assert result.additional_temperature_1 == 45
    assert result.additional_temperature_2 == 25
    assert result.measured_temperature == pytest.approx(32.7)
    assert result.heating_active is True
    assert result.raw_data == data


def test_decode_zone2():
    data = create_payload(
        enabled=0,
        target=30,
        current=215,
    )

    result = HeatPumpBasicDecoder.decode_zone(108, data)

    assert result.dps_id == 108
    assert result.zone_number == 2
    assert result.enabled is False
    assert result.target_temperature == 30
    assert result.measured_temperature == pytest.approx(21.5)


def test_decode_zone_negative_temperature():
    data = create_payload(current=-73)

    result = HeatPumpBasicDecoder.decode_zone(106, data)

    assert result.measured_temperature == pytest.approx(-7.3)


def test_decode_zone_signed_additional_temperature():
    data = create_payload(additional1=-10)

    result = HeatPumpBasicDecoder.decode_zone(106, data)

    assert result.additional_temperature_1 == -10


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (0, False),
        (1, True),
        (2, None),
        (127, None),
        (255, None),
    ],
)
def test_boolean_values(raw, expected):
    data = create_payload(enabled=raw, heating=raw)

    result = HeatPumpBasicDecoder.decode_dhw(data)

    assert result.enabled is expected
    assert result.heating_active is expected


def test_invalid_zone_dps():
    data = create_payload()

    with pytest.raises(ValueError):
        HeatPumpBasicDecoder.decode_zone(110, data)


@pytest.mark.parametrize("size", [0, 5, 29, 81])
def test_dhw_payload_too_short(size):
    with pytest.raises(ValueError):
        HeatPumpBasicDecoder.decode_dhw(bytes(size))


@pytest.mark.parametrize("size", [0, 5, 29, 81])
def test_zone_payload_too_short(size):
    with pytest.raises(ValueError):
        HeatPumpBasicDecoder.decode_zone(106, bytes(size))


def test_minimum_payload_size():
    data = create_payload(size=82)

    result = HeatPumpBasicDecoder.decode_dhw(data)

    assert result.target_temperature == 50
    assert result.current_temperature == pytest.approx(45.8)


def test_extended_payload_size():
    data = create_payload(size=300)

    result = HeatPumpBasicDecoder.decode_dhw(data)

    assert len(result.raw_data) == 300
    assert result.target_temperature == 50


def test_decode_all_basic_dps():
    response = {
        "dps": {
            "106": encode_payload(create_payload(target=35)),
            "108": encode_payload(create_payload(target=30)),
            "110": encode_payload(create_payload(target=50)),
        }
    }

    result = HeatPumpBasicDecoder.decode_dps(response)

    assert result.zone1 is not None
    assert result.zone2 is not None
    assert result.dhw is not None

    assert result.zone1.target_temperature == 35
    assert result.zone2.target_temperature == 30
    assert result.dhw.target_temperature == 50


@pytest.mark.parametrize(
    ("dps_id", "field"),
    [
        (106, "zone1"),
        (108, "zone2"),
        (110, "dhw"),
    ],
)
def test_decode_single_dps(dps_id, field):
    response = {
        "dps": {
            str(dps_id): encode_payload(create_payload()),
        }
    }

    result = HeatPumpBasicDecoder.decode_dps(response)

    assert getattr(result, field) is not None

    for other_field in ("zone1", "zone2", "dhw"):
        if other_field != field:
            assert getattr(result, other_field) is None


@pytest.mark.parametrize(
    "response",
    [
        {},
        {"dps": None},
        {"dps": []},
        {"dps": "invalid"},
        {"dps": {}},
    ],
)
def test_missing_or_invalid_dps(response):
    result = HeatPumpBasicDecoder.decode_dps(response)

    assert result == HeatPumpBasicState()


@pytest.mark.parametrize(
    "value",
    [
        None,
        True,
        123,
        [],
        {},
        "",
        "invalid base64!",
        "====",
        encode_payload(bytes(81)),
    ],
)
def test_invalid_dps_value(value):
    response = {
        "dps": {
            "110": value,
        }
    }

    result = HeatPumpBasicDecoder.decode_dps(response)

    assert result.dhw is None


def test_unsupported_dps():
    response = {
        "dps": {
            "1": True,
            "102": encode_payload(create_payload()),
            "118": encode_payload(create_payload()),
        }
    }

    result = HeatPumpBasicDecoder.decode_dps(response)

    assert result == HeatPumpBasicState()


def test_invalid_dps_identifier():
    response = {
        "dps": {
            "invalid": encode_payload(create_payload()),
        }
    }

    result = HeatPumpBasicDecoder.decode_dps(response)

    assert result == HeatPumpBasicState()


def test_invalid_dps_does_not_prevent_other_decoding():
    response = {
        "dps": {
            "106": "invalid base64!",
            "108": encode_payload(create_payload(target=30)),
            "110": encode_payload(create_payload(target=50)),
        }
    }

    result = HeatPumpBasicDecoder.decode_dps(response)

    assert result.zone1 is None
    assert result.zone2 is not None
    assert result.dhw is not None

    assert result.zone2.target_temperature == 30
    assert result.dhw.target_temperature == 50


def test_raw_data_is_immutable():
    data = bytearray(create_payload())

    result = HeatPumpBasicDecoder.decode_dhw(data)

    data[0x05] = 0

    assert result.raw_data[0x05] == 1
    assert result.enabled is True
