
"""Tests for unknown Heatmi system status formats and values."""

import pytest

from custom_components.heatmi_local.heatmi.collector import (
    HeatPumpResponseCollector,
)
from custom_components.heatmi_local.heatmi.decoders.system_status import (
    HeatmiSystemStatusDefinition,
    HeatmiSystemStatusDictionary,
    HeatPumpSystemStatusDecoder as Decoder,
    HeatPumpSystemStatusError,
)

from tests.test_system_status import (
    ENUM_OFF,
    ENUM_ON,
    FORMAT_ENUM,
    FORMAT_TEMPERATURE,
    TRANSACTION_ID,
    create_definition_record,
    create_dictionary_record,
    create_enum_dictionary,
    create_page,
    create_value_record,
)


RAW_BOUNDARIES = [
    0,
    1,
    127,
    255,
    256,
    32767,
    32768,
    65534,
    65535,
]

RESERVED_FORMATS = {
    0x0000,
    0xFFFF,
}

KNOWN_FORMATS = {
    FORMAT_TEMPERATURE,
    FORMAT_ENUM,
}

UNKNOWN_FORMATS = tuple(
    parameter_format
    for parameter_format in range(65536)
    if parameter_format not in RESERVED_FORMATS
    and parameter_format not in KNOWN_FORMATS
)


def create_single_definition(parameter_format):
    return HeatmiSystemStatusDefinition(
        index=1,
        name="Test parameter",
        format=parameter_format,
    )


def create_transaction(parameters, enums):
    collector = HeatPumpResponseCollector()

    definitions = b"".join(
        create_definition_record(
            parameter_format,
            name,
        )
        for parameter_format, name, _ in parameters
    )

    values = b"".join(
        create_value_record(
            parameter_format,
            raw_value,
        )
        for parameter_format, _, raw_value in parameters
    )

    dictionary = b"".join(
        create_dictionary_record(item_id, name)
        for item_id, name in enums.items()
    )

    collector.process_page(
        118,
        create_page(0x0B, definitions),
    )

    collector.process_page(
        119,
        create_page(0x0C, values),
    )

    collector.process_page(
        120,
        create_page(0x0D, dictionary),
    )

    assert collector.are_responses_complete(
        TRANSACTION_ID,
        (0x0B, 0x0C, 0x0D),
    )

    return collector


def test_all_non_reserved_definition_formats():
    for parameter_format in range(1, 65535):
        page = create_page(
            0x0B,
            create_definition_record(
                parameter_format,
                "Test parameter",
            ),
        )

        result = Decoder.decode_definitions([page])

        assert len(result) == 1

        assert result[0].index == 1
        assert result[0].name == "Test parameter"
        assert result[0].format == parameter_format


@pytest.mark.parametrize("raw_value", RAW_BOUNDARIES)
def test_all_unknown_formats_preserve_raw_values(raw_value):
    for parameter_format in UNKNOWN_FORMATS:
        definition = create_single_definition(
            parameter_format
        )

        page = create_page(
            0x0C,
            create_value_record(
                parameter_format,
                raw_value,
            ),
        )

        result = Decoder.decode_values(
            [page],
            [definition],
            {},
        )

        assert len(result) == 1

        parameter = result[0]

        assert parameter.index == 1
        assert parameter.name == "Test parameter"

        assert parameter.format == parameter_format
        assert parameter.raw_value == raw_value

        assert parameter.value == raw_value
        assert type(parameter.value) is int

        assert parameter.unit == ""

        assert parameter.format_hex == (
            f"{parameter_format:04X}"
        )

        assert parameter.raw_value_hex == (
            f"{raw_value:04X}"
        )


def test_all_raw_temperature_values():
    definition = create_single_definition(
        FORMAT_TEMPERATURE
    )

    for raw_value in range(65536):
        page = create_page(
            0x0C,
            create_value_record(
                FORMAT_TEMPERATURE,
                raw_value,
            ),
        )

        result = Decoder.decode_values(
            [page],
            [definition],
            {},
        )

        expected_signed = (
            raw_value - 65536
            if raw_value >= 32768
            else raw_value
        )

        parameter = result[0]

        assert parameter.raw_value == raw_value
        assert parameter.value == expected_signed / 10.0
        assert parameter.unit == "°C"
        assert type(parameter.value) is float


def test_all_raw_enum_values():
    definition = create_single_definition(
        FORMAT_ENUM
    )

    dictionary = create_enum_dictionary()

    for raw_value in range(65536):
        page = create_page(
            0x0C,
            create_value_record(
                FORMAT_ENUM,
                raw_value,
            ),
        )

        result = Decoder.decode_values(
            [page],
            [definition],
            dictionary,
        )

        parameter = result[0]

        assert parameter.format == FORMAT_ENUM
        assert parameter.raw_value == raw_value

        assert parameter.value == dictionary.get(
            raw_value,
            f"0x{raw_value:04X}",
        )

        assert type(parameter.value) is str
        assert parameter.unit == ""


@pytest.mark.parametrize("raw_value", RAW_BOUNDARIES)
def test_enum_with_empty_dictionary(raw_value):
    definition = create_single_definition(
        FORMAT_ENUM
    )

    page = create_page(
        0x0C,
        create_value_record(
            FORMAT_ENUM,
            raw_value,
        ),
    )

    result = Decoder.decode_values(
        [page],
        [definition],
        {},
    )

    assert len(result) == 1
    assert result[0].raw_value == raw_value

    assert result[0].value == (
        f"0x{raw_value:04X}"
    )

    assert result[0].unit == ""


@pytest.mark.parametrize("raw_value", RAW_BOUNDARIES)
def test_unknown_enum_rejected_in_strict_mode(raw_value):
    definition = create_single_definition(
        FORMAT_ENUM
    )

    dictionary = create_enum_dictionary()

    original_dictionary = dict(dictionary)

    page = create_page(
        0x0C,
        create_value_record(
            FORMAT_ENUM,
            raw_value,
        ),
    )

    with pytest.raises(
        HeatPumpSystemStatusError,
        match="Missing ENUM definition",
    ):
        Decoder.decode_values(
            [page],
            [definition],
            dictionary,
            strict_enums=True,
        )

    assert dictionary == original_dictionary


@pytest.mark.parametrize(
    ("raw_value", "expected"),
    [
        (ENUM_ON, "ON"),
        (ENUM_OFF, "OFF"),
    ],
)
def test_known_enum_accepted_in_strict_mode(
    raw_value,
    expected,
):
    definition = create_single_definition(
        FORMAT_ENUM
    )

    page = create_page(
        0x0C,
        create_value_record(
            FORMAT_ENUM,
            raw_value,
        ),
    )

    result = Decoder.decode_values(
        [page],
        [definition],
        create_enum_dictionary(),
        strict_enums=True,
    )

    assert result[0].value == expected
    assert result[0].raw_value == raw_value


@pytest.mark.parametrize("reverse", [False, True])
def test_known_and_unknown_parameters_are_independent(
    reverse,
):
    parameters = [
        (FORMAT_TEMPERATURE, "Temperature", 225),
        (0x1234, "Unknown numeric", 65535),
        (FORMAT_ENUM, "Known ENUM", ENUM_ON),
        (FORMAT_ENUM, "Unknown ENUM", 0xABCD),
        (0xFFFD, "Another numeric", 32768),
        (FORMAT_TEMPERATURE, "Negative temperature", -73),
    ]

    if reverse:
        parameters.reverse()

    collector = create_transaction(
        parameters,
        create_enum_dictionary(),
    )

    result = Decoder.decode(
        collector,
        TRANSACTION_ID,
    )

    assert len(result) == len(parameters)

    for index, (parameter, source) in enumerate(
        zip(result, parameters, strict=True),
        start=1,
    ):
        parameter_format, name, raw_value = source

        assert parameter.index == index
        assert parameter.name == name
        assert parameter.format == parameter_format
        assert parameter.raw_value == raw_value & 0xFFFF

    by_name = {
        parameter.name: parameter
        for parameter in result
    }

    assert by_name["Temperature"].value == 22.5
    assert by_name["Temperature"].unit == "°C"

    assert by_name["Unknown numeric"].value == 65535
    assert by_name["Unknown numeric"].unit == ""

    assert by_name["Known ENUM"].value == "ON"
    assert by_name["Unknown ENUM"].value == "0xABCD"

    assert by_name["Another numeric"].value == 32768

    assert by_name["Negative temperature"].value == -7.3
    assert by_name["Negative temperature"].unit == "°C"


@pytest.mark.parametrize("reverse", [False, True])
def test_unknown_formats_across_multiple_pages(reverse):
    definitions = [
        create_definition_record(
            FORMAT_TEMPERATURE,
            "Temperature",
        ),
        create_definition_record(
            0x1234,
            "Unknown numeric",
        ),
        create_definition_record(
            FORMAT_ENUM,
            "Unknown ENUM",
        ),
    ]

    values = [
        create_value_record(
            FORMAT_TEMPERATURE,
            225,
        ),
        create_value_record(
            0x1234,
            65535,
        ),
        create_value_record(
            FORMAT_ENUM,
            0xABCD,
        ),
    ]

    definition_pages = [
        create_page(0x0B, records, 3, index)
        for index, records in enumerate(definitions)
    ]

    value_pages = [
        create_page(0x0C, records, 3, index)
        for index, records in enumerate(values)
    ]

    if reverse:
        definition_pages.reverse()
        value_pages.reverse()

    decoded_definitions = Decoder.decode_definitions(
        definition_pages
    )

    result = Decoder.decode_values(
        value_pages,
        decoded_definitions,
        create_enum_dictionary(),
    )

    assert len(result) == 3

    assert [parameter.index for parameter in result] == [
        1,
        2,
        3,
    ]

    assert [parameter.value for parameter in result] == [
        22.5,
        65535,
        "0xABCD",
    ]


@pytest.mark.parametrize(
    "parameter_format",
    [
        0x0001,
        0x0102,
        0x1234,
        0x8000,
        0xFFFD,
    ],
)
def test_cached_and_full_unknown_numeric_formats_match(
    parameter_format,
):
    parameters = [
        (FORMAT_TEMPERATURE, "Temperature", 225),
        (parameter_format, "Unknown numeric", 65535),
        (FORMAT_ENUM, "Known ENUM", ENUM_ON),
    ]

    enums = create_enum_dictionary()

    collector = create_transaction(
        parameters,
        enums,
    )

    full_result = Decoder.decode(
        collector,
        TRANSACTION_ID,
    )

    dictionary = (
        HeatmiSystemStatusDictionary.from_parameters(
            full_result,
            enums,
        )
    )

    cached_result = Decoder.decode_values_only(
        collector,
        TRANSACTION_ID,
        dictionary,
    )

    assert cached_result == full_result

    assert cached_result[1].value == 65535
    assert cached_result[1].unit == ""
    assert cached_result[1].format == parameter_format


@pytest.mark.parametrize(
    "new_enum",
    [
        0x0001,
        0x1234,
        0x8000,
        0xFFFE,
    ],
)
def test_updated_enum_dictionary_recovers_cached_read(
    new_enum,
):
    definitions = (
        create_single_definition(FORMAT_ENUM),
    )

    old_dictionary = HeatmiSystemStatusDictionary(
        definitions=definitions,
        enums=create_enum_dictionary(),
    )

    original_enums = dict(old_dictionary.enums)

    parameters = [
        (
            FORMAT_ENUM,
            "Test parameter",
            new_enum,
        ),
    ]

    updated_enums = create_enum_dictionary()
    updated_enums[new_enum] = "NEW STATE"

    collector = create_transaction(
        parameters,
        updated_enums,
    )

    with pytest.raises(
        HeatPumpSystemStatusError,
        match="Missing ENUM definition",
    ):
        Decoder.decode_values_only(
            collector,
            TRANSACTION_ID,
            old_dictionary,
        )

    assert old_dictionary.enums == original_enums

    full_result = Decoder.decode(
        collector,
        TRANSACTION_ID,
    )

    assert full_result[0].value == "NEW STATE"
    assert full_result[0].raw_value == new_enum

    received_enums = Decoder.decode_system_status_enums(
        collector,
        TRANSACTION_ID,
    )

    new_dictionary = (
        HeatmiSystemStatusDictionary.from_parameters(
            full_result,
            received_enums,
        )
    )

    cached_result = Decoder.decode_values_only(
        collector,
        TRANSACTION_ID,
        new_dictionary,
    )

    assert cached_result == full_result

    assert old_dictionary.enums == original_enums
    assert new_enum not in old_dictionary.enums

    assert new_dictionary.enums[new_enum] == "NEW STATE"


@pytest.mark.parametrize(
    "new_format",
    [
        0x0001,
        0x0102,
        0x1234,
        0xFFFD,
    ],
)
def test_changed_format_requires_updated_definition(
    new_format,
):
    old_dictionary = HeatmiSystemStatusDictionary(
        definitions=(
            create_single_definition(
                FORMAT_TEMPERATURE
            ),
        ),
        enums={},
    )

    collector = create_transaction(
        [
            (
                new_format,
                "Test parameter",
                65535,
            ),
        ],
        {},
    )

    with pytest.raises(
        HeatPumpSystemStatusError,
        match="Invalid format",
    ):
        Decoder.decode_values_only(
            collector,
            TRANSACTION_ID,
            old_dictionary,
        )

    full_result = Decoder.decode(
        collector,
        TRANSACTION_ID,
    )

    assert full_result[0].format == new_format
    assert full_result[0].raw_value == 65535
    assert full_result[0].value == 65535
    assert full_result[0].unit == ""

    updated_dictionary = (
        HeatmiSystemStatusDictionary.from_parameters(
            full_result,
            {},
        )
    )

    cached_result = Decoder.decode_values_only(
        collector,
        TRANSACTION_ID,
        updated_dictionary,
    )

    assert cached_result == full_result

    assert old_dictionary.definitions[0].format == (
        FORMAT_TEMPERATURE
    )


@pytest.mark.parametrize(
    "raw_value",
    [
        0x0000,
        0x1234,
        0xFFFF,
    ],
)
def test_unknown_enum_does_not_modify_dictionary(
    raw_value,
):
    dictionary = create_enum_dictionary()

    original_dictionary = dict(dictionary)

    definition = create_single_definition(
        FORMAT_ENUM
    )

    unknown_page = create_page(
        0x0C,
        create_value_record(
            FORMAT_ENUM,
            raw_value,
        ),
    )

    known_page = create_page(
        0x0C,
        create_value_record(
            FORMAT_ENUM,
            ENUM_ON,
        ),
    )

    for _ in range(100):
        unknown = Decoder.decode_values(
            [unknown_page],
            [definition],
            dictionary,
        )

        assert unknown[0].value == (
            f"0x{raw_value:04X}"
        )

        assert dictionary == original_dictionary

        known = Decoder.decode_values(
            [known_page],
            [definition],
            dictionary,
            strict_enums=True,
        )

        assert known[0].value == "ON"
        assert dictionary == original_dictionary
