
"""Tests for the Heatmi configuration decoder."""

import struct
from dataclasses import FrozenInstanceError, replace

import pytest

from custom_components.heatmi_local.heatmi.collector import (
    HeatPumpResponseCollector,
)
from custom_components.heatmi_local.heatmi.decoders.configuration import (
    HeatmiConfigurationDictionary,
    HeatPumpConfiguration,
    HeatPumpConfigurationDecoder,
    HeatPumpConfigurationError,
    HeatPumpConfigurationParameter,
    HeatPumpEnumItem,
    HeatPumpParameterGroup,
    to_signed_int16,
)


TRANSACTION_ID = 0x01AABBCC

Decoder = HeatPumpConfigurationDecoder


def create_page(
    response_type,
    records=b"",
    total_pages=1,
    page_index=0,
    group_index=0,
    count=0,
    padded=True,
    transaction_id=TRANSACTION_ID,
):

    header = struct.pack(
        ">IBBB",
        transaction_id,
        total_pages,
        page_index,
        response_type,
    )

    if response_type in (0x01, 0x02):
        header += bytes([count])

    elif response_type == 0x03:
        header += struct.pack(">H", count)

    else:
        header += bytes([group_index, count])

    data = header + records

    return data.ljust(244, b"\x00") if padded else data


def create_name_record(item_id, name):

    text = name.encode("utf-16-be")

    return struct.pack(">HH", item_id, len(text)) + text


def create_group_flag_record(group_id, flags):

    return struct.pack(">HH", group_id, flags)


def create_enum_record(item_id, dictionary_id, name):

    text = name.encode("utf-16-be")

    return struct.pack(
        ">HBB", item_id, len(text), dictionary_id
    ) + text


def create_value_record(
    parameter_id,
    parameter_format,
    raw_value,
    raw_max_value,
    raw_min_value,
):

    return struct.pack(
        ">HHHHH",
        parameter_id,
        parameter_format,
        raw_value & 0xFFFF,
        raw_max_value & 0xFFFF,
        raw_min_value & 0xFFFF,
    )


def create_parameter(**kwargs):

    defaults = {
        "group_index": 0,
        "index": 0,
        "id": 0x019B,
        "name": "Test parameter",
        "format": 0x0101,
        "raw_value": 225,
        "raw_min_value": 100,
        "raw_max_value": 350,
    }

    defaults.update(kwargs)

    return HeatPumpConfigurationParameter(**defaults)


def create_configuration():

    return HeatPumpConfiguration(
        groups=[
            HeatPumpParameterGroup(
                index=0,
                id=0x018C,
                name="User parameters",
                flags=0,
            )
        ],
        enum_dictionaries={
            0x23: [
                HeatPumpEnumItem(
                    id=0x0300,
                    dictionary_id=0x23,
                    index=0,
                    name="OFF",
                ),
                HeatPumpEnumItem(
                    id=0x0301,
                    dictionary_id=0x23,
                    index=1,
                    name="CURVE#1.L",
                ),
                HeatPumpEnumItem(
                    id=0x0302,
                    dictionary_id=0x23,
                    index=2,
                    name="CURVE#2.L",
                ),
            ]
        },
    )


def create_parameter_definitions():

    return [
        HeatPumpConfigurationParameter(
            group_index=0,
            index=0,
            id=0x019B,
            name="Temperature",
        ),
        HeatPumpConfigurationParameter(
            group_index=0,
            index=1,
            id=0x01B5,
            name="A_ZONE_HEAT_CURVE",
        ),
    ]


def create_configuration_collector():

    collector = HeatPumpResponseCollector()

    collector.process_page(
        118,
        create_page(
            0x01,
            create_name_record(0x018C, "User parameters"),
            count=1,
        ),
    )

    collector.process_page(
        119,
        create_page(
            0x02,
            create_group_flag_record(0x018C, 0x0100),
            count=1,
        ),
    )

    enum_records = (
        create_enum_record(0x0300, 0x23, "OFF")
        + create_enum_record(0x0301, 0x23, "CURVE#1.L")
        + create_enum_record(0x0302, 0x23, "CURVE#2.L")
    )

    collector.process_page(
        120,
        create_page(0x03, enum_records, count=3),
    )

    return collector


def create_parameter_collector():

    collector = HeatPumpResponseCollector()

    name_records = (
        create_name_record(0x019B, "Temperature")
        + create_name_record(0x01B5, "A_ZONE_HEAT_CURVE")
    )

    value_records = (
        create_value_record(0x019B, 0x0101, 225, 350, 100)
        + create_value_record(0x01B5, 0x0043, 2, 2, 0)
    )

    collector.process_page(
        118,
        create_page(0x04, name_records, count=2),
    )

    collector.process_page(
        119,
        create_page(0x05, value_records, count=2),
    )

    return collector


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (0, 0),
        (1, 1),
        (32767, 32767),
        (32768, -32768),
        (65535, -1),
        (65463, -73),
    ],
)
def test_signed_int16(raw, expected):

    assert to_signed_int16(raw) == expected


def test_parameter_group_properties():

    group = HeatPumpParameterGroup(
        index=2,
        id=0x018E,
        name="Group",
        flags=0x1234,
    )

    assert group.number == 3
    assert group.id_hex == "018E"
    assert group.flags_hex == "1234"


def test_enum_item_properties():

    item = HeatPumpEnumItem(
        id=0x0300,
        dictionary_id=0x23,
        index=0,
        name="OFF",
    )

    assert item.id_hex == "0300"
    assert item.dictionary_id_hex == "23"


def test_parameter_properties():

    parameter = create_parameter()

    assert parameter.data_type == 0x01
    assert parameter.flags == 0x0100
    assert parameter.precision == 1
    assert parameter.scale == 10

    assert parameter.number == 1
    assert parameter.group_number == 1

    assert parameter.id_hex == "019B"
    assert parameter.format_hex == "0101"
    assert parameter.flags_hex == "0100"
    assert parameter.data_type_hex == "01"
    assert parameter.raw_value_hex == "00E1"

    assert not parameter.is_enum
    assert parameter.enum_dictionary_id == -1


@pytest.mark.parametrize(
    ("parameter_format", "read_only", "visible", "precision"),
    [
        (0x0001, False, True, 0),
        (0x0101, False, True, 1),
        (0x0401, False, False, 0),
        (0x0801, True, True, 0),
        (0x0D01, True, False, 1),
    ],
)
def test_parameter_flags(
    parameter_format, read_only, visible, precision
):

    parameter = create_parameter(format=parameter_format)

    assert parameter.is_read_only is read_only
    assert parameter.is_visible is visible
    assert parameter.precision == precision


def test_parameter_is_immutable():

    parameter = create_parameter()

    with pytest.raises(FrozenInstanceError):
        parameter.raw_value = 100


def test_configuration_is_loaded():

    configuration = create_configuration()

    assert configuration.is_loaded
    assert configuration.enum_item_count == 3


def test_empty_configuration():

    configuration = HeatPumpConfiguration()

    assert not configuration.is_loaded
    assert configuration.enum_item_count == 0


@pytest.mark.parametrize(
    ("index", "expected"),
    [
        (0, "OFF"),
        (1, "CURVE#1.L"),
        (2, "CURVE#2.L"),
        (-1, None),
        (3, None),
        (0x0301, None),
    ],
)
def test_get_enum_name(index, expected):

    configuration = create_configuration()

    assert configuration.get_enum_name(0x23, index) == expected


def test_missing_enum_dictionary():

    configuration = create_configuration()

    assert configuration.get_enum_name(0xFF, 0) is None
    assert configuration.get_enum_items(0xFF) == ()


def test_get_enum_items():

    configuration = create_configuration()

    items = configuration.get_enum_items(0x23)

    assert isinstance(items, tuple)
    assert len(items) == 3
    assert items[1].name == "CURVE#1.L"


def test_decode_group_names():

    records = (
        create_name_record(0x018C, "Parametry użytkownika")
        + create_name_record(0x018D, "Group B")
    )

    result = Decoder.decode_group_names(
        [create_page(0x01, records, count=2)]
    )

    assert len(result) == 2
    assert result[0].name == "Parametry użytkownika"
    assert result[1].index == 1
    assert result[1].id == 0x018D


def test_group_names_multiple_pages():

    first = create_page(
        0x01,
        create_name_record(0x018C, "Group A"),
        total_pages=2,
        page_index=0,
        count=2,
    )

    second = create_page(
        0x01,
        create_name_record(0x018D, "Group B"),
        total_pages=2,
        page_index=1,
        count=2,
    )

    result = Decoder.decode_group_names([second, first])

    assert [group.id for group in result] == [
        0x018C, 0x018D
    ]


@pytest.mark.parametrize("terminator", [0, 0xFFFF])
def test_group_name_terminator(terminator):

    records = (
        create_name_record(0x018C, "Group A")
        + struct.pack(">H", terminator)
        + create_name_record(0x018D, "Group B")
    )

    result = Decoder.decode_group_names(
        [create_page(0x01, records)]
    )

    assert len(result) == 1


@pytest.mark.parametrize("length", [0, 1, 3])
def test_group_invalid_name_length(length):

    records = struct.pack(">HH", 0x018C, length)

    with pytest.raises(HeatPumpConfigurationError):
        Decoder.decode_group_names(
            [create_page(0x01, records)]
        )


def test_group_truncated_name():

    records = struct.pack(">HH", 0x018C, 20) + b"\x00A"

    with pytest.raises(HeatPumpConfigurationError):
        Decoder.decode_group_names(
            [create_page(0x01, records, padded=False)]
        )


def test_group_invalid_utf16():

    records = struct.pack(">HH", 0x018C, 2) + b"\xD8\x00"

    with pytest.raises(HeatPumpConfigurationError):
        Decoder.decode_group_names(
            [create_page(0x01, records)]
        )


def test_duplicate_group_id():

    records = (
        create_name_record(0x018C, "Group A")
        + create_name_record(0x018C, "Group B")
    )

    with pytest.raises(
        HeatPumpConfigurationError, match="Duplicate"
    ):
        Decoder.decode_group_names(
            [create_page(0x01, records)]
        )


def test_decode_group_flags():

    groups = [
        HeatPumpParameterGroup(0, 0x018C, "Group A"),
        HeatPumpParameterGroup(1, 0x018D, "Group B"),
    ]

    records = (
        create_group_flag_record(0x018D, 0x1234)
        + create_group_flag_record(0x018C, 0x0001)
    )

    result = Decoder.decode_group_flags(
        [create_page(0x02, records)],
        groups,
    )

    assert result[0].flags == 0x0001
    assert result[1].flags == 0x1234

    assert groups[0].flags == 0
    assert groups[1].flags == 0


def test_unknown_group_flags():

    groups = [
        HeatPumpParameterGroup(0, 0x018C, "Group A")
    ]

    records = create_group_flag_record(0x018D, 0)

    with pytest.raises(
        HeatPumpConfigurationError, match="Unknown"
    ):
        Decoder.decode_group_flags(
            [create_page(0x02, records)],
            groups,
        )


def test_missing_group_flags():

    groups = [
        HeatPumpParameterGroup(0, 0x018C, "Group A")
    ]

    with pytest.raises(
        HeatPumpConfigurationError, match="Incomplete"
    ):
        Decoder.decode_group_flags(
            [create_page(0x02)],
            groups,
        )


def test_duplicate_group_flags():

    groups = [
        HeatPumpParameterGroup(0, 0x018C, "Group A")
    ]

    records = (
        create_group_flag_record(0x018C, 1)
        + create_group_flag_record(0x018C, 2)
    )

    with pytest.raises(
        HeatPumpConfigurationError, match="Duplicate"
    ):
        Decoder.decode_group_flags(
            [create_page(0x02, records)],
            groups,
        )


def test_decode_groups():

    collector = create_configuration_collector()

    result = Decoder.decode_groups(
        collector, TRANSACTION_ID
    )

    assert len(result) == 1
    assert result[0].id == 0x018C
    assert result[0].flags == 0x0100


def test_incomplete_groups():

    collector = HeatPumpResponseCollector()

    with pytest.raises(HeatPumpConfigurationError):
        Decoder.decode_groups(
            collector, TRANSACTION_ID
        )


def test_decode_enum_dictionary():

    records = (
        create_enum_record(0x0300, 0x23, "OFF")
        + create_enum_record(0x0301, 0x23, "CURVE#1.L")
        + create_enum_record(0x0302, 0x24, "ON")
    )

    result = Decoder.decode_enum_dictionary(
        [create_page(0x03, records, count=3)]
    )

    assert len(result) == 2
    assert len(result[0x23]) == 2
    assert len(result[0x24]) == 1

    assert result[0x23][1].index == 1
    assert result[0x24][0].index == 0


def test_enum_multiple_pages():

    first = create_page(
        0x03,
        create_enum_record(0x0300, 0x23, "OFF"),
        total_pages=2,
        page_index=0,
        count=2,
    )

    second = create_page(
        0x03,
        create_enum_record(0x0301, 0x23, "ON"),
        total_pages=2,
        page_index=1,
        count=2,
    )

    result = Decoder.decode_enum_dictionary([second, first])

    assert [item.name for item in result[0x23]] == [
        "OFF", "ON"
    ]


def test_enum_order_is_not_sorted_by_id():

    records = (
        create_enum_record(0x0305, 0x23, "First")
        + create_enum_record(0x0301, 0x23, "Second")
    )

    result = Decoder.decode_enum_dictionary(
        [create_page(0x03, records)]
    )

    assert result[0x23][0].id == 0x0305
    assert result[0x23][1].id == 0x0301


@pytest.mark.parametrize("terminator", [0, 0xFFFF])
def test_enum_terminator(terminator):

    records = (
        create_enum_record(0x0300, 0x23, "OFF")
        + struct.pack(">H", terminator)
        + create_enum_record(0x0301, 0x23, "ON")
    )

    result = Decoder.decode_enum_dictionary(
        [create_page(0x03, records)]
    )

    assert len(result[0x23]) == 1


@pytest.mark.parametrize("length", [0, 1, 3])
def test_enum_invalid_length(length):

    records = struct.pack(">HBB", 0x0300, length, 0x23)

    with pytest.raises(HeatPumpConfigurationError):
        Decoder.decode_enum_dictionary(
            [create_page(0x03, records)]
        )


def test_enum_truncated_text():

    records = struct.pack(">HBB", 0x0300, 20, 0x23) + b"\x00A"

    with pytest.raises(HeatPumpConfigurationError):
        Decoder.decode_enum_dictionary(
            [create_page(0x03, records, padded=False)]
        )


def test_decode_complete_configuration():

    collector = create_configuration_collector()

    configuration = Decoder.decode(
        collector, TRANSACTION_ID
    )

    assert configuration.is_loaded
    assert len(configuration.groups) == 1
    assert configuration.enum_item_count == 3
    assert configuration.get_enum_name(0x23, 2) == "CURVE#2.L"
    assert configuration.read_time.tzinfo is not None


def test_decode_incomplete_configuration():

    collector = HeatPumpResponseCollector()

    with pytest.raises(HeatPumpConfigurationError):
        Decoder.decode(collector, TRANSACTION_ID)


def test_decode_parameter_names():

    records = (
        create_name_record(0x019B, "Temperature")
        + create_name_record(0x01B5, "A_ZONE_HEAT_CURVE")
    )

    result = Decoder.decode_parameter_names(
        [create_page(0x04, records, count=2)],
        0,
    )

    assert len(result) == 2
    assert result[0].index == 0
    assert result[1].index == 1
    assert result[1].id == 0x01B5
    assert not result[0].has_value


def test_parameter_names_multiple_pages():

    first = create_page(
        0x04,
        create_name_record(0x019B, "Parameter A"),
        total_pages=2,
        page_index=0,
        count=2,
    )

    second = create_page(
        0x04,
        create_name_record(0x019C, "Parameter B"),
        total_pages=2,
        page_index=1,
        count=2,
    )

    result = Decoder.decode_parameter_names(
        [second, first], 0
    )

    assert [item.id for item in result] == [
        0x019B, 0x019C
    ]


def test_parameter_names_wrong_group():

    page = create_page(
        0x04,
        create_name_record(0x019B, "Temperature"),
        group_index=1,
        count=1,
    )

    with pytest.raises(
        HeatPumpConfigurationError, match="group index"
    ):
        Decoder.decode_parameter_names([page], 0)


def test_duplicate_parameter_name():

    records = (
        create_name_record(0x019B, "Parameter A")
        + create_name_record(0x019B, "Parameter B")
    )

    with pytest.raises(
        HeatPumpConfigurationError, match="Duplicate"
    ):
        Decoder.decode_parameter_names(
            [create_page(0x04, records)],
            0,
        )


def test_decode_parameter_values():

    definitions = create_parameter_definitions()

    records = (
        create_value_record(0x019B, 0x0101, 225, 350, 100)
        + create_value_record(0x01B5, 0x0043, 2, 2, 0)
    )

    result = Decoder.decode_parameter_values(
        [create_page(0x05, records, count=2)],
        0,
        definitions,
    )

    assert len(result) == 2

    assert result[0].format == 0x0101
    assert result[0].raw_value == 225
    assert result[0].raw_max_value == 350
    assert result[0].raw_min_value == 100

    assert result[1].format == 0x0043
    assert result[1].raw_value == 2

    assert definitions[0].format == 0
    assert definitions[0].raw_value == 0


def test_parameter_values_match_by_id():

    definitions = create_parameter_definitions()

    records = (
        create_value_record(0x01B5, 0x0043, 2, 2, 0)
        + create_value_record(0x019B, 0x0101, 225, 350, 100)
    )

    result = Decoder.decode_parameter_values(
        [create_page(0x05, records)],
        0,
        definitions,
    )

    assert result[0].id == 0x019B
    assert result[0].raw_value == 225

    assert result[1].id == 0x01B5
    assert result[1].raw_value == 2


def test_parameter_values_multiple_pages():

    first = create_page(
        0x05,
        create_value_record(0x019B, 0x0101, 225, 350, 100),
        total_pages=2,
        page_index=0,
        count=2,
    )

    second = create_page(
        0x05,
        create_value_record(0x01B5, 0x0043, 2, 2, 0),
        total_pages=2,
        page_index=1,
        count=2,
    )

    result = Decoder.decode_parameter_values(
        [second, first],
        0,
        create_parameter_definitions(),
    )

    assert len(result) == 2


def test_parameter_values_wrong_group():

    page = create_page(
        0x05,
        group_index=1,
    )

    with pytest.raises(
        HeatPumpConfigurationError, match="group index"
    ):
        Decoder.decode_parameter_values(
            [page],
            0,
            create_parameter_definitions(),
        )


def test_unknown_parameter_value():

    records = create_value_record(
        0x1234, 0x0101, 225, 350, 100
    )

    with pytest.raises(
        HeatPumpConfigurationError, match="Unknown"
    ):
        Decoder.decode_parameter_values(
            [create_page(0x05, records)],
            0,
            create_parameter_definitions(),
        )


def test_duplicate_parameter_value():

    record = create_value_record(
        0x019B, 0x0101, 225, 350, 100
    )

    with pytest.raises(
        HeatPumpConfigurationError, match="Duplicate"
    ):
        Decoder.decode_parameter_values(
            [create_page(0x05, record + record)],
            0,
            create_parameter_definitions(),
        )


def test_missing_parameter_value():

    record = create_value_record(
        0x019B, 0x0101, 225, 350, 100
    )

    with pytest.raises(
        HeatPumpConfigurationError, match="Incomplete"
    ):
        Decoder.decode_parameter_values(
            [create_page(0x05, record)],
            0,
            create_parameter_definitions(),
        )


def test_truncated_parameter_value():

    record = struct.pack(">HH", 0x019B, 0x0101)

    with pytest.raises(
        HeatPumpConfigurationError, match="Incomplete"
    ):
        Decoder.decode_parameter_values(
            [create_page(0x05, record, padded=False)],
            0,
            create_parameter_definitions(),
        )


def test_format_temperature():

    parameter = Decoder.format_parameter(
        create_parameter()
    )

    assert parameter.value == pytest.approx(22.5)
    assert parameter.min_value == pytest.approx(10.0)
    assert parameter.max_value == pytest.approx(35.0)
    assert parameter.unit == "°C"
    assert parameter.formatted_value == "22.5"
    assert parameter.formatted_min_value == "10.0"
    assert parameter.formatted_max_value == "35.0"


def test_format_negative_temperature():

    parameter = Decoder.format_parameter(
        create_parameter(
            raw_value=(-73) & 0xFFFF,
            raw_min_value=(-200) & 0xFFFF,
            raw_max_value=100,
        )
    )

    assert parameter.value == pytest.approx(-7.3)
    assert parameter.min_value == pytest.approx(-20.0)
    assert parameter.max_value == pytest.approx(10.0)


def test_format_integer_temperature():

    parameter = Decoder.format_parameter(
        create_parameter(
            format=0x0001,
            raw_value=50,
            raw_min_value=20,
            raw_max_value=60,
        )
    )

    assert parameter.value == 50
    assert isinstance(parameter.value, int)
    assert parameter.formatted_value == "50"


@pytest.mark.parametrize(
    ("parameter_format", "expected_unit"),
    [
        (0x000D, "h"),
        (0x000E, "min"),
        (0x0000, ""),
        (0x0010, ""),
    ],
)
def test_format_unsigned_parameter(
    parameter_format, expected_unit
):

    parameter = Decoder.format_parameter(
        create_parameter(
            format=parameter_format,
            raw_value=10,
            raw_min_value=0,
            raw_max_value=60,
        )
    )

    assert parameter.value == 10
    assert parameter.min_value == 0
    assert parameter.max_value == 60
    assert parameter.unit == expected_unit


def test_format_signed_integer():

    parameter = Decoder.format_parameter(
        create_parameter(
            format=0x000F,
            raw_value=(-5) & 0xFFFF,
            raw_min_value=(-10) & 0xFFFF,
            raw_max_value=10,
        )
    )

    assert parameter.value == -5
    assert parameter.min_value == -10
    assert parameter.max_value == 10


def test_format_unknown_type_unsigned():

    parameter = Decoder.format_parameter(
        create_parameter(
            format=0x001F,
            raw_value=65535,
        )
    )

    assert parameter.value == 65535


def test_format_enum():

    parameter = Decoder.format_parameter(
        create_parameter(
            format=0x0043,
            raw_value=1,
            raw_min_value=0,
            raw_max_value=2,
        ),
        create_configuration(),
    )

    assert parameter.is_enum
    assert parameter.enum_dictionary_id == 0x23
    assert parameter.value == "CURVE#1.L"
    assert parameter.min_value == "OFF"
    assert parameter.max_value == "CURVE#2.L"
    assert parameter.unit == ""


def test_format_unknown_enum_value():

    parameter = Decoder.format_parameter(
        create_parameter(
            format=0x0043,
            raw_value=99,
        ),
        create_configuration(),
    )

    assert parameter.value == "99"


def test_format_missing_enum_dictionary():

    parameter = Decoder.format_parameter(
        create_parameter(
            format=0x0044,
            raw_value=2,
        ),
        create_configuration(),
    )

    assert parameter.value == "2"


def test_format_enum_without_configuration():

    parameter = Decoder.format_parameter(
        create_parameter(
            format=0x0043,
            raw_value=2,
        )
    )

    assert parameter.value == 2


def test_format_does_not_modify_original():

    original = create_parameter()

    formatted = Decoder.format_parameter(original)

    assert original.value is None
    assert formatted.value == pytest.approx(22.5)
    assert original is not formatted


def test_decode_complete_parameter_group():

    collector = create_parameter_collector()

    result = Decoder.decode_parameter_group(
        collector,
        TRANSACTION_ID,
        0,
        create_configuration(),
    )

    assert len(result) == 2
    assert result[0].value == pytest.approx(22.5)
    assert result[1].value == "CURVE#2.L"


def test_decode_incomplete_parameter_group():

    collector = HeatPumpResponseCollector()

    with pytest.raises(HeatPumpConfigurationError):
        Decoder.decode_parameter_group(
            collector, TRANSACTION_ID, 0
        )


def test_parameter_group_count_mismatch():

    collector = HeatPumpResponseCollector()

    collector.process_page(
        118,
        create_page(
            0x04,
            create_name_record(0x019B, "Temperature"),
            count=2,
        ),
    )

    collector.process_page(
        119,
        create_page(
            0x05,
            create_value_record(0x019B, 0x0101, 225, 350, 100),
            count=2,
        ),
    )

    with pytest.raises(
        HeatPumpConfigurationError, match="count"
    ):
        Decoder.decode_parameter_group(
            collector, TRANSACTION_ID, 0
        )


def test_name_and_value_count_mismatch():

    collector = create_parameter_collector()

    collector.process_page(
        119,
        create_page(
            0x05,
            create_value_record(0x019B, 0x0101, 225, 350, 100),
            count=1,
        ),
    )

    with pytest.raises(
        HeatPumpConfigurationError, match="counts"
    ):
        Decoder.decode_parameter_group(
            collector, TRANSACTION_ID, 0
        )


def test_cached_dictionary_empty():

    dictionary = HeatmiConfigurationDictionary()

    assert not dictionary.is_complete
    assert not dictionary.has_parameter_group(0)


def test_cached_dictionary_global_definitions():

    dictionary = HeatmiConfigurationDictionary(
        configuration=create_configuration()
    )

    assert dictionary.is_complete


def test_store_parameter_group():

    dictionary = HeatmiConfigurationDictionary()

    parameters = [
        Decoder.format_parameter(create_parameter())
    ]

    dictionary.store_parameter_group(0, parameters)

    assert dictionary.has_parameter_group(0)

    cached = dictionary.create_parameter_group(0)

    assert cached[0].id == parameters[0].id
    assert cached[0].name == parameters[0].name
    assert cached[0].format == 0
    assert cached[0].raw_value == 0
    assert cached[0].value is None


def test_cached_group_sorted_by_index():

    dictionary = HeatmiConfigurationDictionary()

    parameters = create_parameter_definitions()

    dictionary.store_parameter_group(
        0, reversed(parameters)
    )

    result = dictionary.create_parameter_group(0)

    assert [item.index for item in result] == [0, 1]


def test_cached_group_invalid_indexes():

    dictionary = HeatmiConfigurationDictionary()

    parameter = create_parameter(index=5)

    with pytest.raises(
        HeatPumpConfigurationError, match="indexes"
    ):
        dictionary.store_parameter_group(0, [parameter])


def test_cached_group_wrong_group_index():

    dictionary = HeatmiConfigurationDictionary()

    parameter = create_parameter(group_index=1)

    with pytest.raises(
        HeatPumpConfigurationError, match="group index"
    ):
        dictionary.store_parameter_group(0, [parameter])


def test_cached_group_duplicate_ids():

    dictionary = HeatmiConfigurationDictionary()

    first = create_parameter(index=0)
    second = replace(first, index=1)

    with pytest.raises(
        HeatPumpConfigurationError, match="Duplicate"
    ):
        dictionary.store_parameter_group(
            0, [first, second]
        )


def test_cached_group_missing():

    dictionary = HeatmiConfigurationDictionary()

    with pytest.raises(
        HeatPumpConfigurationError, match="Missing"
    ):
        dictionary.create_parameter_group(0)


def test_cached_group_remove():

    dictionary = HeatmiConfigurationDictionary()

    dictionary.store_parameter_group(
        0, create_parameter_definitions()
    )

    dictionary.remove_parameter_group(0)

    assert not dictionary.has_parameter_group(0)


def test_cached_groups_clear():

    dictionary = HeatmiConfigurationDictionary()

    dictionary.store_parameter_group(
        0, create_parameter_definitions()
    )

    dictionary.clear_parameter_groups()

    assert not dictionary.parameter_groups


def test_cached_group_list_is_independent():

    dictionary = HeatmiConfigurationDictionary()

    dictionary.store_parameter_group(
        0, create_parameter_definitions()
    )

    result = dictionary.create_parameter_group(0)

    result.clear()

    assert len(dictionary.create_parameter_group(0)) == 2


def test_decode_values_only():

    collector = HeatPumpResponseCollector()

    records = (
        create_value_record(0x019B, 0x0101, 225, 350, 100)
        + create_value_record(0x01B5, 0x0043, 2, 2, 0)
    )

    collector.process_page(
        118,
        create_page(0x05, records, count=2),
    )

    dictionary = HeatmiConfigurationDictionary(
        configuration=create_configuration()
    )

    dictionary.store_parameter_group(
        0, create_parameter_definitions()
    )

    result = Decoder.decode_parameter_group_values(
        collector,
        TRANSACTION_ID,
        0,
        dictionary,
    )

    assert len(result) == 2
    assert result[0].value == pytest.approx(22.5)
    assert result[1].value == "CURVE#2.L"


def test_cached_values_match_full_decode():

    collector = create_parameter_collector()

    configuration = create_configuration()

    full_result = Decoder.decode_parameter_group(
        collector,
        TRANSACTION_ID,
        0,
        configuration,
    )

    dictionary = HeatmiConfigurationDictionary(
        configuration=configuration
    )

    dictionary.store_parameter_group(0, full_result)

    cached_result = Decoder.decode_parameter_group_values(
        collector,
        TRANSACTION_ID,
        0,
        dictionary,
    )

    assert cached_result == full_result


def test_cached_values_missing_response():

    collector = HeatPumpResponseCollector()

    dictionary = HeatmiConfigurationDictionary()

    with pytest.raises(
        HeatPumpConfigurationError, match="Incomplete"
    ):
        Decoder.decode_parameter_group_values(
            collector,
            TRANSACTION_ID,
            0,
            dictionary,
        )


def test_cached_values_missing_group():

    collector = create_parameter_collector()

    dictionary = HeatmiConfigurationDictionary()

    with pytest.raises(
        HeatPumpConfigurationError, match="Missing"
    ):
        Decoder.decode_parameter_group_values(
            collector,
            TRANSACTION_ID,
            0,
            dictionary,
        )


def test_cached_values_count_mismatch():

    collector = create_parameter_collector()

    dictionary = HeatmiConfigurationDictionary()

    dictionary.store_parameter_group(
        0, [create_parameter()]
    )

    with pytest.raises(
        HeatPumpConfigurationError, match="count mismatch"
    ):
        Decoder.decode_parameter_group_values(
            collector,
            TRANSACTION_ID,
            0,
            dictionary,
        )


def test_cached_values_unknown_parameter():

    collector = create_parameter_collector()

    dictionary = HeatmiConfigurationDictionary()

    definitions = create_parameter_definitions()

    definitions[1] = replace(
        definitions[1], id=0x1234
    )

    dictionary.store_parameter_group(0, definitions)

    with pytest.raises(
        HeatPumpConfigurationError, match="Unknown"
    ):
        Decoder.decode_parameter_group_values(
            collector,
            TRANSACTION_ID,
            0,
            dictionary,
        )


def test_invalid_pages_are_ignored():

    pages = [
        None,
        b"",
        bytes(6),
        create_page(0x07),
    ]

    assert Decoder.decode_group_names(pages) == []
    assert Decoder.decode_enum_dictionary(pages) == {}
    assert Decoder.decode_parameter_names(pages, 0) == []


@pytest.mark.parametrize(
    ("flags", "visible"),
    [
        (0x0000, True),
        (0x0004, True),
        (0x000C, True),
        (0x0012, True),
        (0x0008, True),
        (0x1000, False),
        (0x1012, False),
        (0xFFFF, False),
    ],
)
def test_parameter_group_visibility(flags, visible):
    group = HeatPumpParameterGroup(0, 0x018C, "Group", flags)
    assert group.is_visible is visible


def test_decoded_group_visibility():
    groups = [
        HeatPumpParameterGroup(0, 0x0191, "EEVm"),
        HeatPumpParameterGroup(1, 0x0192, "EEV"),
    ]
    records = (
        create_group_flag_record(0x0191, 0x0012)
        + create_group_flag_record(0x0192, 0x1012)
    )
    result = Decoder.decode_group_flags(
        [create_page(0x02, records, count=2)],
        groups,
    )
    assert len(result) == 2
    assert result[0].is_visible is True
    assert result[1].is_visible is False
    assert result[1].flags == 0x1012
