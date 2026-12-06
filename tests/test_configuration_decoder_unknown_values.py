
"""Tests for unknown Heatmi configuration formats and values."""

import pytest

from custom_components.heatmi_local.heatmi.collector import (
    HeatPumpResponseCollector,
)
from custom_components.heatmi_local.heatmi.decoders.configuration import (
    HeatmiConfigurationDictionary,
    HeatPumpConfiguration,
    HeatPumpConfigurationDecoder as Decoder,
    HeatPumpConfigurationError,
)

from tests.test_configuration import (
    TRANSACTION_ID,
    create_configuration,
    create_name_record,
    create_page,
    create_parameter,
    create_parameter_definitions,
    create_value_record,
)


KNOWN_NUMERIC_TYPES = {
    Decoder.TYPE_TEMPERATURE,
    Decoder.TYPE_HOURS,
    Decoder.TYPE_MINUTES,
    Decoder.TYPE_SIGNED_INTEGER,
}

UNKNOWN_NUMERIC_TYPES = tuple(
    data_type
    for data_type in range(0x20)
    if data_type not in KNOWN_NUMERIC_TYPES
)

RAW_BOUNDARIES = [
    0,
    1,
    2,
    127,
    255,
    256,
    32767,
    32768,
    65534,
    65535,
]


def assert_raw_fields_preserved(original, decoded):
    assert decoded.id == original.id
    assert decoded.name == original.name
    assert decoded.index == original.index
    assert decoded.group_index == original.group_index

    assert decoded.format == original.format
    assert decoded.flags == original.flags
    assert decoded.data_type == original.data_type

    assert decoded.raw_value == original.raw_value
    assert decoded.raw_min_value == original.raw_min_value
    assert decoded.raw_max_value == original.raw_max_value


def test_all_possible_parameter_formats():
    for parameter_format in range(65536):
        parameter = create_parameter(
            format=parameter_format,
        )

        expected_type = parameter_format & 0xFF
        expected_flags = parameter_format & 0xFF00

        assert parameter.data_type == expected_type
        assert parameter.flags == expected_flags

        assert parameter.is_enum is (
            expected_type >= 0x20
        )

        assert parameter.enum_dictionary_id == (
            expected_type - 0x20
            if expected_type >= 0x20
            else -1
        )

        assert parameter.is_read_only is bool(
            expected_flags & 0x0800
        )

        assert parameter.is_visible is (
            not bool(expected_flags & 0x0400)
        )

        assert parameter.precision == (
            1 if expected_flags & 0x0100 else 0
        )


@pytest.mark.parametrize("raw_value", RAW_BOUNDARIES)
def test_all_unknown_numeric_types_and_flags(raw_value):
    configuration = create_configuration()

    for data_type in UNKNOWN_NUMERIC_TYPES:
        for flags in range(256):
            parameter = create_parameter(
                format=(flags << 8) | data_type,
                raw_value=raw_value,
                raw_min_value=0,
                raw_max_value=65535,
            )

            decoded = Decoder.format_parameter(
                parameter,
                configuration,
            )

            assert_raw_fields_preserved(
                parameter,
                decoded,
            )

            assert decoded.value == raw_value
            assert type(decoded.value) is int

            assert decoded.min_value == 0
            assert decoded.max_value == 65535
            assert decoded.unit == ""

            assert decoded.formatted_value == str(
                raw_value
            )

            assert decoded.formatted_min_value == "0"
            assert decoded.formatted_max_value == "65535"

            assert parameter.value is None


@pytest.mark.parametrize("raw_value", RAW_BOUNDARIES)
def test_all_enum_types_with_missing_dictionaries(raw_value):
    configuration = HeatPumpConfiguration()

    for data_type in range(0x20, 0x100):
        parameter = create_parameter(
            format=0xFF00 | data_type,
            raw_value=raw_value,
            raw_min_value=0,
            raw_max_value=65535,
        )

        decoded = Decoder.format_parameter(
            parameter,
            configuration,
        )

        assert_raw_fields_preserved(
            parameter,
            decoded,
        )

        assert decoded.is_enum
        assert decoded.enum_dictionary_id == (
            data_type - 0x20
        )

        assert decoded.value == str(raw_value)
        assert decoded.min_value == "0"
        assert decoded.max_value == "65535"
        assert decoded.unit == ""


@pytest.mark.parametrize("raw_value", RAW_BOUNDARIES)
def test_all_enum_types_without_configuration(raw_value):
    for data_type in range(0x20, 0x100):
        parameter = create_parameter(
            format=0xFF00 | data_type,
            raw_value=raw_value,
            raw_min_value=0,
            raw_max_value=65535,
        )

        decoded = Decoder.format_parameter(parameter)

        assert_raw_fields_preserved(
            parameter,
            decoded,
        )

        assert decoded.value == raw_value
        assert type(decoded.value) is int

        assert decoded.min_value == 0
        assert decoded.max_value == 65535
        assert decoded.unit == ""


def test_all_raw_values_in_known_enum_dictionary():
    configuration = create_configuration()

    expected_names = {
        0: "OFF",
        1: "CURVE#1.L",
        2: "CURVE#2.L",
    }

    for raw_value in range(65536):
        parameter = create_parameter(
            format=0x0043,
            raw_value=raw_value,
            raw_min_value=0,
            raw_max_value=65535,
        )

        decoded = Decoder.format_parameter(
            parameter,
            configuration,
        )

        assert_raw_fields_preserved(
            parameter,
            decoded,
        )

        assert decoded.value == expected_names.get(
            raw_value,
            str(raw_value),
        )

        assert decoded.min_value == "OFF"
        assert decoded.max_value == "65535"
        assert decoded.unit == ""


def test_all_flags_preserve_enum_interpretation():
    configuration = create_configuration()

    for flags in range(256):
        parameter = create_parameter(
            format=(flags << 8) | 0x43,
            raw_value=1,
            raw_min_value=0,
            raw_max_value=2,
        )

        decoded = Decoder.format_parameter(
            parameter,
            configuration,
        )

        assert_raw_fields_preserved(
            parameter,
            decoded,
        )

        assert decoded.value == "CURVE#1.L"
        assert decoded.min_value == "OFF"
        assert decoded.max_value == "CURVE#2.L"
        assert decoded.unit == ""


@pytest.mark.parametrize("data_type", [
    Decoder.TYPE_TEMPERATURE,
    Decoder.TYPE_HOURS,
    Decoder.TYPE_MINUTES,
    Decoder.TYPE_SIGNED_INTEGER,
])
def test_unknown_flags_do_not_change_known_numeric_values(
    data_type,
):
    configuration = create_configuration()

    for flags in range(256):
        parameter = create_parameter(
            format=(flags << 8) | data_type,
            raw_value=0xFFB7,
            raw_min_value=0xFF00,
            raw_max_value=350,
        )

        reference = create_parameter(
            format=((flags & 1) << 8) | data_type,
            raw_value=0xFFB7,
            raw_min_value=0xFF00,
            raw_max_value=350,
        )

        decoded = Decoder.format_parameter(
            parameter,
            configuration,
        )

        expected = Decoder.format_parameter(
            reference,
            configuration,
        )

        assert_raw_fields_preserved(
            parameter,
            decoded,
        )

        assert decoded.value == expected.value
        assert decoded.min_value == expected.min_value
        assert decoded.max_value == expected.max_value
        assert decoded.unit == expected.unit


@pytest.mark.parametrize("raw_value", [3, 255, 65535])
def test_unknown_enum_does_not_modify_dictionary(raw_value):
    configuration = create_configuration()

    original_items = configuration.get_enum_items(0x23)

    parameter = create_parameter(
        format=0x0043,
        raw_value=raw_value,
        raw_min_value=0,
        raw_max_value=2,
    )

    for _ in range(100):
        decoded = Decoder.format_parameter(
            parameter,
            configuration,
        )

        assert decoded.value == str(raw_value)

        assert configuration.get_enum_items(
            0x23
        ) == original_items

        assert configuration.get_enum_name(
            0x23,
            raw_value,
        ) is None

    known = create_parameter(
        format=0x0043,
        raw_value=1,
    )

    decoded = Decoder.format_parameter(
        known,
        configuration,
    )

    assert decoded.value == "CURVE#1.L"


@pytest.mark.parametrize("reverse", [False, True])
def test_known_and_unknown_parameters_are_independent(reverse):
    configuration = create_configuration()

    unknown_type = UNKNOWN_NUMERIC_TYPES[-1]

    parameters = [
        create_parameter(
            id=0x019B,
            index=0,
            format=0x0101,
            raw_value=225,
        ),
        create_parameter(
            id=0x019C,
            index=1,
            format=0xFF00 | unknown_type,
            raw_value=65535,
        ),
        create_parameter(
            id=0x01B5,
            index=2,
            format=0x0043,
            raw_value=1,
        ),
        create_parameter(
            id=0x01B6,
            index=3,
            format=0x0043,
            raw_value=65535,
        ),
        create_parameter(
            id=0x01B7,
            index=4,
            format=0x00FF,
            raw_value=32768,
        ),
    ]

    if reverse:
        parameters.reverse()

    decoded = Decoder.format_parameters(
        parameters,
        configuration,
    )

    assert len(decoded) == len(parameters)

    for original, result in zip(
        parameters,
        decoded,
        strict=True,
    ):
        assert_raw_fields_preserved(
            original,
            result,
        )

        assert original.value is None

    by_id = {
        parameter.id: parameter
        for parameter in decoded
    }

    assert by_id[0x019B].value == 22.5
    assert by_id[0x019B].unit == "°C"

    assert by_id[0x019C].value == 65535
    assert by_id[0x019C].unit == ""

    assert by_id[0x01B5].value == "CURVE#1.L"
    assert by_id[0x01B6].value == "65535"
    assert by_id[0x01B7].value == "32768"


def create_transaction(
    parameter_format,
    raw_value,
    raw_min_value,
    raw_max_value,
):
    collector = HeatPumpResponseCollector()

    names = (
        create_name_record(0x019B, "Temperature")
        + create_name_record(
            0x01B5,
            "A_ZONE_HEAT_CURVE",
        )
    )

    values = (
        create_value_record(
            0x019B,
            0x0101,
            225,
            350,
            100,
        )
        + create_value_record(
            0x01B5,
            parameter_format,
            raw_value,
            raw_max_value,
            raw_min_value,
        )
    )

    collector.process_page(
        118,
        create_page(
            0x04,
            names,
            group_index=0,
            count=2,
        ),
    )

    collector.process_page(
        119,
        create_page(
            0x05,
            values,
            group_index=0,
            count=2,
        ),
    )

    assert collector.are_responses_complete(
        TRANSACTION_ID,
        (0x04, 0x05),
    )

    return collector


@pytest.mark.parametrize(
    ("parameter_format", "raw_value", "expected"),
    [
        (0x001F, 65535, 65535),
        (0xFF1F, 32768, 32768),
        (0x0043, 65535, "65535"),
        (0xFF43, 3, "3"),
        (0x00FF, 32768, "32768"),
        (0xFFFF, 65535, "65535"),
    ],
)
def test_full_group_with_unknown_values(
    parameter_format,
    raw_value,
    expected,
):
    configuration = create_configuration()

    collector = create_transaction(
        parameter_format,
        raw_value,
        0,
        65535,
    )

    result = Decoder.decode_parameter_group(
        collector,
        TRANSACTION_ID,
        0,
        configuration,
    )

    assert len(result) == 2

    assert result[0].id == 0x019B
    assert result[0].value == 22.5
    assert result[0].unit == "°C"

    assert result[1].id == 0x01B5
    assert result[1].format == parameter_format
    assert result[1].raw_value == raw_value
    assert result[1].raw_min_value == 0
    assert result[1].raw_max_value == 65535
    assert result[1].value == expected
    assert result[1].unit == ""


def test_unknown_parameter_id_requires_updated_definitions():
    configuration = create_configuration()

    definitions = create_parameter_definitions()

    records = (
        create_value_record(
            0x019B,
            0x0101,
            225,
            350,
            100,
        )
        + create_value_record(
            0x1234,
            0x00FF,
            65535,
            65535,
            0,
        )
    )

    page = create_page(
        0x05,
        records,
        group_index=0,
        count=2,
    )

    with pytest.raises(
        HeatPumpConfigurationError,
        match="Unknown parameter",
    ):
        Decoder.decode_parameter_values(
            [page],
            0,
            definitions,
        )

    assert configuration.get_enum_name(
        0x23,
        1,
    ) == "CURVE#1.L"


def test_cached_definitions_accept_updated_parameter_format():
    configuration = create_configuration()

    dictionary = HeatmiConfigurationDictionary(
        configuration=configuration,
    )

    dictionary.store_parameter_group(
        0,
        create_parameter_definitions(),
    )

    collector = create_transaction(
        0x00FF,
        65535,
        0,
        65535,
    )

    result = Decoder.decode_parameter_group_values(
        collector,
        TRANSACTION_ID,
        0,
        dictionary,
    )

    assert len(result) == 2

    assert result[0].id == 0x019B
    assert result[0].value == 22.5

    assert result[1].id == 0x01B5
    assert result[1].format == 0x00FF
    assert result[1].enum_dictionary_id == 0xDF
    assert result[1].raw_value == 65535
    assert result[1].value == "65535"


@pytest.mark.parametrize(
    ("parameter_format", "raw_value"),
    [
        (0x001F, 65535),
        (0xFF1F, 32768),
        (0x0043, 65535),
        (0x00FF, 32768),
        (0xFFFF, 65535),
    ],
)
def test_cached_and_full_decoding_match_for_unknown_values(
    parameter_format,
    raw_value,
):
    configuration = create_configuration()

    dictionary = HeatmiConfigurationDictionary(
        configuration=configuration,
    )

    dictionary.store_parameter_group(
        0,
        create_parameter_definitions(),
    )

    collector = create_transaction(
        parameter_format,
        raw_value,
        0,
        65535,
    )

    full_result = Decoder.decode_parameter_group(
        collector,
        TRANSACTION_ID,
        0,
        configuration,
    )

    cached_result = Decoder.decode_parameter_group_values(
        collector,
        TRANSACTION_ID,
        0,
        dictionary,
    )

    assert cached_result == full_result
