
"""Tests for the Heatmi system status decoder."""

import struct

import pytest

from custom_components.heatmi_local.heatmi.collector import (
    HeatPumpResponseCollector,
)
from custom_components.heatmi_local.heatmi.decoders.system_status import (
    HeatmiSystemStatusDefinition,
    HeatmiSystemStatusDictionary,
    HeatPumpStatusParameter,
    HeatPumpSystemStatusDecoder,
    HeatPumpSystemStatusError,
)


TRANSACTION_ID = 0x02AABBCC

FORMAT_TEMPERATURE = 0x0101
FORMAT_ENUM = 0xFFFE

ENUM_ON = 0x0174
ENUM_OFF = 0x0175


def create_page(
    response_type,
    records=b"",
    total_pages=1,
    page_index=0,
    transaction_id=TRANSACTION_ID,
    padded=True,
):
    header = struct.pack(
        ">IBBB",
        transaction_id,
        total_pages,
        page_index,
        response_type,
    )

    data = header + bytes(2) + records

    return data.ljust(244, b"\x00") if padded else data


def create_dictionary_record(item_id, name):
    text = name.encode("utf-16-be")

    return struct.pack(">HH", item_id, len(text)) + text


def create_definition_record(parameter_format, name, raw_value=0):
    text = name.encode("utf-16-be")

    return struct.pack(
        ">HHH", parameter_format, raw_value, len(text)
    ) + text


def create_value_record(parameter_format, raw_value):
    return struct.pack(">HH", parameter_format, raw_value & 0xFFFF)


def create_definitions():
    return [
        HeatmiSystemStatusDefinition(1, "TR", FORMAT_TEMPERATURE),
        HeatmiSystemStatusDefinition(2, "TA", FORMAT_TEMPERATURE),
        HeatmiSystemStatusDefinition(3, "S3V1", FORMAT_ENUM),
    ]


def create_enum_dictionary():
    return {
        ENUM_ON: "ON",
        ENUM_OFF: "OFF",
    }


def create_complete_collector():
    collector = HeatPumpResponseCollector()

    dictionary_records = (
        create_dictionary_record(ENUM_ON, "ON")
        + create_dictionary_record(ENUM_OFF, "OFF")
    )

    definition_records_1 = (
        create_definition_record(FORMAT_TEMPERATURE, "TR")
        + create_definition_record(FORMAT_TEMPERATURE, "TA")
    )

    definition_records_2 = create_definition_record(
        FORMAT_ENUM, "S3V1"
    )

    value_records = (
        create_value_record(FORMAT_TEMPERATURE, 225)
        + create_value_record(FORMAT_TEMPERATURE, -73)
        + create_value_record(FORMAT_ENUM, ENUM_ON)
    )

    collector.process_page(
        118, create_page(0x0D, dictionary_records)
    )

    collector.process_page(
        119, create_page(0x0B, definition_records_2, 2, 1)
    )

    collector.process_page(
        120, create_page(0x0B, definition_records_1, 2, 0)
    )

    collector.process_page(
        121, create_page(0x0C, value_records)
    )

    return collector


def test_decode_dictionary():
    records = (
        create_dictionary_record(ENUM_ON, "ON")
        + create_dictionary_record(ENUM_OFF, "OFF")
    )

    result = HeatPumpSystemStatusDecoder.decode_dictionary(
        [create_page(0x0D, records)]
    )

    assert result == create_enum_dictionary()


def test_dictionary_multiple_pages():
    first = create_page(
        0x0D, create_dictionary_record(ENUM_ON, "ON"), 2, 0
    )

    second = create_page(
        0x0D, create_dictionary_record(ENUM_OFF, "OFF"), 2, 1
    )

    result = HeatPumpSystemStatusDecoder.decode_dictionary(
        [second, first]
    )

    assert result == create_enum_dictionary()


def test_dictionary_unicode():
    records = create_dictionary_record(ENUM_ON, "WŁĄCZONY")

    result = HeatPumpSystemStatusDecoder.decode_dictionary(
        [create_page(0x0D, records)]
    )

    assert result[ENUM_ON] == "WŁĄCZONY"


@pytest.mark.parametrize("item_id", [0, 0xFFFF])
def test_dictionary_terminator(item_id):
    records = (
        struct.pack(">HH", item_id, 2)
        + b"\x00A"
        + create_dictionary_record(ENUM_ON, "ON")
    )

    result = HeatPumpSystemStatusDecoder.decode_dictionary(
        [create_page(0x0D, records)]
    )

    assert result == {}


def test_dictionary_zero_length():
    records = struct.pack(">HH", ENUM_ON, 0)

    result = HeatPumpSystemStatusDecoder.decode_dictionary(
        [create_page(0x0D, records)]
    )

    assert result == {}


def test_dictionary_invalid_text_length():
    records = struct.pack(">HH", ENUM_ON, 3) + b"ABC"

    with pytest.raises(HeatPumpSystemStatusError):
        HeatPumpSystemStatusDecoder.decode_dictionary(
            [create_page(0x0D, records)]
        )


def test_dictionary_truncated_text():
    records = struct.pack(">HH", ENUM_ON, 20) + b"\x00A"

    with pytest.raises(HeatPumpSystemStatusError):
        HeatPumpSystemStatusDecoder.decode_dictionary(
            [create_page(0x0D, records, padded=False)]
        )


def test_dictionary_invalid_utf16():
    records = struct.pack(">HH", ENUM_ON, 2) + b"\xD8\x00"

    with pytest.raises(HeatPumpSystemStatusError):
        HeatPumpSystemStatusDecoder.decode_dictionary(
            [create_page(0x0D, records)]
        )


def test_decode_definitions():
    records = (
        create_definition_record(FORMAT_TEMPERATURE, "TR")
        + create_definition_record(FORMAT_TEMPERATURE, "TA")
        + create_definition_record(FORMAT_ENUM, "S3V1")
    )

    result = HeatPumpSystemStatusDecoder.decode_definitions(
        [create_page(0x0B, records)]
    )

    assert result == create_definitions()


def test_definitions_out_of_order():
    first = create_page(
        0x0B,
        create_definition_record(FORMAT_TEMPERATURE, "TR"),
        2,
        0,
    )

    second = create_page(
        0x0B,
        create_definition_record(FORMAT_TEMPERATURE, "TA"),
        2,
        1,
    )

    result = HeatPumpSystemStatusDecoder.decode_definitions(
        [second, first]
    )

    assert [item.name for item in result] == ["TR", "TA"]
    assert [item.index for item in result] == [1, 2]


@pytest.mark.parametrize("terminator", [0, 0xFFFF])
def test_definition_terminator(terminator):
    records = (
        create_definition_record(FORMAT_TEMPERATURE, "TR")
        + struct.pack(">H", terminator)
        + create_definition_record(FORMAT_TEMPERATURE, "TA")
    )

    result = HeatPumpSystemStatusDecoder.decode_definitions(
        [create_page(0x0B, records)]
    )

    assert len(result) == 1
    assert result[0].name == "TR"


def test_definition_incomplete_record():
    records = struct.pack(">HH", FORMAT_TEMPERATURE, 225)

    with pytest.raises(HeatPumpSystemStatusError):
        HeatPumpSystemStatusDecoder.decode_definitions(
            [create_page(0x0B, records, padded=False)]
        )


def test_definition_invalid_name_length():
    records = struct.pack(">HHH", FORMAT_TEMPERATURE, 0, 3)

    with pytest.raises(HeatPumpSystemStatusError):
        HeatPumpSystemStatusDecoder.decode_definitions(
            [create_page(0x0B, records)]
        )


def test_definition_empty_name():
    records = struct.pack(">HHH", FORMAT_TEMPERATURE, 0, 0)

    with pytest.raises(HeatPumpSystemStatusError):
        HeatPumpSystemStatusDecoder.decode_definitions(
            [create_page(0x0B, records)]
        )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (225, 22.5),
        (0, 0.0),
        (1, 0.1),
        (-1, -0.1),
        (-73, -7.3),
        (32767, 3276.7),
        (-32768, -3276.8),
    ],
)
def test_temperature_values(raw, expected):
    definitions = [
        HeatmiSystemStatusDefinition(1, "TA", FORMAT_TEMPERATURE)
    ]

    records = create_value_record(FORMAT_TEMPERATURE, raw)

    result = HeatPumpSystemStatusDecoder.decode_values(
        [create_page(0x0C, records)],
        definitions,
        {},
    )

    assert result[0].value == pytest.approx(expected)
    assert result[0].unit == "°C"
    assert result[0].raw_value == raw & 0xFFFF


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (ENUM_ON, "ON"),
        (ENUM_OFF, "OFF"),
        (0x1234, "0x1234"),
    ],
)
def test_enum_values(raw, expected):
    definitions = [
        HeatmiSystemStatusDefinition(1, "S3V1", FORMAT_ENUM)
    ]

    result = HeatPumpSystemStatusDecoder.decode_values(
        [create_page(0x0C, create_value_record(FORMAT_ENUM, raw))],
        definitions,
        create_enum_dictionary(),
    )

    assert result[0].value == expected
    assert result[0].unit == ""


def test_unknown_enum_strict_mode():
    definitions = [
        HeatmiSystemStatusDefinition(1, "S3V1", FORMAT_ENUM)
    ]

    with pytest.raises(HeatPumpSystemStatusError, match="Missing ENUM"):
        HeatPumpSystemStatusDecoder.decode_values(
            [create_page(0x0C, create_value_record(FORMAT_ENUM, 0x1234))],
            definitions,
            create_enum_dictionary(),
            strict_enums=True,
        )


def test_unknown_numeric_format():
    definitions = [
        HeatmiSystemStatusDefinition(1, "UNKNOWN", 0x1234)
    ]

    result = HeatPumpSystemStatusDecoder.decode_values(
        [create_page(0x0C, create_value_record(0x1234, 65535))],
        definitions,
        {},
    )

    assert result[0].value == 65535
    assert isinstance(result[0].value, int)
    assert result[0].unit == ""


def test_decode_multiple_value_pages():
    definitions = create_definitions()

    first = create_page(
        0x0C,
        create_value_record(FORMAT_TEMPERATURE, 225)
        + create_value_record(FORMAT_TEMPERATURE, -73),
        2,
        0,
    )

    second = create_page(
        0x0C,
        create_value_record(FORMAT_ENUM, ENUM_ON),
        2,
        1,
    )

    result = HeatPumpSystemStatusDecoder.decode_values(
        [second, first],
        definitions,
        create_enum_dictionary(),
    )

    assert len(result) == 3
    assert result[0].value == pytest.approx(22.5)
    assert result[1].value == pytest.approx(-7.3)
    assert result[2].value == "ON"


def test_value_format_mismatch():
    definitions = [
        HeatmiSystemStatusDefinition(1, "TR", FORMAT_TEMPERATURE)
    ]

    with pytest.raises(HeatPumpSystemStatusError, match="Invalid format"):
        HeatPumpSystemStatusDecoder.decode_values(
            [create_page(0x0C, create_value_record(FORMAT_ENUM, ENUM_ON))],
            definitions,
            {},
        )


def test_too_many_values():
    definitions = [
        HeatmiSystemStatusDefinition(1, "TR", FORMAT_TEMPERATURE)
    ]

    records = (
        create_value_record(FORMAT_TEMPERATURE, 225)
        + create_value_record(FORMAT_TEMPERATURE, 230)
    )

    with pytest.raises(HeatPumpSystemStatusError, match="exceeds"):
        HeatPumpSystemStatusDecoder.decode_values(
            [create_page(0x0C, records)],
            definitions,
            {},
        )


def test_too_few_values():
    definitions = create_definitions()

    records = create_value_record(FORMAT_TEMPERATURE, 225)

    with pytest.raises(HeatPumpSystemStatusError, match="Received 1 values"):
        HeatPumpSystemStatusDecoder.decode_values(
            [create_page(0x0C, records)],
            definitions,
            {},
        )


def test_incomplete_value():
    definitions = [
        HeatmiSystemStatusDefinition(1, "TR", FORMAT_TEMPERATURE)
    ]

    records = struct.pack(">H", FORMAT_TEMPERATURE)

    with pytest.raises(HeatPumpSystemStatusError, match="Incomplete"):
        HeatPumpSystemStatusDecoder.decode_values(
            [create_page(0x0C, records, padded=False)],
            definitions,
            {},
        )


def test_parameter_hex_properties():
    parameter = HeatPumpStatusParameter(
        index=1,
        name="TA",
        format=FORMAT_TEMPERATURE,
        raw_value=0xFFB7,
        value=-7.3,
        unit="°C",
    )

    assert parameter.format_hex == "0101"
    assert parameter.raw_value_hex == "FFB7"


def test_decode_complete_transaction():
    collector = create_complete_collector()

    result = HeatPumpSystemStatusDecoder.decode(
        collector, TRANSACTION_ID
    )

    assert len(result) == 3

    assert result[0].name == "TR"
    assert result[0].value == pytest.approx(22.5)

    assert result[1].name == "TA"
    assert result[1].value == pytest.approx(-7.3)

    assert result[2].name == "S3V1"
    assert result[2].value == "ON"


def test_decode_incomplete_transaction():
    collector = HeatPumpResponseCollector()

    with pytest.raises(HeatPumpSystemStatusError):
        HeatPumpSystemStatusDecoder.decode(
            collector, TRANSACTION_ID
        )


def test_decode_empty_definitions():
    collector = HeatPumpResponseCollector()

    for response_type in (0x0B, 0x0C, 0x0D):
        collector.process_page(
            118, create_page(response_type)
        )

    with pytest.raises(HeatPumpSystemStatusError, match="empty"):
        HeatPumpSystemStatusDecoder.decode(
            collector, TRANSACTION_ID
        )


def test_decode_system_status_enums():
    collector = create_complete_collector()

    result = HeatPumpSystemStatusDecoder.decode_system_status_enums(
        collector, TRANSACTION_ID
    )

    assert result == create_enum_dictionary()


def test_decode_missing_system_status_enums():
    collector = HeatPumpResponseCollector()

    with pytest.raises(HeatPumpSystemStatusError):
        HeatPumpSystemStatusDecoder.decode_system_status_enums(
            collector, TRANSACTION_ID
        )


def test_create_cached_dictionary():
    collector = create_complete_collector()

    parameters = HeatPumpSystemStatusDecoder.decode(
        collector, TRANSACTION_ID
    )

    dictionary = HeatmiSystemStatusDictionary.from_parameters(
        parameters,
        create_enum_dictionary(),
    )

    assert dictionary.is_complete
    assert dictionary.definitions == tuple(create_definitions())
    assert dictionary.enums == create_enum_dictionary()


def test_cached_dictionary_sorts_definitions():
    definitions = tuple(reversed(create_definitions()))

    dictionary = HeatmiSystemStatusDictionary(
        definitions,
        create_enum_dictionary(),
    )

    assert dictionary.is_complete
    assert dictionary.definitions == tuple(create_definitions())


def test_empty_cached_dictionary():
    dictionary = HeatmiSystemStatusDictionary((), {})

    assert not dictionary.is_complete


def test_cached_dictionary_invalid_indexes():
    dictionary = HeatmiSystemStatusDictionary(
        (
            HeatmiSystemStatusDefinition(1, "TR", FORMAT_TEMPERATURE),
            HeatmiSystemStatusDefinition(3, "TA", FORMAT_TEMPERATURE),
        ),
        {},
    )

    assert not dictionary.is_complete


def test_cached_dictionary_copies_enums():
    enums = create_enum_dictionary()

    dictionary = HeatmiSystemStatusDictionary(
        tuple(create_definitions()), enums
    )

    enums.clear()

    assert dictionary.enums == create_enum_dictionary()


def test_decode_values_only():
    dictionary = HeatmiSystemStatusDictionary(
        tuple(create_definitions()),
        create_enum_dictionary(),
    )

    collector = HeatPumpResponseCollector()

    records = (
        create_value_record(FORMAT_TEMPERATURE, 230)
        + create_value_record(FORMAT_TEMPERATURE, -50)
        + create_value_record(FORMAT_ENUM, ENUM_OFF)
    )

    collector.process_page(
        118, create_page(0x0C, records)
    )

    result = HeatPumpSystemStatusDecoder.decode_values_only(
        collector, TRANSACTION_ID, dictionary
    )

    assert len(result) == 3
    assert result[0].value == pytest.approx(23.0)
    assert result[1].value == pytest.approx(-5.0)
    assert result[2].value == "OFF"


def test_values_only_missing_dictionary():
    collector = create_complete_collector()

    dictionary = HeatmiSystemStatusDictionary((), {})

    with pytest.raises(HeatPumpSystemStatusError, match="Cached"):
        HeatPumpSystemStatusDecoder.decode_values_only(
            collector, TRANSACTION_ID, dictionary
        )


def test_values_only_missing_response():
    collector = HeatPumpResponseCollector()

    dictionary = HeatmiSystemStatusDictionary(
        tuple(create_definitions()),
        create_enum_dictionary(),
    )

    with pytest.raises(HeatPumpSystemStatusError, match="Incomplete"):
        HeatPumpSystemStatusDecoder.decode_values_only(
            collector, TRANSACTION_ID, dictionary
        )


def test_values_only_unknown_enum():
    collector = create_complete_collector()

    dictionary = HeatmiSystemStatusDictionary(
        tuple(create_definitions()),
        {},
    )

    with pytest.raises(HeatPumpSystemStatusError, match="Missing ENUM"):
        HeatPumpSystemStatusDecoder.decode_values_only(
            collector, TRANSACTION_ID, dictionary
        )


def test_invalid_pages_are_ignored():
    pages = [
        None,
        b"",
        bytes(8),
        create_page(0x0C),
    ]

    result = HeatPumpSystemStatusDecoder.decode_definitions(pages)

    assert result == []
