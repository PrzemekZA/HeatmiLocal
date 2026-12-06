
"""Robustness tests for Heatmi configuration decoding."""

import struct

import pytest

from custom_components.heatmi_local.heatmi.collector import (
    HeatPumpResponseCollector,
)
from custom_components.heatmi_local.heatmi.decoders.configuration import (
    HeatPumpConfigurationError,
)

from tests.test_configuration import (
    Decoder,
    TRANSACTION_ID,
    create_page,
    create_name_record,
    create_group_flag_record,
    create_enum_record,
    create_value_record,
    create_parameter_definitions,
)


@pytest.mark.parametrize("response_type", [0x01, 0x04])
@pytest.mark.parametrize("record", [
    b"\x01\x9B",
    b"\x01\x9B\x00",
    b"\x01\x9B\x00\x04\x00",
    b"\x01\x9B\x00\x04\x00\x41",
    b"\x01\x9B\x00\x04\x00\x41\x00",
])
def test_truncated_named_records(response_type, record):
    page = create_page(
        response_type,
        record,
        padded=False,
    )

    with pytest.raises(HeatPumpConfigurationError):
        if response_type == 0x01:
            Decoder.decode_group_names([page])
        else:
            Decoder.decode_parameter_names([page], 0)


@pytest.mark.parametrize("response_type", [0x01, 0x04])
@pytest.mark.parametrize("invalid_length", [0, 1, 3, 5, 65535])
def test_invalid_named_record_lengths(response_type, invalid_length):
    record = struct.pack(">HH", 0x019B, invalid_length)

    record += "AB".encode("utf-16-be")

    page = create_page(
        response_type,
        record,
        padded=False,
    )

    with pytest.raises(HeatPumpConfigurationError):
        if response_type == 0x01:
            Decoder.decode_group_names([page])
        else:
            Decoder.decode_parameter_names([page], 0)


@pytest.mark.parametrize("length", range(2, 10))
def test_truncated_parameter_value_at_every_boundary(length):
    definitions = create_parameter_definitions()

    record = create_value_record(
        definitions[0].id,
        0x0101,
        225,
        350,
        100,
    )

    page = create_page(
        0x05,
        record[:length],
        count=2,
        padded=False,
    )

    with pytest.raises(
        HeatPumpConfigurationError,
        match="Incomplete parameter value",
    ):
        Decoder.decode_parameter_values(
            [page],
            0,
            definitions,
        )


@pytest.mark.parametrize("length", [2, 3])
def test_truncated_group_flag_record(length):
    groups = Decoder.decode_group_names([
        create_page(
            0x01,
            create_name_record(0x018C, "User parameters"),
        )
    ])

    record = create_group_flag_record(0x018C, 0)

    page = create_page(
        0x02,
        record[:length],
        padded=False,
    )

    with pytest.raises(
        HeatPumpConfigurationError,
        match="Incomplete group flags",
    ):
        Decoder.decode_group_flags([page], groups)


@pytest.mark.parametrize("length", range(2, 8))
def test_truncated_enum_record(length):
    record = create_enum_record(0x0301, 0x23, "AB")

    page = create_page(
        0x03,
        record[:length],
        padded=False,
    )

    with pytest.raises(HeatPumpConfigurationError):
        Decoder.decode_enum_dictionary([page])


@pytest.mark.parametrize("response_type", [0x01, 0x04])
def test_duplicate_named_record_across_pages(response_type):
    first = create_page(
        response_type,
        create_name_record(0x019B, "First name"),
        total_pages=2,
        page_index=0,
        count=2,
    )

    second = create_page(
        response_type,
        create_name_record(0x019B, "Second name"),
        total_pages=2,
        page_index=1,
        count=2,
    )

    with pytest.raises(
        HeatPumpConfigurationError,
        match="Duplicate",
    ):
        if response_type == 0x01:
            Decoder.decode_group_names([first, second])
        else:
            Decoder.decode_parameter_names([first, second], 0)


def test_duplicate_group_flags_across_pages():
    groups = Decoder.decode_group_names([
        create_page(
            0x01,
            create_name_record(0x018C, "First group")
            + create_name_record(0x018D, "Second group"),
        )
    ])

    first = create_page(
        0x02,
        create_group_flag_record(0x018C, 0),
        total_pages=2,
        page_index=0,
    )

    second = create_page(
        0x02,
        create_group_flag_record(0x018C, 1),
        total_pages=2,
        page_index=1,
    )

    with pytest.raises(
        HeatPumpConfigurationError,
        match="Duplicate group flags",
    ):
        Decoder.decode_group_flags(
            [first, second],
            groups,
        )


def test_duplicate_parameter_values_across_pages():
    definitions = create_parameter_definitions()

    first = create_page(
        0x05,
        create_value_record(
            definitions[0].id,
            0x0101,
            225,
            350,
            100,
        ),
        total_pages=2,
        page_index=0,
        count=2,
    )

    second = create_page(
        0x05,
        create_value_record(
            definitions[0].id,
            0x0101,
            250,
            350,
            100,
        ),
        total_pages=2,
        page_index=1,
        count=2,
    )

    with pytest.raises(
        HeatPumpConfigurationError,
        match="Duplicate parameter value",
    ):
        Decoder.decode_parameter_values(
            [first, second],
            0,
            definitions,
        )


@pytest.mark.parametrize("response_type", [0x01, 0x04])
@pytest.mark.parametrize("terminator", [0x0000, 0xFFFF])
def test_named_records_ignore_data_after_terminator(
    response_type,
    terminator,
):
    record = create_name_record(0x019B, "Temperature")

    record += struct.pack(">H", terminator)

    record += create_name_record(0x01B5, "Ignored record")

    page = create_page(
        response_type,
        record,
        padded=False,
    )

    if response_type == 0x01:
        result = Decoder.decode_group_names([page])
    else:
        result = Decoder.decode_parameter_names([page], 0)

    assert len(result) == 1
    assert result[0].id == 0x019B
    assert result[0].name == "Temperature"


@pytest.mark.parametrize("terminator", [0x0000, 0xFFFF])
def test_enum_records_ignore_data_after_terminator(terminator):
    records = create_enum_record(0x0300, 0x23, "OFF")

    records += struct.pack(">H", terminator)

    records += create_enum_record(0x0301, 0x23, "Ignored")

    page = create_page(
        0x03,
        records,
        padded=False,
    )

    result = Decoder.decode_enum_dictionary([page])

    assert len(result[0x23]) == 1
    assert result[0x23][0].id == 0x0300
    assert result[0x23][0].name == "OFF"


@pytest.mark.parametrize("terminator", [0x0000, 0xFFFF])
def test_parameter_values_ignore_data_after_terminator(terminator):
    definitions = create_parameter_definitions()

    records = create_value_record(
        definitions[0].id,
        0x0101,
        225,
        350,
        100,
    )

    records += create_value_record(
        definitions[1].id,
        0x0101,
        2,
        10,
        0,
    )

    records += struct.pack(">H", terminator)

    records += create_value_record(
        0x1234,
        0x0101,
        999,
        999,
        0,
    )

    page = create_page(
        0x05,
        records,
        count=2,
        padded=False,
    )

    result = Decoder.decode_parameter_values(
        [page],
        0,
        definitions,
    )

    assert len(result) == 2
    assert result[0].raw_value == 225
    assert result[1].raw_value == 2


@pytest.mark.parametrize("response_type", [0x01, 0x04])
def test_invalid_utf16_on_second_page(response_type):
    first = create_page(
        response_type,
        create_name_record(0x019B, "Valid name"),
        total_pages=2,
        page_index=0,
        count=2,
    )

    invalid_record = struct.pack(
        ">HH",
        0x01B5,
        2,
    ) + b"\xD8\x00"

    second = create_page(
        response_type,
        invalid_record,
        total_pages=2,
        page_index=1,
        count=2,
        padded=False,
    )

    with pytest.raises(
        HeatPumpConfigurationError,
        match="Invalid UTF-16",
    ):
        if response_type == 0x01:
            Decoder.decode_group_names([first, second])
        else:
            Decoder.decode_parameter_names([first, second], 0)


def test_wrong_group_index_on_second_names_page():
    first = create_page(
        0x04,
        create_name_record(0x019B, "Temperature"),
        total_pages=2,
        page_index=0,
        group_index=0,
        count=2,
    )

    second = create_page(
        0x04,
        create_name_record(0x01B5, "Heating curve"),
        total_pages=2,
        page_index=1,
        group_index=1,
        count=2,
    )

    with pytest.raises(
        HeatPumpConfigurationError,
        match="Invalid parameter group index",
    ):
        Decoder.decode_parameter_names([first, second], 0)


def test_wrong_group_index_on_second_values_page():
    definitions = create_parameter_definitions()

    first = create_page(
        0x05,
        create_value_record(
            definitions[0].id,
            0x0101,
            225,
            350,
            100,
        ),
        total_pages=2,
        page_index=0,
        group_index=0,
        count=2,
    )

    second = create_page(
        0x05,
        create_value_record(
            definitions[1].id,
            0x0101,
            2,
            10,
            0,
        ),
        total_pages=2,
        page_index=1,
        group_index=1,
        count=2,
    )

    with pytest.raises(
        HeatPumpConfigurationError,
        match="Invalid parameter group index",
    ):
        Decoder.decode_parameter_values(
            [first, second],
            0,
            definitions,
        )


def test_complete_transaction_with_truncated_value_record():
    collector = HeatPumpResponseCollector()

    names = (
        create_name_record(0x019B, "Temperature")
        + create_name_record(0x01B5, "Heating curve")
    )

    values = create_value_record(
        0x019B,
        0x0101,
        225,
        350,
        100,
    )

    values += create_value_record(
        0x01B5,
        0x0101,
        2,
        10,
        0,
    )[:6]

    collector.process_page(
        118,
        create_page(
            0x04,
            names,
            count=2,
        ),
    )

    collector.process_page(
        118,
        create_page(
            0x05,
            values,
            count=2,
            padded=False,
        ),
    )

    assert collector.are_responses_complete(
        TRANSACTION_ID,
        (0x04, 0x05),
    )

    with pytest.raises(
        HeatPumpConfigurationError,
        match="Incomplete parameter value",
    ):
        Decoder.decode_parameter_group(
            collector,
            TRANSACTION_ID,
            0,
        )


def test_complete_transaction_with_missing_parameter_record():
    collector = HeatPumpResponseCollector()

    names = (
        create_name_record(0x019B, "Temperature")
        + create_name_record(0x01B5, "Heating curve")
    )

    values = create_value_record(
        0x019B,
        0x0101,
        225,
        350,
        100,
    )

    collector.process_page(
        118,
        create_page(
            0x04,
            names,
            count=2,
        ),
    )

    collector.process_page(
        118,
        create_page(
            0x05,
            values,
            count=2,
        ),
    )

    assert collector.are_responses_complete(
        TRANSACTION_ID,
        (0x04, 0x05),
    )

    with pytest.raises(
        HeatPumpConfigurationError,
        match="Incomplete parameter values",
    ):
        Decoder.decode_parameter_group(
            collector,
            TRANSACTION_ID,
            0,
        )


def test_decoder_recovers_after_invalid_transaction():
    invalid_page = create_page(
        0x04,
        b"\x01\x9B\x00\x04\x00",
        padded=False,
    )

    valid_page = create_page(
        0x04,
        create_name_record(0x019B, "Temperature"),
        count=1,
    )

    for _ in range(100):
        with pytest.raises(HeatPumpConfigurationError):
            Decoder.decode_parameter_names([invalid_page], 0)

        result = Decoder.decode_parameter_names([valid_page], 0)

        assert len(result) == 1
        assert result[0].id == 0x019B
        assert result[0].name == "Temperature"
