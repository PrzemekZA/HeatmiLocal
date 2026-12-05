
"""Tests for the Heatmi module status decoder."""

import struct

import pytest

from custom_components.heatmi_local.heatmi.collector import (
    HeatPumpResponseCollector,
)
from custom_components.heatmi_local.heatmi.decoders.module_status import (
    HeatmiModuleStatusDictionary,
    HeatPumpModuleStatusDecoder,
    HeatPumpModuleStatusError,
    HeatPumpModuleStatusParameter,
)


TRANSACTION_ID = 0x02AABBCC

Decoder = HeatPumpModuleStatusDecoder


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


def create_definition_record(parameter_id, name):
    text = name.encode("utf-16-be")

    return struct.pack(">HH", parameter_id, len(text)) + text


def create_value_record(
    parameter_id,
    flags=0,
    precision=0,
    unit_code=0,
    raw_value=0,
):
    return struct.pack(
        ">HHBBH",
        parameter_id,
        flags,
        precision,
        unit_code,
        raw_value & 0xFFFF,
    )


def create_definitions():
    return {
        0x0145: "Parameter A",
        0x0146: "Parameter B",
        0x0147: "Parameter C",
    }


def create_complete_collector():
    collector = HeatPumpResponseCollector()

    definitions_1 = (
        create_definition_record(0x0145, "Parameter A")
        + create_definition_record(0x0146, "Parameter B")
    )

    definitions_2 = create_definition_record(
        0x0147, "Parameter C"
    )

    values = (
        create_value_record(0x0145, 0x0001, 1, 0x01, -73)
        + create_value_record(0x0146, 0x0002, 2, 0x05, 235)
    )

    collector.process_page(
        118, create_page(0x06, definitions_2, 2, 1)
    )

    collector.process_page(
        119, create_page(0x06, definitions_1, 2, 0)
    )

    collector.process_page(
        120, create_page(0x07, values)
    )

    return collector


@pytest.mark.parametrize(
    ("unit_code", "expected"),
    [
        (0x00, ""),
        (0x01, "°C"),
        (0x03, "A"),
        (0x05, "bar"),
        (0x06, "%"),
        (0x08, "rps"),
        (0x09, "rpm"),
        (0x10, "step"),
        (0x11, "V"),
        (0x16, "l/h"),
        (0x02, "0x02"),
        (0xFF, "0xFF"),
    ],
)
def test_get_unit(unit_code, expected):
    assert Decoder.get_unit(unit_code) == expected


@pytest.mark.parametrize(
    ("raw", "precision", "unit_code", "expected"),
    [
        (225, 1, 0x01, 22.5),
        (0xFFB7, 1, 0x01, -7.3),
        (0xFFFF, 1, 0x01, -0.1),
        (0x8000, 1, 0x01, -3276.8),
        (0x7FFF, 1, 0x01, 3276.7),
        (235, 2, 0x05, 2.35),
        (1234, 3, 0x03, 1.234),
        (1200, 0, 0x09, 1200),
        (50, 0, 0x08, 50),
        (65535, 0, 0x00, 65535),
        (65535, 1, 0x03, 6553.5),
        (1, 6, 0x00, 0.000001),
        (0, 0, 0x01, 0),
    ],
)
def test_decode_numeric_value(
    raw, precision, unit_code, expected
):
    result = Decoder.decode_numeric_value(
        raw, precision, unit_code
    )

    assert result == pytest.approx(expected)


def test_numeric_value_integer_type():
    result = Decoder.decode_numeric_value(1200, 0, 0x09)

    assert isinstance(result, int)


def test_numeric_value_float_type():
    result = Decoder.decode_numeric_value(225, 1, 0x01)

    assert isinstance(result, float)


@pytest.mark.parametrize("precision", [-1, 7, 255])
def test_invalid_precision(precision):
    with pytest.raises(HeatPumpModuleStatusError):
        Decoder.decode_numeric_value(100, precision, 0x01)


@pytest.mark.parametrize("raw", [-1, 65536])
def test_invalid_raw_value(raw):
    with pytest.raises(HeatPumpModuleStatusError):
        Decoder.decode_numeric_value(raw, 0, 0x00)


def test_decode_definitions():
    records = (
        create_definition_record(0x0145, "Parameter A")
        + create_definition_record(0x0146, "Parameter B")
        + create_definition_record(0x0147, "Parameter C")
    )

    result = Decoder.decode_definitions(
        [create_page(0x06, records)]
    )

    assert result == create_definitions()


def test_definitions_multiple_pages():
    first = create_page(
        0x06,
        create_definition_record(0x0145, "Parameter A"),
        2,
        0,
    )

    second = create_page(
        0x06,
        create_definition_record(0x0146, "Parameter B"),
        2,
        1,
    )

    result = Decoder.decode_definitions([second, first])

    assert list(result) == [0x0145, 0x0146]


def test_definitions_unicode():
    records = create_definition_record(
        0x0145, "Temperatura sprężarki"
    )

    result = Decoder.decode_definitions(
        [create_page(0x06, records)]
    )

    assert result[0x0145] == "Temperatura sprężarki"


@pytest.mark.parametrize("terminator", [0x0000, 0xFFFF])
def test_definition_terminator(terminator):
    records = (
        create_definition_record(0x0145, "Parameter A")
        + struct.pack(">H", terminator)
        + create_definition_record(0x0146, "Parameter B")
    )

    result = Decoder.decode_definitions(
        [create_page(0x06, records)]
    )

    assert result == {0x0145: "Parameter A"}


def test_definition_incomplete_header():
    records = struct.pack(">H", 0x0145)

    with pytest.raises(HeatPumpModuleStatusError):
        Decoder.decode_definitions(
            [create_page(0x06, records, padded=False)]
        )


@pytest.mark.parametrize("length", [0, 1, 3, 5])
def test_definition_invalid_length(length):
    records = struct.pack(">HH", 0x0145, length)

    with pytest.raises(HeatPumpModuleStatusError):
        Decoder.decode_definitions(
            [create_page(0x06, records)]
        )


def test_definition_truncated_name():
    records = struct.pack(">HH", 0x0145, 20) + b"\x00A"

    with pytest.raises(HeatPumpModuleStatusError):
        Decoder.decode_definitions(
            [create_page(0x06, records, padded=False)]
        )


def test_definition_invalid_utf16():
    records = struct.pack(">HH", 0x0145, 2) + b"\xD8\x00"

    with pytest.raises(HeatPumpModuleStatusError):
        Decoder.decode_definitions(
            [create_page(0x06, records)]
        )


def test_definition_invalid_pages():
    pages = [
        None,
        b"",
        bytes(8),
        create_page(0x07),
    ]

    assert Decoder.decode_definitions(pages) == {}


def test_decode_single_value():
    records = create_value_record(
        0x0145,
        flags=0x1234,
        precision=1,
        unit_code=0x01,
        raw_value=225,
    )

    result = Decoder.decode_values(
        [create_page(0x07, records)],
        create_definitions(),
    )

    assert len(result) == 1

    parameter = result[0]

    assert parameter.id == 0x0145
    assert parameter.name == "Parameter A"
    assert parameter.flags == 0x1234
    assert parameter.precision == 1
    assert parameter.unit_code == 0x01
    assert parameter.raw_value == 225
    assert parameter.numeric_value == pytest.approx(22.5)
    assert parameter.value == pytest.approx(22.5)
    assert parameter.formatted_value == "22.5"
    assert parameter.unit == "°C"


def test_decode_negative_temperature():
    records = create_value_record(
        0x0145,
        precision=1,
        unit_code=0x01,
        raw_value=-73,
    )

    result = Decoder.decode_values(
        [create_page(0x07, records)],
        create_definitions(),
    )

    assert result[0].raw_value == 0xFFB7
    assert result[0].numeric_value == pytest.approx(-7.3)
    assert result[0].formatted_value == "-7.3"


def test_decode_multiple_values():
    records = (
        create_value_record(0x0145, 0, 1, 0x01, 225)
        + create_value_record(0x0146, 0, 2, 0x05, 235)
    )

    result = Decoder.decode_values(
        [create_page(0x07, records)],
        create_definitions(),
    )

    assert len(result) == 2
    assert result[0].numeric_value == pytest.approx(22.5)
    assert result[1].numeric_value == pytest.approx(2.35)
    assert result[1].unit == "bar"


def test_values_multiple_pages():
    first = create_page(
        0x07,
        create_value_record(0x0145, 0, 1, 0x01, 225),
        2,
        0,
    )

    second = create_page(
        0x07,
        create_value_record(0x0146, 0, 2, 0x05, 235),
        2,
        1,
    )

    result = Decoder.decode_values(
        [second, first],
        create_definitions(),
    )

    assert [item.id for item in result] == [0x0145, 0x0146]


def test_values_match_by_id_not_position():
    records = (
        create_value_record(0x0147, raw_value=100)
        + create_value_record(0x0145, raw_value=200)
    )

    result = Decoder.decode_values(
        [create_page(0x07, records)],
        create_definitions(),
    )

    assert result[0].name == "Parameter C"
    assert result[1].name == "Parameter A"


def test_values_fewer_than_definitions():
    records = create_value_record(0x0145, raw_value=100)

    result = Decoder.decode_values(
        [create_page(0x07, records)],
        create_definitions(),
    )

    assert len(result) == 1


@pytest.mark.parametrize("terminator", [0x0000, 0xFFFF])
def test_value_terminator(terminator):
    records = (
        create_value_record(0x0145, raw_value=100)
        + struct.pack(">H", terminator)
        + create_value_record(0x0146, raw_value=200)
    )

    result = Decoder.decode_values(
        [create_page(0x07, records)],
        create_definitions(),
    )

    assert len(result) == 1


def test_value_incomplete_record():
    records = struct.pack(">HH", 0x0145, 0)

    with pytest.raises(
        HeatPumpModuleStatusError,
        match="Incomplete",
    ):
        Decoder.decode_values(
            [create_page(0x07, records, padded=False)],
            create_definitions(),
        )


def test_value_invalid_precision():
    records = create_value_record(
        0x0145, precision=7, raw_value=100
    )

    with pytest.raises(
        HeatPumpModuleStatusError,
        match="Invalid precision",
    ):
        Decoder.decode_values(
            [create_page(0x07, records)],
            create_definitions(),
        )


def test_unknown_parameter():
    records = create_value_record(
        0x1234, raw_value=100
    )

    result = Decoder.decode_values(
        [create_page(0x07, records)],
        create_definitions(),
    )

    assert result[0].name == "Unknown parameter 0x1234"


def test_unknown_parameter_strict_mode():
    records = create_value_record(
        0x1234, raw_value=100
    )

    with pytest.raises(
        HeatPumpModuleStatusError,
        match="Missing definition",
    ):
        Decoder.decode_values(
            [create_page(0x07, records)],
            create_definitions(),
            strict_definitions=True,
        )


def test_unknown_unit_code():
    records = create_value_record(
        0x0145,
        precision=1,
        unit_code=0xFF,
        raw_value=100,
    )

    result = Decoder.decode_values(
        [create_page(0x07, records)],
        create_definitions(),
    )

    assert result[0].unit == "0xFF"
    assert result[0].numeric_value == pytest.approx(10.0)


def test_value_invalid_pages():
    pages = [
        None,
        b"",
        bytes(8),
        create_page(0x06),
    ]

    assert Decoder.decode_values(pages, {}) == []


def test_parameter_hex_properties():
    parameter = HeatPumpModuleStatusParameter(
        id=0x0145,
        name="Parameter A",
        flags=0x1234,
        precision=1,
        unit_code=0x01,
        raw_value=0xFFB7,
        numeric_value=-7.3,
        unit="°C",
    )

    assert parameter.id_hex == "0145"
    assert parameter.flags_hex == "1234"
    assert parameter.unit_code_hex == "01"
    assert parameter.raw_value_hex == "FFB7"


def test_formatted_value_precision():
    parameter = HeatPumpModuleStatusParameter(
        id=0x0145,
        name="Parameter A",
        flags=0,
        precision=3,
        unit_code=0,
        raw_value=1200,
        numeric_value=1.2,
        unit="",
    )

    assert parameter.formatted_value == "1.200"


def test_decode_complete_transaction():
    collector = create_complete_collector()

    result = Decoder.decode(collector, TRANSACTION_ID)

    assert len(result) == 2

    assert result[0].id == 0x0145
    assert result[0].numeric_value == pytest.approx(-7.3)

    assert result[1].id == 0x0146
    assert result[1].numeric_value == pytest.approx(2.35)


def test_decode_incomplete_transaction():
    collector = HeatPumpResponseCollector()

    with pytest.raises(HeatPumpModuleStatusError):
        Decoder.decode(collector, TRANSACTION_ID)


def test_decode_empty_definitions():
    collector = HeatPumpResponseCollector()

    collector.process_page(118, create_page(0x06))
    collector.process_page(119, create_page(0x07))

    with pytest.raises(
        HeatPumpModuleStatusError,
        match="empty",
    ):
        Decoder.decode(collector, TRANSACTION_ID)


def test_decode_module_status_definitions():
    collector = create_complete_collector()

    result = Decoder.decode_module_status_definitions(
        collector, TRANSACTION_ID
    )

    assert result == create_definitions()


def test_decode_missing_module_definitions():
    collector = HeatPumpResponseCollector()

    with pytest.raises(HeatPumpModuleStatusError):
        Decoder.decode_module_status_definitions(
            collector, TRANSACTION_ID
        )


def test_cached_dictionary_complete():
    dictionary = HeatmiModuleStatusDictionary(
        create_definitions()
    )

    assert dictionary.is_complete


def test_cached_dictionary_empty():
    dictionary = HeatmiModuleStatusDictionary({})

    assert not dictionary.is_complete


def test_cached_dictionary_copies_definitions():
    definitions = create_definitions()

    dictionary = HeatmiModuleStatusDictionary(definitions)

    definitions.clear()

    assert dictionary.definitions == create_definitions()


def test_decode_values_only():
    collector = HeatPumpResponseCollector()

    dictionary = HeatmiModuleStatusDictionary(
        create_definitions()
    )

    records = (
        create_value_record(0x0145, 0, 1, 0x01, 225)
        + create_value_record(0x0146, 0, 2, 0x05, 235)
    )

    collector.process_page(
        118, create_page(0x07, records)
    )

    result = Decoder.decode_values_only(
        collector, TRANSACTION_ID, dictionary
    )

    assert len(result) == 2
    assert result[0].numeric_value == pytest.approx(22.5)
    assert result[1].numeric_value == pytest.approx(2.35)


def test_values_only_matches_full_decode():
    collector = create_complete_collector()

    definitions = Decoder.decode_module_status_definitions(
        collector, TRANSACTION_ID
    )

    dictionary = HeatmiModuleStatusDictionary(definitions)

    full_result = Decoder.decode(
        collector, TRANSACTION_ID
    )

    cached_result = Decoder.decode_values_only(
        collector, TRANSACTION_ID, dictionary
    )

    assert full_result == cached_result


def test_values_only_missing_dictionary():
    collector = create_complete_collector()

    dictionary = HeatmiModuleStatusDictionary({})

    with pytest.raises(
        HeatPumpModuleStatusError,
        match="Cached",
    ):
        Decoder.decode_values_only(
            collector, TRANSACTION_ID, dictionary
        )


def test_values_only_missing_response():
    collector = HeatPumpResponseCollector()

    dictionary = HeatmiModuleStatusDictionary(
        create_definitions()
    )

    with pytest.raises(
        HeatPumpModuleStatusError,
        match="Incomplete",
    ):
        Decoder.decode_values_only(
            collector, TRANSACTION_ID, dictionary
        )


def test_values_only_missing_parameter_definition():
    collector = create_complete_collector()

    dictionary = HeatmiModuleStatusDictionary(
        {0x0145: "Parameter A"}
    )

    with pytest.raises(
        HeatPumpModuleStatusError,
        match="Missing definition",
    ):
        Decoder.decode_values_only(
            collector, TRANSACTION_ID, dictionary
        )
