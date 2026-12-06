
"""Robustness tests for basic Heatmi DPS decoding."""

import base64
import struct

import pytest

from custom_components.heatmi_local.heatmi.decoders.basic import (
    HeatPumpBasicDecoder as Decoder,
    HeatingEmitterType,
)


def create_payload(
    size=244,
    enabled=1,
    target=35,
    minimum=20,
    maximum=55,
    temperature=225,
    emitter=2,
    heating_active=1,
):
    data = bytearray(size)

    data[Decoder.OFFSET_ENABLED] = enabled

    struct.pack_into(">H", data, Decoder.OFFSET_TARGET_TEMPERATURE, target)
    struct.pack_into(">H", data, Decoder.OFFSET_MIN_TEMPERATURE, minimum)
    struct.pack_into(">H", data, Decoder.OFFSET_MAX_TEMPERATURE, maximum)
    struct.pack_into(">h", data, Decoder.OFFSET_CURRENT_TEMPERATURE, temperature)

    data[Decoder.OFFSET_HEATING_EMITTER_TYPE] = emitter
    data[Decoder.OFFSET_HEATING_ACTIVE] = heating_active

    return bytes(data)


def encode_payload(data):
    return base64.b64encode(data).decode("ascii")


def create_report(**kwargs):
    return {"dps": kwargs}


@pytest.mark.parametrize("invalid_dps", [106, 108, 110])
@pytest.mark.parametrize(
    "invalid_value",
    [
        "%%%invalid%%%",
        "",
        None,
        12345,
        {"value": "invalid"},
        encode_payload(bytes(81)),
    ],
)
def test_invalid_dps_isolated_from_other_valid_reports(
    invalid_dps,
    invalid_value,
):
    dps = {
        "106": encode_payload(create_payload(target=31)),
        "108": encode_payload(create_payload(target=42)),
        "110": encode_payload(create_payload(target=50)),
    }

    dps[str(invalid_dps)] = invalid_value

    result = Decoder.decode_dps({"dps": dps})

    states = {
        106: result.zone1,
        108: result.zone2,
        110: result.dhw,
    }

    expected_targets = {
        106: 31,
        108: 42,
        110: 50,
    }

    for dps_id, state in states.items():
        if dps_id == invalid_dps:
            assert state is None
        else:
            assert state is not None
            assert state.target_temperature == expected_targets[dps_id]


@pytest.mark.parametrize(
    "order",
    [
        (106, 108, 110),
        (106, 110, 108),
        (108, 106, 110),
        (108, 110, 106),
        (110, 106, 108),
        (110, 108, 106),
    ],
)
def test_report_order_does_not_change_decoded_state(order):
    payloads = {
        106: create_payload(target=30, temperature=215),
        108: create_payload(target=40, temperature=235),
        110: create_payload(target=50, temperature=475),
    }

    dps = {
        str(dps_id): encode_payload(payloads[dps_id])
        for dps_id in order
    }

    result = Decoder.decode_dps({"dps": dps})

    assert result.zone1.target_temperature == 30
    assert result.zone1.measured_temperature == 21.5

    assert result.zone2.target_temperature == 40
    assert result.zone2.measured_temperature == 23.5

    assert result.dhw.target_temperature == 50
    assert result.dhw.current_temperature == 47.5


def test_mixed_basic_and_transaction_dps():
    payload = encode_payload(create_payload())

    result = Decoder.decode_dps(
        {
            "dps": {
                "106": payload,
                "108": payload,
                "110": payload,
                "118": payload,
                "119": "invalid",
                "120": None,
                "121": 123,
                "122": {},
                "123": "",
                "140": payload,
                "unknown": payload,
            }
        }
    )

    assert result.zone1 is not None
    assert result.zone2 is not None
    assert result.dhw is not None

    assert result.zone1.target_temperature == 35
    assert result.zone2.target_temperature == 35
    assert result.dhw.target_temperature == 35


def test_integer_and_string_dps_identifiers():
    result = Decoder.decode_dps(
        {
            "dps": {
                106: encode_payload(create_payload(target=30)),
                "108": encode_payload(create_payload(target=40)),
                110: encode_payload(create_payload(target=50)),
            }
        }
    )

    assert result.zone1.target_temperature == 30
    assert result.zone2.target_temperature == 40
    assert result.dhw.target_temperature == 50


def test_unknown_fields_do_not_prevent_other_field_decoding():
    data = create_payload(
        enabled=255,
        target=35,
        minimum=25,
        maximum=45,
        temperature=215,
        emitter=255,
        heating_active=254,
    )

    result = Decoder.decode_zone(106, data)

    assert result.enabled is None
    assert result.heating_emitter_type is None
    assert result.heating_active is None

    assert result.target_temperature == 35
    assert result.min_temperature == 25
    assert result.max_temperature == 45
    assert result.measured_temperature == 21.5


def test_unknown_zone_fields_do_not_affect_other_dps():
    result = Decoder.decode_dps(
        create_report(
            **{
                "106": encode_payload(
                    create_payload(
                        enabled=255,
                        emitter=255,
                        heating_active=255,
                    )
                ),
                "108": encode_payload(
                    create_payload(
                        enabled=1,
                        emitter=2,
                        heating_active=1,
                    )
                ),
                "110": encode_payload(
                    create_payload(
                        enabled=0,
                        heating_active=0,
                    )
                ),
            }
        )
    )

    assert result.zone1.enabled is None
    assert result.zone1.heating_emitter_type is None
    assert result.zone1.heating_active is None

    assert result.zone2.enabled is True
    assert result.zone2.heating_emitter_type == HeatingEmitterType.FLOOR_HEATING
    assert result.zone2.heating_active is True

    assert result.dhw.enabled is False
    assert result.dhw.heating_active is False


@pytest.mark.parametrize("raw", [0x0000, 0x7FFF, 0x8000, 0xFFFF])
def test_zone_signed_temperature_boundaries(raw):
    data = create_payload(
        target=raw,
        minimum=raw,
        maximum=raw,
    )

    expected = raw - 0x10000 if raw >= 0x8000 else raw

    result = Decoder.decode_zone(106, data)

    assert result.target_temperature == expected
    assert result.min_temperature == expected
    assert result.max_temperature == expected


@pytest.mark.parametrize("raw", [0x0000, 0x7FFF, 0x8000, 0xFFFF])
def test_dhw_unsigned_temperature_boundaries(raw):
    data = create_payload(
        target=raw,
        minimum=raw,
        maximum=raw,
    )

    result = Decoder.decode_dhw(data)

    assert result.target_temperature == raw
    assert result.min_temperature == raw
    assert result.max_temperature == raw


@pytest.mark.parametrize("raw", [-32768, -1, 0, 1, 32767])
def test_measured_temperature_boundaries(raw):
    data = create_payload(temperature=raw)

    zone = Decoder.decode_zone(106, data)
    dhw = Decoder.decode_dhw(data)

    assert zone.measured_temperature == raw / 10.0
    assert dhw.current_temperature == raw / 10.0


def test_equal_temperature_limits_are_preserved():
    data = create_payload(
        target=32,
        minimum=32,
        maximum=32,
    )

    result = Decoder.decode_zone(106, data)

    assert result.target_temperature == 32
    assert result.min_temperature == 32
    assert result.max_temperature == 32


def test_inverted_temperature_limits_are_not_silently_modified():
    data = create_payload(
        target=35,
        minimum=50,
        maximum=20,
    )

    result = Decoder.decode_zone(106, data)

    assert result.target_temperature == 35
    assert result.min_temperature == 50
    assert result.max_temperature == 20


def test_target_outside_limits_is_not_silently_modified():
    data = create_payload(
        target=60,
        minimum=20,
        maximum=45,
    )

    result = Decoder.decode_zone(106, data)

    assert result.target_temperature == 60
    assert result.min_temperature == 20
    assert result.max_temperature == 45


def test_payload_extension_does_not_change_known_fields():
    original = create_payload()

    extended = original + bytes(range(256))

    original_zone = Decoder.decode_zone(106, original)
    extended_zone = Decoder.decode_zone(106, extended)

    assert extended_zone.enabled == original_zone.enabled
    assert extended_zone.target_temperature == original_zone.target_temperature
    assert extended_zone.min_temperature == original_zone.min_temperature
    assert extended_zone.max_temperature == original_zone.max_temperature
    assert extended_zone.measured_temperature == original_zone.measured_temperature
    assert extended_zone.heating_emitter_type == original_zone.heating_emitter_type
    assert extended_zone.heating_active == original_zone.heating_active

    assert extended_zone.raw_data == extended


def test_minimum_and_standard_payloads_in_same_report():
    result = Decoder.decode_dps(
        {
            "dps": {
                "106": encode_payload(
                    create_payload(size=Decoder.MIN_PAYLOAD_SIZE, target=30)
                ),
                "108": encode_payload(
                    create_payload(size=244, target=40)
                ),
                "110": encode_payload(
                    create_payload(size=300, target=50)
                ),
            }
        }
    )

    assert len(result.zone1.raw_data) == Decoder.MIN_PAYLOAD_SIZE
    assert len(result.zone2.raw_data) == 244
    assert len(result.dhw.raw_data) == 300

    assert result.zone1.target_temperature == 30
    assert result.zone2.target_temperature == 40
    assert result.dhw.target_temperature == 50


def test_repeated_decoding_does_not_retain_previous_dps():
    first = Decoder.decode_dps(
        {
            "dps": {
                "106": encode_payload(create_payload()),
                "108": encode_payload(create_payload()),
                "110": encode_payload(create_payload()),
            }
        }
    )

    second = Decoder.decode_dps(
        {
            "dps": {
                "106": encode_payload(create_payload(target=40)),
            }
        }
    )

    third = Decoder.decode_dps({"dps": {}})

    assert first.zone1 is not None
    assert first.zone2 is not None
    assert first.dhw is not None

    assert second.zone1.target_temperature == 40
    assert second.zone2 is None
    assert second.dhw is None

    assert third.zone1 is None
    assert third.zone2 is None
    assert third.dhw is None


def test_repeated_invalid_reports_do_not_affect_valid_decoding():
    invalid_report = {
        "dps": {
            "106": "invalid",
            "108": encode_payload(bytes(81)),
            "110": None,
        }
    }

    for _ in range(1000):
        result = Decoder.decode_dps(invalid_report)

        assert result.zone1 is None
        assert result.zone2 is None
        assert result.dhw is None

    result = Decoder.decode_dps(
        {
            "dps": {
                "106": encode_payload(create_payload(target=32)),
                "108": encode_payload(create_payload(target=42)),
                "110": encode_payload(create_payload(target=52)),
            }
        }
    )

    assert result.zone1.target_temperature == 32
    assert result.zone2.target_temperature == 42
    assert result.dhw.target_temperature == 52
