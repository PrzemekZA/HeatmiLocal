
"""Robustness tests for Heatmi system status decoding."""

import struct

import pytest

from custom_components.heatmi_local.heatmi.collector import (
    HeatPumpResponseCollector,
)
from custom_components.heatmi_local.heatmi.decoders.system_status import (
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
    create_definitions,
    create_dictionary_record,
    create_enum_dictionary,
    create_page,
    create_value_record,
)


@pytest.mark.parametrize("length", range(2, 10))
def test_truncated_definition_at_every_boundary(length):
    record = create_definition_record(
        FORMAT_TEMPERATURE,
        "TR",
    )

    page = create_page(
        0x0B,
        record[:length],
        padded=False,
    )

    with pytest.raises(HeatPumpSystemStatusError):
        Decoder.decode_definitions([page])


@pytest.mark.parametrize("length", range(4, 8))
def test_truncated_dictionary_record_at_every_boundary(length):
    record = create_dictionary_record(ENUM_ON, "ON")

    page = create_page(
        0x0D,
        record[:length],
        padded=False,
    )

    with pytest.raises(HeatPumpSystemStatusError):
        Decoder.decode_dictionary([page])


@pytest.mark.parametrize("length", [2, 3])
def test_truncated_value_at_every_boundary(length):
    definitions = create_definitions()[:1]

    record = create_value_record(
        FORMAT_TEMPERATURE,
        225,
    )

    page = create_page(
        0x0C,
        record[:length],
        padded=False,
    )

    with pytest.raises(
        HeatPumpSystemStatusError,
        match="Incomplete system status value",
    ):
        Decoder.decode_values(
            [page],
            definitions,
            {},
        )


@pytest.mark.parametrize("length", [0, 1, 3, 5, 65535])
def test_invalid_definition_name_lengths(length):
    record = struct.pack(
        ">HHH",
        FORMAT_TEMPERATURE,
        0,
        length,
    )

    record += "AB".encode("utf-16-be")

    page = create_page(
        0x0B,
        record,
        padded=False,
    )

    with pytest.raises(HeatPumpSystemStatusError):
        Decoder.decode_definitions([page])


@pytest.mark.parametrize("length", [1, 3, 5, 65535])
def test_invalid_dictionary_name_lengths(length):
    record = struct.pack(
        ">HH",
        ENUM_ON,
        length,
    )

    record += "AB".encode("utf-16-be")

    page = create_page(
        0x0D,
        record,
        padded=False,
    )

    with pytest.raises(HeatPumpSystemStatusError):
        Decoder.decode_dictionary([page])


@pytest.mark.parametrize("invalid_text", [
    b"\xD8\x00",
    b"\xDC\x00",
    b"\xD8\x00\x00A",
])
def test_invalid_definition_utf16_on_second_page(invalid_text):
    first = create_page(
        0x0B,
        create_definition_record(FORMAT_TEMPERATURE, "TR"),
        total_pages=2,
        page_index=0,
    )

    record = struct.pack(
        ">HHH",
        FORMAT_TEMPERATURE,
        0,
        len(invalid_text),
    ) + invalid_text

    second = create_page(
        0x0B,
        record,
        total_pages=2,
        page_index=1,
        padded=False,
    )

    with pytest.raises(
        HeatPumpSystemStatusError,
        match="Invalid UTF-16",
    ):
        Decoder.decode_definitions([first, second])


@pytest.mark.parametrize("invalid_text", [
    b"\xD8\x00",
    b"\xDC\x00",
    b"\xD8\x00\x00A",
])
def test_invalid_dictionary_utf16_on_second_page(invalid_text):
    first = create_page(
        0x0D,
        create_dictionary_record(ENUM_ON, "ON"),
        total_pages=2,
        page_index=0,
    )

    record = struct.pack(
        ">HH",
        ENUM_OFF,
        len(invalid_text),
    ) + invalid_text

    second = create_page(
        0x0D,
        record,
        total_pages=2,
        page_index=1,
        padded=False,
    )

    with pytest.raises(
        HeatPumpSystemStatusError,
        match="Invalid UTF-16",
    ):
        Decoder.decode_dictionary([first, second])


@pytest.mark.parametrize("invalid_format", [
    FORMAT_TEMPERATURE,
    0x1234,
    0x0102,
])
def test_value_format_mismatch_on_second_page(invalid_format):
    definitions = create_definitions()

    first = create_page(
        0x0C,
        create_value_record(FORMAT_TEMPERATURE, 225)
        + create_value_record(FORMAT_TEMPERATURE, -73),
        total_pages=2,
        page_index=0,
    )

    second = create_page(
        0x0C,
        create_value_record(invalid_format, ENUM_ON),
        total_pages=2,
        page_index=1,
    )

    with pytest.raises(
        HeatPumpSystemStatusError,
        match="Invalid format",
    ):
        Decoder.decode_values(
            [first, second],
            definitions,
            create_enum_dictionary(),
        )


@pytest.mark.parametrize("terminator", [0x0000, 0xFFFF])
def test_value_records_ignore_data_after_terminator(terminator):
    definitions = create_definitions()[:1]

    records = create_value_record(
        FORMAT_TEMPERATURE,
        225,
    )

    records += struct.pack(">H", terminator)

    records += create_value_record(
        FORMAT_TEMPERATURE,
        999,
    )

    page = create_page(
        0x0C,
        records,
        padded=False,
    )

    result = Decoder.decode_values(
        [page],
        definitions,
        {},
    )

    assert len(result) == 1
    assert result[0].raw_value == 225
    assert result[0].value == 22.5


@pytest.mark.parametrize("terminator", [0x0000, 0xFFFF])
def test_definition_terminator_does_not_skip_next_page(terminator):
    first_records = create_definition_record(
        FORMAT_TEMPERATURE,
        "TR",
    )

    first_records += struct.pack(">H", terminator)

    first_records += create_definition_record(
        FORMAT_TEMPERATURE,
        "IGNORED",
    )

    first = create_page(
        0x0B,
        first_records,
        total_pages=2,
        page_index=0,
    )

    second = create_page(
        0x0B,
        create_definition_record(FORMAT_TEMPERATURE, "TA"),
        total_pages=2,
        page_index=1,
    )

    result = Decoder.decode_definitions([first, second])

    assert [item.name for item in result] == ["TR", "TA"]
    assert [item.index for item in result] == [1, 2]


@pytest.mark.parametrize("terminator", [0x0000, 0xFFFF])
def test_dictionary_terminator_does_not_skip_next_page(terminator):
    first_records = create_dictionary_record(
        ENUM_ON,
        "ON",
    )

    first_records += struct.pack(
        ">HH",
        terminator,
        2,
    )

    first_records += b"\x00A"

    first_records += create_dictionary_record(
        0x1234,
        "IGNORED",
    )

    first = create_page(
        0x0D,
        first_records,
        total_pages=2,
        page_index=0,
    )

    second = create_page(
        0x0D,
        create_dictionary_record(ENUM_OFF, "OFF"),
        total_pages=2,
        page_index=1,
    )

    result = Decoder.decode_dictionary([first, second])

    assert result == create_enum_dictionary()


@pytest.mark.parametrize("terminator", [0x0000, 0xFFFF])
def test_value_terminator_does_not_skip_next_page(terminator):
    definitions = create_definitions()

    first_records = create_value_record(
        FORMAT_TEMPERATURE,
        225,
    )

    first_records += struct.pack(">H", terminator)

    first_records += create_value_record(
        FORMAT_TEMPERATURE,
        999,
    )

    first = create_page(
        0x0C,
        first_records,
        total_pages=2,
        page_index=0,
    )

    second_records = create_value_record(
        FORMAT_TEMPERATURE,
        -73,
    )

    second_records += create_value_record(
        FORMAT_ENUM,
        ENUM_ON,
    )

    second = create_page(
        0x0C,
        second_records,
        total_pages=2,
        page_index=1,
    )

    result = Decoder.decode_values(
        [first, second],
        definitions,
        create_enum_dictionary(),
    )

    assert len(result) == 3
    assert result[0].value == 22.5
    assert result[1].value == -7.3
    assert result[2].value == "ON"


def create_transaction(
    definition_records=None,
    value_records=None,
    dictionary_records=None,
):
    if definition_records is None:
        definition_records = create_definition_record(
            FORMAT_TEMPERATURE,
            "TR",
        )

    if value_records is None:
        value_records = create_value_record(
            FORMAT_TEMPERATURE,
            225,
        )

    if dictionary_records is None:
        dictionary_records = create_dictionary_record(
            ENUM_ON,
            "ON",
        )

    collector = HeatPumpResponseCollector()

    collector.process_page(
        118,
        create_page(
            0x0B,
            definition_records,
            padded=False,
        ),
    )

    collector.process_page(
        119,
        create_page(
            0x0C,
            value_records,
            padded=False,
        ),
    )

    collector.process_page(
        120,
        create_page(
            0x0D,
            dictionary_records,
            padded=False,
        ),
    )

    assert collector.are_responses_complete(
        TRANSACTION_ID,
        (0x0B, 0x0C, 0x0D),
    )

    return collector


def test_complete_transaction_with_truncated_definition():
    collector = create_transaction(
        definition_records=struct.pack(
            ">HH",
            FORMAT_TEMPERATURE,
            225,
        ),
    )

    with pytest.raises(
        HeatPumpSystemStatusError,
        match="Incomplete system status definition",
    ):
        Decoder.decode(collector, TRANSACTION_ID)


def test_complete_transaction_with_truncated_value():
    collector = create_transaction(
        value_records=struct.pack(
            ">H",
            FORMAT_TEMPERATURE,
        ),
    )

    with pytest.raises(
        HeatPumpSystemStatusError,
        match="Incomplete system status value",
    ):
        Decoder.decode(collector, TRANSACTION_ID)


def test_complete_transaction_with_truncated_dictionary():
    collector = create_transaction(
        dictionary_records=struct.pack(
            ">HH",
            ENUM_ON,
            20,
        ) + b"\x00A",
    )

    with pytest.raises(HeatPumpSystemStatusError):
        Decoder.decode(collector, TRANSACTION_ID)


def test_complete_transaction_with_missing_values():
    collector = create_transaction(
        value_records=b"",
    )

    with pytest.raises(
        HeatPumpSystemStatusError,
        match="Received 0 values",
    ):
        Decoder.decode(collector, TRANSACTION_ID)


def test_complete_transaction_with_extra_values():
    collector = create_transaction(
        value_records=(
            create_value_record(FORMAT_TEMPERATURE, 225)
            + create_value_record(FORMAT_TEMPERATURE, 230)
        ),
    )

    with pytest.raises(
        HeatPumpSystemStatusError,
        match="exceeds",
    ):
        Decoder.decode(collector, TRANSACTION_ID)


def test_complete_transaction_with_wrong_value_format():
    collector = create_transaction(
        value_records=create_value_record(
            FORMAT_ENUM,
            ENUM_ON,
        ),
    )

    with pytest.raises(
        HeatPumpSystemStatusError,
        match="Invalid format",
    ):
        Decoder.decode(collector, TRANSACTION_ID)


def test_complete_transaction_with_invalid_definition_utf16():
    collector = create_transaction(
        definition_records=struct.pack(
            ">HHH",
            FORMAT_TEMPERATURE,
            0,
            2,
        ) + b"\xD8\x00",
    )

    with pytest.raises(
        HeatPumpSystemStatusError,
        match="Invalid UTF-16",
    ):
        Decoder.decode(collector, TRANSACTION_ID)


def test_complete_transaction_with_invalid_dictionary_utf16():
    collector = create_transaction(
        dictionary_records=struct.pack(
            ">HH",
            ENUM_ON,
            2,
        ) + b"\xD8\x00",
    )

    with pytest.raises(
        HeatPumpSystemStatusError,
        match="Invalid UTF-16",
    ):
        Decoder.decode(collector, TRANSACTION_ID)


def test_decoder_recovers_after_repeated_invalid_transactions():
    invalid = create_transaction(
        value_records=struct.pack(
            ">H",
            FORMAT_TEMPERATURE,
        ),
    )

    valid = create_transaction()

    for _ in range(100):
        with pytest.raises(HeatPumpSystemStatusError):
            Decoder.decode(invalid, TRANSACTION_ID)

        result = Decoder.decode(valid, TRANSACTION_ID)

        assert len(result) == 1
        assert result[0].name == "TR"
        assert result[0].raw_value == 225
        assert result[0].value == 22.5
        assert result[0].unit == "°C"
