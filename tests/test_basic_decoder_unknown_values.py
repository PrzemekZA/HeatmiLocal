
"""Tests for unknown values in Heatmi basic DPS responses."""

import pytest

from custom_components.heatmi_local.heatmi.decoders.basic import (
    HeatingEmitterType,
    HeatPumpBasicDecoder as Decoder,
    get_allowed_heating_curves,
)

from tests.test_basic import (
    create_payload,
    encode_payload,
)


EXPECTED_BOOLEAN_VALUES = {
    0: False,
    1: True,
}

EXPECTED_EMITTER_TYPES = {
    0: HeatingEmitterType.RADIATOR,
    1: HeatingEmitterType.CONVECTOR,
    2: HeatingEmitterType.FLOOR_HEATING,
}

EXPECTED_HEATING_CURVES = {
    0: (0, 9, 10, 11, 12, 13, 14, 15, 16, 17),
    1: (),
    2: (0, 1, 2, 3, 4, 5, 6, 7, 8, 17),
}


def decode_payload(dps_id, payload):
    if dps_id == 110:
        return Decoder.decode_dhw(payload)

    return Decoder.decode_zone(dps_id, payload)


def assert_temperature_fields(result, dps_id):
    assert result.target_temperature == 35
    assert result.min_temperature == 20
    assert result.max_temperature == 60

    if dps_id == 110:
        assert result.current_temperature == pytest.approx(32.7)
    else:
        assert result.measured_temperature == pytest.approx(32.7)


@pytest.mark.parametrize("dps_id", [106, 108, 110])
@pytest.mark.parametrize("heating", [0, 1, 255])
def test_all_enabled_values(dps_id, heating):
    for raw in range(256):
        payload = create_payload(
            enabled=raw,
            heating=heating,
            target=35,
            current=327,
            emitter_type=2,
        )

        result = decode_payload(dps_id, payload)

        assert result.enabled is EXPECTED_BOOLEAN_VALUES.get(raw), (
            f"Unexpected enabled state for DPS {dps_id}, RAW {raw}"
        )

        assert result.heating_active is EXPECTED_BOOLEAN_VALUES.get(
            heating
        )

        assert result.raw_data == payload
        assert result.raw_data[0x05] == raw

        assert_temperature_fields(result, dps_id)

        if dps_id != 110:
            assert result.heating_emitter_type is (
                HeatingEmitterType.FLOOR_HEATING
            )


@pytest.mark.parametrize("dps_id", [106, 108, 110])
@pytest.mark.parametrize("enabled", [0, 1, 255])
def test_all_heating_active_values(dps_id, enabled):
    for raw in range(256):
        payload = create_payload(
            enabled=enabled,
            heating=raw,
            target=35,
            current=327,
            emitter_type=2,
        )

        result = decode_payload(dps_id, payload)

        assert result.heating_active is (
            EXPECTED_BOOLEAN_VALUES.get(raw)
        ), (
            f"Unexpected heating state for DPS {dps_id}, RAW {raw}"
        )

        assert result.enabled is EXPECTED_BOOLEAN_VALUES.get(
            enabled
        )

        assert result.raw_data == payload
        assert result.raw_data[0x51] == raw

        assert_temperature_fields(result, dps_id)

        if dps_id != 110:
            assert result.heating_emitter_type is (
                HeatingEmitterType.FLOOR_HEATING
            )


@pytest.mark.parametrize("dps_id", [106, 108])
@pytest.mark.parametrize("enabled", [0, 1, 255])
@pytest.mark.parametrize("heating", [0, 1, 255])
def test_all_heating_emitter_values(dps_id, enabled, heating):
    for raw in range(256):
        payload = create_payload(
            enabled=enabled,
            heating=heating,
            emitter_type=raw,
            target=35,
            current=327,
        )

        result = Decoder.decode_zone(dps_id, payload)

        assert result.heating_emitter_type is (
            EXPECTED_EMITTER_TYPES.get(raw)
        ), (
            f"Unexpected emitter type for DPS {dps_id}, RAW {raw}"
        )

        assert result.enabled is EXPECTED_BOOLEAN_VALUES.get(
            enabled
        )

        assert result.heating_active is (
            EXPECTED_BOOLEAN_VALUES.get(heating)
        )

        assert result.raw_data == payload
        assert result.raw_data[0x45] == raw

        assert_temperature_fields(result, dps_id)


def test_all_raw_emitter_values_and_allowed_heating_curves():
    for raw in range(256):
        emitter_type = Decoder.decode_heating_emitter_type(raw)

        assert emitter_type is EXPECTED_EMITTER_TYPES.get(raw)

        curves = get_allowed_heating_curves(emitter_type)

        assert curves == EXPECTED_HEATING_CURVES.get(raw, ()), (
            f"Unexpected heating curves for emitter RAW {raw}"
        )


@pytest.mark.parametrize("dps_id", [106, 108])
def test_unknown_emitter_never_allows_heating_curve(dps_id):
    for raw in range(3, 256):
        payload = create_payload(emitter_type=raw)

        result = Decoder.decode_zone(dps_id, payload)

        assert result.heating_emitter_type is None

        assert get_allowed_heating_curves(
            result.heating_emitter_type
        ) == ()


@pytest.mark.parametrize("unknown_dps", [106, 108, 110])
def test_unknown_values_do_not_affect_other_dps(unknown_dps):
    for raw in range(3, 256):
        payloads = {
            106: create_payload(
                enabled=1,
                heating=1,
                emitter_type=2,
                target=35,
            ),
            108: create_payload(
                enabled=0,
                heating=0,
                emitter_type=0,
                target=30,
            ),
            110: create_payload(
                enabled=1,
                heating=0,
                target=50,
            ),
        }

        original_payload = payloads[unknown_dps]

        modified_payload = bytearray(original_payload)

        modified_payload[0x05] = raw
        modified_payload[0x51] = raw
        modified_payload[0x45] = raw

        payloads[unknown_dps] = bytes(modified_payload)

        response = {
            "dps": {
                str(dps_id): encode_payload(payload)
                for dps_id, payload in payloads.items()
            }
        }

        result = Decoder.decode_dps(response)

        sections = {
            106: result.zone1,
            108: result.zone2,
            110: result.dhw,
        }

        for dps_id, section in sections.items():
            assert section is not None

            assert section.raw_data == payloads[dps_id]

            if dps_id == unknown_dps:
                assert section.enabled is None
                assert section.heating_active is None

                if dps_id != 110:
                    assert section.heating_emitter_type is None

            else:
                expected = decode_payload(
                    dps_id,
                    payloads[dps_id],
                )

                assert section == expected

        assert result.zone1.target_temperature == 35
        assert result.zone2.target_temperature == 30
        assert result.dhw.target_temperature == 50


@pytest.mark.parametrize("dps_id", [106, 108, 110])
def test_unknown_values_do_not_persist_between_reports(dps_id):
    known_payload = create_payload(
        enabled=1,
        heating=0,
        emitter_type=2,
        target=35,
        current=327,
    )

    expected = decode_payload(dps_id, known_payload)

    for raw in range(3, 256):
        unknown_payload = create_payload(
            enabled=raw,
            heating=raw,
            emitter_type=raw,
            target=35,
            current=327,
        )

        unknown = decode_payload(
            dps_id,
            unknown_payload,
        )

        assert unknown.enabled is None
        assert unknown.heating_active is None

        if dps_id != 110:
            assert unknown.heating_emitter_type is None

        recovered = decode_payload(
            dps_id,
            known_payload,
        )

        assert recovered == expected
        assert recovered.enabled is True
        assert recovered.heating_active is False

        assert_temperature_fields(recovered, dps_id)

        if dps_id != 110:
            assert recovered.heating_emitter_type is (
                HeatingEmitterType.FLOOR_HEATING
            )


@pytest.mark.parametrize("dps_id", [106, 108, 110])
def test_all_boolean_field_combinations(dps_id):
    for enabled in range(256):
        for heating in range(256):
            payload = create_payload(
                enabled=enabled,
                heating=heating,
                target=35,
                current=327,
                emitter_type=2,
            )

            result = decode_payload(dps_id, payload)

            assert result.enabled is (
                EXPECTED_BOOLEAN_VALUES.get(enabled)
            ), (
                f"DPS {dps_id}: enabled={enabled}, heating={heating}"
            )

            assert result.heating_active is (
                EXPECTED_BOOLEAN_VALUES.get(heating)
            ), (
                f"DPS {dps_id}: enabled={enabled}, heating={heating}"
            )

            assert result.target_temperature == 35

            if dps_id != 110:
                assert result.heating_emitter_type is (
                    HeatingEmitterType.FLOOR_HEATING
                )
