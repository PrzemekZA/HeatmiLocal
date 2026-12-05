"""Tests for Heatmi protocol request generation."""

import base64

from dataclasses import FrozenInstanceError

import pytest

from custom_components.heatmi_local.heatmi.requests import (
    HeatmiRequest,
    HeatmiRequestBuilder,
)


BUILDER = HeatmiRequestBuilder

CONFIG_TX = 0x01A1B2C3
STATUS_TX = 0x02A1B2C3


def assert_request_data(request, expected_prefix):

    expected = expected_prefix + bytes(244 - len(expected_prefix))

    assert len(request.data) == 244
    assert request.data == expected
    assert base64.b64decode(request.payload) == expected
    assert len(request.payload) == 328


def test_request_payload():

    request = HeatmiRequest(
        dps_id=140,
        data=bytes(244),
    )

    assert request.payload == base64.b64encode(bytes(244)).decode("ascii")
    assert request.transaction_id is None
    assert request.transaction_id_hex is None
    assert request.response_types == ()


def test_request_immutable():

    request = HeatmiRequest(140, bytes(244))

    with pytest.raises(FrozenInstanceError):
        request.dps_id = 111


@pytest.mark.parametrize("size", [0, 1, 243, 245, 1000])
def test_invalid_request_size(size):

    with pytest.raises(ValueError):
        HeatmiRequest(140, bytes(size))


def test_invalid_request_data_type():

    with pytest.raises(TypeError):
        HeatmiRequest(140, bytearray(244))


def test_request_transaction_mismatch():

    with pytest.raises(ValueError):
        HeatmiRequest(140, bytes(244), CONFIG_TX)


@pytest.mark.parametrize("transaction_type", [0x01, 0x02])
def test_create_transaction_id(transaction_type):

    transaction_id = BUILDER.create_transaction_id(transaction_type)

    assert transaction_id >> 24 == transaction_type
    assert 0 <= transaction_id <= 0xFFFFFFFF


@pytest.mark.parametrize("transaction_type", [0, 3, 255, 256, -1])
def test_invalid_transaction_type(transaction_type):

    with pytest.raises(ValueError):
        BUILDER.create_transaction_id(transaction_type)


def test_configuration_definitions():

    groups, enums = BUILDER.configuration_definitions(CONFIG_TX)

    assert groups.dps_id == 140
    assert enums.dps_id == 140

    assert groups.transaction_id == CONFIG_TX
    assert enums.transaction_id == CONFIG_TX

    assert groups.transaction_id_hex == "0x01A1B2C3"

    assert groups.response_types == (0x01, 0x02)
    assert enums.response_types == (0x03,)

    assert_request_data(
        groups,
        bytes.fromhex("01 A1 B2 C3 01"),
    )

    assert_request_data(
        enums,
        bytes.fromhex("01 A1 B2 C3 02"),
    )


def test_configuration_definitions_generated_transaction():

    groups, enums = BUILDER.configuration_definitions()

    assert groups.transaction_id == enums.transaction_id
    assert groups.transaction_id >> 24 == 0x01
    assert groups.data[:4] == enums.data[:4]


@pytest.mark.parametrize("group_index", [0, 1, 7, 14, 255])
def test_full_parameter_group(group_index):

    request = BUILDER.parameter_group(
        group_index,
        transaction_id=CONFIG_TX,
    )

    assert request.dps_id == 140
    assert request.transaction_id == CONFIG_TX
    assert request.response_types == (0x04, 0x05)

    expected = bytes.fromhex("01 A1 B2 C3 03 00 00") + bytes([group_index])

    assert_request_data(request, expected)


@pytest.mark.parametrize("group_index", [0, 1, 7, 14, 255])
def test_values_only_parameter_group(group_index):

    request = BUILDER.parameter_group(
        group_index,
        values_only=True,
        transaction_id=CONFIG_TX,
    )

    assert request.dps_id == 140
    assert request.transaction_id == CONFIG_TX
    assert request.response_types == (0x05,)

    expected = bytes.fromhex("01 A1 B2 C3 03 04 00") + bytes([group_index])

    assert_request_data(request, expected)


@pytest.mark.parametrize("group_index", [-1, 256, 1000])
def test_invalid_group_index(group_index):

    with pytest.raises(ValueError):
        BUILDER.parameter_group(group_index)


@pytest.mark.parametrize("group_index", [True, False, 1.5, "1", None])
def test_invalid_group_index_type(group_index):

    with pytest.raises(TypeError):
        BUILDER.parameter_group(group_index)


@pytest.mark.parametrize("values_only", [0, 1, "true", None])
def test_invalid_values_only_type(values_only):

    with pytest.raises(TypeError):
        BUILDER.parameter_group(0, values_only=values_only)


def test_parameter_group_generated_transaction():

    request = BUILDER.parameter_group(0)

    assert request.transaction_id >> 24 == 0x01
    assert request.transaction_id == int.from_bytes(request.data[:4], "big")


def test_system_status():

    request = BUILDER.system_status(STATUS_TX)

    assert request.dps_id == 137
    assert request.transaction_id == STATUS_TX
    assert request.response_types == (0x0B, 0x0C, 0x0D)

    assert_request_data(
        request,
        bytes.fromhex("02 A1 B2 C3 08"),
    )


def test_system_status_generated_transaction():

    request = BUILDER.system_status()

    assert request.transaction_id >> 24 == 0x02
    assert request.transaction_id == int.from_bytes(request.data[:4], "big")


def test_module_status():

    request = BUILDER.module_status(STATUS_TX)

    assert request.dps_id == 117
    assert request.transaction_id == STATUS_TX
    assert request.response_types == (0x06, 0x07)

    assert_request_data(
        request,
        bytes.fromhex("02 A1 B2 C3 05"),
    )


def test_module_status_generated_transaction():

    request = BUILDER.module_status()

    assert request.transaction_id >> 24 == 0x02
    assert request.transaction_id == int.from_bytes(request.data[:4], "big")


def test_module_status_optional_response_not_required():

    request = BUILDER.module_status(STATUS_TX)

    assert 0x0E not in request.response_types


@pytest.mark.parametrize(
    "factory",
    [
        lambda tx: BUILDER.configuration_definitions(tx),
        lambda tx: BUILDER.parameter_group(0, transaction_id=tx),
        lambda tx: BUILDER.set_parameter(0, 0, 0, transaction_id=tx),
    ],
)
def test_configuration_transaction_prefix(factory):

    with pytest.raises(ValueError):
        factory(STATUS_TX)


@pytest.mark.parametrize(
    "factory",
    [
        BUILDER.system_status,
        BUILDER.module_status,
    ],
)
def test_status_transaction_prefix(factory):

    with pytest.raises(ValueError):
        factory(CONFIG_TX)


@pytest.mark.parametrize("transaction_id", [-1, 0x100000000])
def test_transaction_id_out_of_range(transaction_id):

    with pytest.raises(ValueError):
        BUILDER.system_status(transaction_id)


@pytest.mark.parametrize("transaction_id", [True, 1.5, "02000000"])
def test_invalid_transaction_id_type(transaction_id):

    with pytest.raises(TypeError):
        BUILDER.system_status(transaction_id)


@pytest.mark.parametrize(
    ("enabled", "temperature", "expected"),
    [
        (True, 50, "00 01 00 32"),
        (True, 51, "00 01 00 33"),
        (True, 54, "00 01 00 36"),
        (False, 50, "00 00 00 32"),
        (False, 54, "00 00 00 36"),
        (True, 20, "00 01 00 14"),
        (True, 60, "00 01 00 3C"),
    ],
)
def test_set_dhw(enabled, temperature, expected):

    request = BUILDER.set_dhw(enabled, temperature)

    assert request.dps_id == 111
    assert request.transaction_id is None
    assert request.response_types == ()

    assert_request_data(request, bytes.fromhex(expected))


@pytest.mark.parametrize("temperature", [0, 255, 256, 65535])
def test_dhw_unsigned_encoding(temperature):

    request = BUILDER.set_dhw(True, temperature)

    assert int.from_bytes(request.data[2:4], "big") == temperature


@pytest.mark.parametrize("temperature", [-1, 65536, 100000])
def test_dhw_temperature_out_of_range(temperature):

    with pytest.raises(ValueError):
        BUILDER.set_dhw(True, temperature)


@pytest.mark.parametrize("temperature", [True, False, 50.5, "50", None])
def test_invalid_dhw_temperature_type(temperature):

    with pytest.raises(TypeError):
        BUILDER.set_dhw(True, temperature)


@pytest.mark.parametrize("enabled", [0, 1, "true", None])
def test_invalid_dhw_enabled_type(enabled):

    with pytest.raises(TypeError):
        BUILDER.set_dhw(enabled, 50)


@pytest.mark.parametrize(
    ("transaction_id", "curve", "expected"),
    [
        (0x01024AC7, 5, "01 02 4A C7 04 00 00 00 1A 00 05"),
        (0x01AF6B77, 6, "01 AF 6B 77 04 00 00 00 1A 00 06"),
        (0x019E3004, 4, "01 9E 30 04 04 00 00 00 1A 00 04"),
    ],
)
def test_set_heating_curve_captured_commands(
    transaction_id,
    curve,
    expected,
):

    request = BUILDER.set_parameter(
        group_index=0,
        parameter_index=26,
        raw_value=curve,
        transaction_id=transaction_id,
    )

    assert request.dps_id == 140
    assert request.transaction_id == transaction_id
    assert request.response_types == ()

    assert_request_data(request, bytes.fromhex(expected))


@pytest.mark.parametrize(
    ("group_index", "parameter_index", "raw_value"),
    [
        (0, 0, 0),
        (0, 26, 17),
        (1, 10, 100),
        (13, 18, 2),
        (14, 47, 65535),
        (255, 255, 65535),
    ],
)
def test_set_parameter(group_index, parameter_index, raw_value):

    request = BUILDER.set_parameter(
        group_index,
        parameter_index,
        raw_value,
        transaction_id=CONFIG_TX,
    )

    expected = (
        bytes.fromhex("01 A1 B2 C3 04 00 00")
        + bytes([group_index, parameter_index])
        + raw_value.to_bytes(2, "big")
    )

    assert_request_data(request, expected)


@pytest.mark.parametrize(
    ("group_index", "parameter_index", "raw_value"),
    [
        (-1, 0, 0),
        (256, 0, 0),
        (0, -1, 0),
        (0, 256, 0),
        (0, 0, -1),
        (0, 0, 65536),
    ],
)
def test_set_parameter_invalid_range(
    group_index,
    parameter_index,
    raw_value,
):

    with pytest.raises(ValueError):
        BUILDER.set_parameter(
            group_index, parameter_index, raw_value
        )


@pytest.mark.parametrize(
    ("group_index", "parameter_index", "raw_value"),
    [
        (True, 0, 0),
        (0, True, 0),
        (0, 0, True),
        ("0", 0, 0),
        (0, "0", 0),
        (0, 0, "0"),
        (0, 0, 1.5),
    ],
)
def test_set_parameter_invalid_type(
    group_index,
    parameter_index,
    raw_value,
):

    with pytest.raises(TypeError):
        BUILDER.set_parameter(
            group_index, parameter_index, raw_value
        )


def test_set_parameter_generated_transaction():

    request = BUILDER.set_parameter(0, 26, 5)

    assert request.transaction_id >> 24 == 0x01
    assert request.transaction_id == int.from_bytes(request.data[:4], "big")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (-32768, 0x8000),
        (-100, 0xFF9C),
        (-5, 0xFFFB),
        (-1, 0xFFFF),
        (0, 0x0000),
        (1, 0x0001),
        (100, 0x0064),
        (32767, 0x7FFF),
    ],
)
def test_encode_signed_value(value, expected):

    assert BUILDER.encode_signed_value(value) == expected


@pytest.mark.parametrize("value", [-32769, 32768, 65535])
def test_signed_value_out_of_range(value):

    with pytest.raises(ValueError):
        BUILDER.encode_signed_value(value)


@pytest.mark.parametrize("value", [True, False, 1.5, "-5", None])
def test_invalid_signed_value_type(value):

    with pytest.raises(TypeError):
        BUILDER.encode_signed_value(value)


def test_set_parameter_signed_value():

    raw_value = BUILDER.encode_signed_value(-5)

    request = BUILDER.set_parameter(
        group_index=0,
        parameter_index=34,
        raw_value=raw_value,
        transaction_id=CONFIG_TX,
    )

    assert_request_data(
        request,
        bytes.fromhex("01 A1 B2 C3 04 00 00 00 22 FF FB"),
    )


def test_requests_are_independent():

    first = BUILDER.parameter_group(0, transaction_id=CONFIG_TX)
    second = BUILDER.parameter_group(1, transaction_id=CONFIG_TX)

    assert first.data[7] == 0
    assert second.data[7] == 1
    assert first.data != second.data