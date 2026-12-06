
"""Robustness tests for Heatmi module status decoding."""

import struct

import pytest

from custom_components.heatmi_local.heatmi.collector import (
    HeatPumpResponseCollector,
)
from custom_components.heatmi_local.heatmi.decoders.module_status import (
    HeatmiModuleStatusDictionary,
    HeatPumpModuleStatusDecoder as Decoder,
    HeatPumpModuleStatusError,
)

from tests.test_module_status import (
    TRANSACTION_ID,
    create_definition_record,
    create_definitions,
    create_page,
    create_value_record,
)


@pytest.mark.parametrize("length", range(2, 8))
def test_truncated_definition_at_every_boundary(length):
    record = create_definition_record(0x0145, "AB")

    page = create_page(
        0x06,
        record[:length],
        padded=False,
    )

    with pytest.raises(HeatPumpModuleStatusError):
        Decoder.decode_definitions([page])


@pytest.mark.parametrize("length", range(2, 8))
def test_truncated_value_at_every_boundary(length):
    record = create_value_record(
        0x0145,
        flags=0x1234,
        precision=1,
        unit_code=0x01,
        raw_value=225,
    )

    page = create_page(
        0x07,
        record[:length],
        padded=False,
    )

    with pytest.raises(
        HeatPumpModuleStatusError,
        match="Incomplete module parameter value",
    ):
        Decoder.decode_values(
            [page],
            create_definitions(),
        )


@pytest.mark.parametrize("length", [0, 1, 3, 5, 65535])
def test_invalid_definition_name_lengths(length):
    record = struct.pack(">HH", 0x0145, length)
    record += "AB".encode("utf-16-be")

    page = create_page(
        0x06,
        record,
        padded=False,
    )

    with pytest.raises(
        HeatPumpModuleStatusError,
        match="Invalid module parameter definition",
    ):
        Decoder.decode_definitions([page])


@pytest.mark.parametrize("invalid_text", [
    b"\xD8\x00",
    b"\xDC\x00",
    b"\xD8\x00\x00A",
])
def test_invalid_definition_utf16_on_second_page(invalid_text):
    first = create_page(
        0x06,
        create_definition_record(0x0145, "Parameter A"),
        total_pages=2,
        page_index=0,
    )

    record = struct.pack(
        ">HH",
        0x0146,
        len(invalid_text),
    ) + invalid_text

    second = create_page(
        0x06,
        record,
        total_pages=2,
        page_index=1,
        padded=False,
    )

    with pytest.raises(
        HeatPumpModuleStatusError,
        match="Invalid UTF-16",
    ):
        Decoder.decode_definitions([first, second])


@pytest.mark.parametrize("length", range(2, 8))
def test_truncated_value_on_second_page(length):
    first = create_page(
        0x07,
        create_value_record(0x0145, 0, 1, 0x01, 225),
        total_pages=2,
        page_index=0,
    )

    record = create_value_record(
        0x0146,
        flags=0x1234,
        precision=2,
        unit_code=0x05,
        raw_value=235,
    )

    second = create_page(
        0x07,
        record[:length],
        total_pages=2,
        page_index=1,
        padded=False,
    )

    with pytest.raises(
        HeatPumpModuleStatusError,
        match="Incomplete module parameter value",
    ):
        Decoder.decode_values(
            [first, second],
            create_definitions(),
        )


@pytest.mark.parametrize("precision", [7, 8, 127, 255])
def test_invalid_precision_on_second_page(precision):
    first = create_page(
        0x07,
        create_value_record(0x0145, 0, 1, 0x01, 225),
        total_pages=2,
        page_index=0,
    )

    second = create_page(
        0x07,
        create_value_record(
            0x0146,
            precision=precision,
            raw_value=100,
        ),
        total_pages=2,
        page_index=1,
    )

    with pytest.raises(
        HeatPumpModuleStatusError,
        match="Invalid precision",
    ):
        Decoder.decode_values(
            [first, second],
            create_definitions(),
        )


@pytest.mark.parametrize("terminator", [0x0000, 0xFFFF])
def test_definition_terminator_does_not_skip_next_page(terminator):
    records = create_definition_record(
        0x0145,
        "Parameter A",
    )

    records += struct.pack(">H", terminator)

    records += create_definition_record(
        0x1234,
        "Ignored parameter",
    )

    first = create_page(
        0x06,
        records,
        total_pages=2,
        page_index=0,
    )

    second = create_page(
        0x06,
        create_definition_record(0x0146, "Parameter B"),
        total_pages=2,
        page_index=1,
    )

    result = Decoder.decode_definitions([first, second])

    assert result == {
        0x0145: "Parameter A",
        0x0146: "Parameter B",
    }


@pytest.mark.parametrize("terminator", [0x0000, 0xFFFF])
def test_value_terminator_does_not_skip_next_page(terminator):
    records = create_value_record(
        0x0145,
        raw_value=100,
    )

    records += struct.pack(">H", terminator)

    records += create_value_record(
        0x1234,
        raw_value=999,
    )

    first = create_page(
        0x07,
        records,
        total_pages=2,
        page_index=0,
    )

    second = create_page(
        0x07,
        create_value_record(0x0146, raw_value=200),
        total_pages=2,
        page_index=1,
    )

    result = Decoder.decode_values(
        [first, second],
        create_definitions(),
    )

    assert [item.id for item in result] == [
        0x0145,
        0x0146,
    ]

    assert [item.raw_value for item in result] == [
        100,
        200,
    ]


@pytest.mark.parametrize("padded", [False, True])
def test_definition_padding_does_not_change_result(padded):
    records = (
        create_definition_record(0x0145, "Parameter A")
        + create_definition_record(0x0146, "Parameter B")
    )

    result = Decoder.decode_definitions([
        create_page(
            0x06,
            records,
            padded=padded,
        )
    ])

    assert result == {
        0x0145: "Parameter A",
        0x0146: "Parameter B",
    }


@pytest.mark.parametrize("padded", [False, True])
def test_value_padding_does_not_change_result(padded):
    records = (
        create_value_record(0x0145, 0, 1, 0x01, 225)
        + create_value_record(0x0146, 0, 2, 0x05, 235)
    )

    result = Decoder.decode_values(
        [
            create_page(
                0x07,
                records,
                padded=padded,
            )
        ],
        create_definitions(),
    )

    assert len(result) == 2

    assert result[0].id == 0x0145
    assert result[0].numeric_value == 22.5

    assert result[1].id == 0x0146
    assert result[1].numeric_value == 2.35


def create_transaction(
    definition_records=None,
    value_records=None,
):
    if definition_records is None:
        definition_records = (
            create_definition_record(0x0145, "Parameter A")
            + create_definition_record(0x0146, "Parameter B")
        )

    if value_records is None:
        value_records = (
            create_value_record(0x0145, 0, 1, 0x01, 225)
            + create_value_record(0x0146, 0, 2, 0x05, 235)
        )

    collector = HeatPumpResponseCollector()

    collector.process_page(
        118,
        create_page(
            0x06,
            definition_records,
            padded=False,
        ),
    )

    collector.process_page(
        119,
        create_page(
            0x07,
            value_records,
            padded=False,
        ),
    )

    assert collector.are_responses_complete(
        TRANSACTION_ID,
        (0x06, 0x07),
    )

    return collector


def decode_transaction(collector, values_only):
    if values_only:
        dictionary = HeatmiModuleStatusDictionary(
            create_definitions()
        )

        return Decoder.decode_values_only(
            collector,
            TRANSACTION_ID,
            dictionary,
        )

    return Decoder.decode(
        collector,
        TRANSACTION_ID,
    )


def test_complete_transaction_with_truncated_definition():
    collector = create_transaction(
        definition_records=struct.pack(">H", 0x0145),
    )

    with pytest.raises(
        HeatPumpModuleStatusError,
        match="Incomplete module parameter definition",
    ):
        Decoder.decode(
            collector,
            TRANSACTION_ID,
        )


def test_complete_transaction_with_invalid_definition_length():
    collector = create_transaction(
        definition_records=struct.pack(
            ">HH",
            0x0145,
            65535,
        ) + b"\x00A",
    )

    with pytest.raises(
        HeatPumpModuleStatusError,
        match="Invalid module parameter definition",
    ):
        Decoder.decode(
            collector,
            TRANSACTION_ID,
        )


def test_complete_transaction_with_invalid_definition_utf16():
    collector = create_transaction(
        definition_records=struct.pack(
            ">HH",
            0x0145,
            2,
        ) + b"\xD8\x00",
    )

    with pytest.raises(
        HeatPumpModuleStatusError,
        match="Invalid UTF-16",
    ):
        Decoder.decode(
            collector,
            TRANSACTION_ID,
        )


@pytest.mark.parametrize("values_only", [False, True])
def test_complete_transaction_with_truncated_value(values_only):
    records = create_value_record(
        0x0145,
        raw_value=100,
    )

    records += create_value_record(
        0x0146,
        raw_value=200,
    )[:6]

    collector = create_transaction(
        value_records=records,
    )

    with pytest.raises(
        HeatPumpModuleStatusError,
        match="Incomplete module parameter value",
    ):
        decode_transaction(
            collector,
            values_only,
        )


@pytest.mark.parametrize("values_only", [False, True])
def test_complete_transaction_with_invalid_precision(values_only):
    records = create_value_record(
        0x0145,
        raw_value=100,
    )

    records += create_value_record(
        0x0146,
        precision=255,
        raw_value=200,
    )

    collector = create_transaction(
        value_records=records,
    )

    with pytest.raises(
        HeatPumpModuleStatusError,
        match="Invalid precision",
    ):
        decode_transaction(
            collector,
            values_only,
        )


@pytest.mark.parametrize("values_only", [False, True])
def test_complete_transaction_accepts_partial_parameter_list(values_only):
    collector = create_transaction(
        value_records=create_value_record(
            0x0145,
            raw_value=100,
        ),
    )

    result = decode_transaction(
        collector,
        values_only,
    )

    assert len(result) == 1
    assert result[0].id == 0x0145
    assert result[0].raw_value == 100


def test_unknown_parameter_allowed_in_full_transaction():
    collector = create_transaction(
        value_records=create_value_record(
            0x1234,
            raw_value=100,
        ),
    )

    result = Decoder.decode(
        collector,
        TRANSACTION_ID,
    )

    assert len(result) == 1
    assert result[0].id == 0x1234
    assert result[0].name == "Unknown parameter 0x1234"
    assert result[0].raw_value == 100


def test_unknown_parameter_rejected_in_cached_transaction():
    collector = create_transaction(
        value_records=create_value_record(
            0x1234,
            raw_value=100,
        ),
    )

    dictionary = HeatmiModuleStatusDictionary(
        create_definitions()
    )

    with pytest.raises(
        HeatPumpModuleStatusError,
        match="Missing definition",
    ):
        Decoder.decode_values_only(
            collector,
            TRANSACTION_ID,
            dictionary,
        )


def test_invalid_transaction_does_not_modify_cached_dictionary():
    definitions = create_definitions()

    dictionary = HeatmiModuleStatusDictionary(
        definitions
    )

    records = create_value_record(
        0x0145,
        raw_value=100,
    )

    records += create_value_record(
        0x0146,
        precision=255,
        raw_value=200,
    )

    collector = create_transaction(
        value_records=records,
    )

    with pytest.raises(HeatPumpModuleStatusError):
        Decoder.decode_values_only(
            collector,
            TRANSACTION_ID,
            dictionary,
        )

    assert dictionary.definitions == definitions
    assert dictionary.definitions == create_definitions()
    assert dictionary.is_complete


@pytest.mark.parametrize("values_only", [False, True])
def test_decoder_recovers_after_repeated_invalid_transactions(values_only):
    invalid = create_transaction(
        value_records=struct.pack(">H", 0x0145),
    )

    valid = create_transaction()

    for _ in range(100):
        with pytest.raises(HeatPumpModuleStatusError):
            decode_transaction(
                invalid,
                values_only,
            )

        result = decode_transaction(
            valid,
            values_only,
        )

        assert len(result) == 2

        assert result[0].id == 0x0145
        assert result[0].numeric_value == 22.5
        assert result[0].unit == "°C"

        assert result[1].id == 0x0146
        assert result[1].numeric_value == 2.35
        assert result[1].unit == "bar"
