"""Tests for the combined Heatmi dictionary."""

import json
from datetime import datetime, timezone

import pytest

from custom_components.heatmi_local.heatmi.dictionary import (
    HeatmiDictionary,
    HeatmiDictionaryError,
    HeatmiDictionaryVersionError,
)
from custom_components.heatmi_local.heatmi.decoders.configuration import (
    HeatPumpConfiguration,
    HeatPumpConfigurationParameter,
    HeatPumpEnumItem,
    HeatPumpParameterGroup,
)
from custom_components.heatmi_local.heatmi.decoders.system_status import (
    HeatPumpStatusParameter,
)


def create_configuration() -> HeatPumpConfiguration:
    return HeatPumpConfiguration(
        groups=[
            HeatPumpParameterGroup(
                index=0,
                id=0x018C,
                name="Ustawienia ogólne",
                flags=0x0001,
            ),
            HeatPumpParameterGroup(
                index=1,
                id=0x018D,
                name="Ustawienia ogrzewania",
                flags=0x0002,
            ),
        ],

        enum_dictionaries={
            0: [
                HeatPumpEnumItem(
                    id=0x0100,
                    dictionary_id=0,
                    index=0,
                    name="WYŁ.",
                ),
                HeatPumpEnumItem(
                    id=0x0101,
                    dictionary_id=0,
                    index=1,
                    name="WŁ.",
                ),
            ],
        },
    )


def create_parameter_group(
    group_index: int = 0,
) -> list[HeatPumpConfigurationParameter]:

    return [
        HeatPumpConfigurationParameter(
            group_index=group_index,
            index=0,
            id=0x019B + group_index * 10,
            name="Temperatura zadana",
            format=0x0001,
            raw_value=35,
            raw_min_value=25,
            raw_max_value=65,
            value=35,
            min_value=25,
            max_value=65,
            unit="°C",
        ),
        HeatPumpConfigurationParameter(
            group_index=group_index,
            index=1,
            id=0x019C + group_index * 10,
            name="Tryb pracy",
            format=0x0020,
            raw_value=1,
            raw_min_value=0,
            raw_max_value=1,
            value="WŁ.",
            min_value="WYŁ.",
            max_value="WŁ.",
        ),
    ]


def create_system_status() -> list[HeatPumpStatusParameter]:
    return [
        HeatPumpStatusParameter(
            index=1,
            name="Temperatura zewnętrzna",
            format=0x0101,
            raw_value=35,
            value=3.5,
            unit="°C",
        ),
        HeatPumpStatusParameter(
            index=2,
            name="Zawór trójdrogowy",
            format=0xFFFE,
            raw_value=0x0174,
            value="WŁ.",
        ),
    ]


def create_system_enums() -> dict[int, str]:
    return {
        0x0174: "WŁ.",
        0x0175: "WYŁ.",
    }


def create_module_definitions() -> dict[int, str]:
    return {
        0x0146: "Otwarcie zaworu EEV",
        0x0149: "Temperatura tłoczenia",
        0x0159: "Częstotliwość sprężarki",
    }


@pytest.fixture
def complete_dictionary() -> HeatmiDictionary:
    dictionary = HeatmiDictionary(
        device_id="test-device",
        model_id="test-model",
        firmware_version="1.0.0",
        language="pl",
    )

    dictionary.update_configuration_definitions(
        create_configuration()
    )

    dictionary.update_parameter_group(
        0, create_parameter_group(0)
    )

    dictionary.update_parameter_group(
        1, create_parameter_group(1)
    )

    dictionary.update_system_status_definitions(
        create_system_status(), create_system_enums()
    )

    dictionary.update_module_status_definitions(
        create_module_definitions()
    )

    return dictionary


def test_empty_dictionary():
    dictionary = HeatmiDictionary()

    assert dictionary.schema_version == 1
    assert dictionary.device_id == ""
    assert dictionary.group_count == 0
    assert dictionary.parameter_count == 0
    assert dictionary.total_definition_count == 0
    assert dictionary.completed_sections == set()
    assert not dictionary.is_complete


def test_empty_dictionary_instances_are_independent():
    first = HeatmiDictionary()
    second = HeatmiDictionary()

    first.mark_section_complete("test")
    first.error_descriptions[1] = "Test error"

    assert not second.is_section_complete("test")
    assert second.error_descriptions == {}


def test_default_timestamps_are_utc():
    dictionary = HeatmiDictionary()

    assert dictionary.created_at.tzinfo == timezone.utc
    assert dictionary.updated_at.tzinfo == timezone.utc


def test_mark_section_complete():
    dictionary = HeatmiDictionary()

    dictionary.mark_section_complete("test")

    assert dictionary.is_section_complete("test")


def test_invalidate_section():
    dictionary = HeatmiDictionary()

    dictionary.mark_section_complete("test")
    dictionary.invalidate_section("test")

    assert not dictionary.is_section_complete("test")


def test_update_configuration_definitions():
    dictionary = HeatmiDictionary()

    dictionary.update_configuration_definitions(
        create_configuration()
    )

    assert dictionary.has_configuration_definitions
    assert dictionary.group_count == 2
    assert dictionary.enum_dictionary_count == 1
    assert dictionary.enum_item_count == 2
    assert not dictionary.has_all_parameter_groups


def test_configuration_group_flags_preserved():
    dictionary = HeatmiDictionary()

    dictionary.update_configuration_definitions(
        create_configuration()
    )

    groups = dictionary.configuration.configuration.groups

    assert groups[0].flags == 0x0001
    assert groups[1].flags == 0x0002


def test_empty_configuration_rejected():
    dictionary = HeatmiDictionary()

    with pytest.raises(HeatmiDictionaryError):
        dictionary.update_configuration_definitions(
            HeatPumpConfiguration()
        )


def test_invalid_configuration_group_indexes():
    dictionary = HeatmiDictionary()
    configuration = create_configuration()

    configuration.groups.append(
        HeatPumpParameterGroup(
            index=5,
            id=0x018E,
            name="Invalid group",
        )
    )

    with pytest.raises(HeatmiDictionaryError):
        dictionary.update_configuration_definitions(configuration)


def test_duplicate_configuration_group_ids():
    dictionary = HeatmiDictionary()
    configuration = create_configuration()

    configuration.groups.append(
        HeatPumpParameterGroup(
            index=2,
            id=0x018C,
            name="Duplicate group",
        )
    )

    with pytest.raises(HeatmiDictionaryError):
        dictionary.update_configuration_definitions(configuration)


def test_empty_enum_dictionary_rejected():
    dictionary = HeatmiDictionary()
    configuration = create_configuration()

    configuration.enum_dictionaries[1] = []

    with pytest.raises(HeatmiDictionaryError):
        dictionary.update_configuration_definitions(configuration)


def test_invalid_enum_dictionary_id():
    dictionary = HeatmiDictionary()
    configuration = create_configuration()

    configuration.enum_dictionaries[0].append(
        HeatPumpEnumItem(
            id=0x0102,
            dictionary_id=1,
            index=2,
            name="Invalid ENUM",
        )
    )

    with pytest.raises(HeatmiDictionaryError):
        dictionary.update_configuration_definitions(configuration)


def test_invalid_enum_indexes():
    dictionary = HeatmiDictionary()
    configuration = create_configuration()

    configuration.enum_dictionaries[0].append(
        HeatPumpEnumItem(
            id=0x0102,
            dictionary_id=0,
            index=5,
            name="Invalid index",
        )
    )

    with pytest.raises(HeatmiDictionaryError):
        dictionary.update_configuration_definitions(configuration)


def test_update_parameter_group():
    dictionary = HeatmiDictionary()

    dictionary.update_configuration_definitions(
        create_configuration()
    )

    dictionary.update_parameter_group(
        0, create_parameter_group()
    )

    assert dictionary.has_parameter_group(0)
    assert not dictionary.has_parameter_group(1)
    assert dictionary.parameter_count == 2


def test_parameter_values_are_not_cached(complete_dictionary):
    parameters = complete_dictionary.configuration.create_parameter_group(0)

    parameter = parameters[0]

    assert parameter.name == "Temperatura zadana"
    assert parameter.format == 0
    assert parameter.raw_value == 0
    assert parameter.raw_min_value == 0
    assert parameter.raw_max_value == 0
    assert parameter.value is None
    assert parameter.min_value is None
    assert parameter.max_value is None
    assert parameter.unit == ""


def test_parameter_group_requires_configuration():
    dictionary = HeatmiDictionary()

    with pytest.raises(HeatmiDictionaryError):
        dictionary.update_parameter_group(
            0, create_parameter_group()
        )


def test_unknown_parameter_group_rejected():
    dictionary = HeatmiDictionary()

    dictionary.update_configuration_definitions(
        create_configuration()
    )

    with pytest.raises(HeatmiDictionaryError):
        dictionary.update_parameter_group(
            5, create_parameter_group(5)
        )


def test_empty_parameter_group_rejected():
    dictionary = HeatmiDictionary()

    dictionary.update_configuration_definitions(
        create_configuration()
    )

    with pytest.raises(HeatmiDictionaryError):
        dictionary.update_parameter_group(0, [])


def test_invalidate_parameter_group(complete_dictionary):
    complete_dictionary.invalidate_parameter_group(0)

    assert not complete_dictionary.has_parameter_group(0)
    assert complete_dictionary.has_parameter_group(1)
    assert not complete_dictionary.has_all_parameter_groups
    assert not complete_dictionary.is_complete


def test_changed_group_id_invalidates_cached_parameters(complete_dictionary):
    configuration = create_configuration()

    configuration.groups[0] = HeatPumpParameterGroup(
        index=0,
        id=0x0200,
        name="New group",
    )

    complete_dictionary.update_configuration_definitions(configuration)

    assert not complete_dictionary.has_parameter_group(0)
    assert complete_dictionary.has_parameter_group(1)


def test_unchanged_group_id_preserves_cached_parameters(complete_dictionary):
    configuration = create_configuration()

    configuration.groups[0] = HeatPumpParameterGroup(
        index=0,
        id=0x018C,
        name="General settings",
        flags=0x0001,
    )

    complete_dictionary.update_configuration_definitions(configuration)

    assert complete_dictionary.has_parameter_group(0)
    assert complete_dictionary.has_parameter_group(1)


def test_update_system_status_definitions():
    dictionary = HeatmiDictionary()

    dictionary.update_system_status_definitions(
        create_system_status(), create_system_enums()
    )

    assert dictionary.has_system_status_definitions
    assert dictionary.system_status_count == 2
    assert dictionary.system_status_enum_count == 2


def test_system_status_format_preserved(complete_dictionary):
    definitions = complete_dictionary.system_status.definitions

    assert definitions[0].format == 0x0101
    assert definitions[1].format == 0xFFFE


def test_empty_system_status_rejected():
    dictionary = HeatmiDictionary()

    with pytest.raises(HeatmiDictionaryError):
        dictionary.update_system_status_definitions([], {})


def test_missing_system_status_enums_rejected():
    dictionary = HeatmiDictionary()

    with pytest.raises(HeatmiDictionaryError):
        dictionary.update_system_status_definitions(
            create_system_status(), {}
        )


def test_update_module_status_definitions():
    dictionary = HeatmiDictionary()

    dictionary.update_module_status_definitions(
        create_module_definitions()
    )

    assert dictionary.has_module_status_definitions
    assert dictionary.module_status_count == 3


def test_empty_module_status_rejected():
    dictionary = HeatmiDictionary()

    with pytest.raises(HeatmiDictionaryError):
        dictionary.update_module_status_definitions({})


def test_complete_dictionary(complete_dictionary):
    assert complete_dictionary.has_configuration_definitions
    assert complete_dictionary.has_all_parameter_groups
    assert complete_dictionary.has_system_status_definitions
    assert complete_dictionary.has_module_status_definitions
    assert complete_dictionary.is_complete


def test_dictionary_definition_counts(complete_dictionary):
    assert complete_dictionary.group_count == 2
    assert complete_dictionary.enum_dictionary_count == 1
    assert complete_dictionary.enum_item_count == 2
    assert complete_dictionary.parameter_count == 4
    assert complete_dictionary.system_status_count == 2
    assert complete_dictionary.system_status_enum_count == 2
    assert complete_dictionary.module_status_count == 3
    assert complete_dictionary.total_definition_count == 15


def test_incomplete_dictionary(complete_dictionary):
    complete_dictionary.invalidate_section("module_status_names")

    assert not complete_dictionary.has_module_status_definitions
    assert not complete_dictionary.is_complete


def test_dictionary_matches_device(complete_dictionary):
    assert complete_dictionary.matches_device("test-device")


def test_dictionary_matches_device_and_model(complete_dictionary):
    assert complete_dictionary.matches_device(
        "test-device", "test-model"
    )


def test_dictionary_matches_firmware(complete_dictionary):
    assert complete_dictionary.matches_device(
        "test-device", "test-model", "1.0.0"
    )


@pytest.mark.parametrize(
    ("device_id", "model_id", "firmware"),
    [
        ("other-device", "", ""),
        ("test-device", "other-model", ""),
        ("test-device", "test-model", "2.0.0"),
        ("", "", ""),
    ],
)
def test_dictionary_device_mismatch(
    complete_dictionary, device_id, model_id, firmware
):
    assert not complete_dictionary.matches_device(
        device_id, model_id, firmware
    )


def test_to_dict(complete_dictionary):
    data = complete_dictionary.to_dict()

    assert data["schema_version"] == 1
    assert data["device_id"] == "test-device"
    assert data["language"] == "pl"

    assert len(data["configuration"]["groups"]) == 2
    assert len(data["configuration"]["parameter_groups"]) == 2
    assert len(data["system_status"]["definitions"]) == 2
    assert len(data["module_status"]["definitions"]) == 3


def test_serialization_does_not_include_parameter_values(complete_dictionary):
    data = complete_dictionary.to_dict()

    parameter = data["configuration"]["parameter_groups"]["0"][0]

    assert set(parameter) == {"index", "id", "name"}


def test_serialization_does_not_include_system_values(complete_dictionary):
    data = complete_dictionary.to_dict()

    definition = data["system_status"]["definitions"][0]

    assert set(definition) == {"index", "name", "format"}


def test_dict_round_trip(complete_dictionary):
    data = complete_dictionary.to_dict()

    restored = HeatmiDictionary.from_dict(data)

    assert restored.to_dict() == data
    assert restored.is_complete


def test_json_round_trip(complete_dictionary):
    serialized = complete_dictionary.to_json()

    restored = HeatmiDictionary.from_json(serialized)

    assert restored.to_dict() == complete_dictionary.to_dict()
    assert restored.is_complete


def test_empty_dictionary_round_trip():
    dictionary = HeatmiDictionary()

    restored = HeatmiDictionary.from_json(dictionary.to_json())

    assert restored.to_dict() == dictionary.to_dict()
    assert not restored.is_complete


def test_partial_dictionary_round_trip():
    dictionary = HeatmiDictionary()

    dictionary.update_configuration_definitions(
        create_configuration()
    )

    dictionary.update_parameter_group(
        0, create_parameter_group()
    )

    restored = HeatmiDictionary.from_json(dictionary.to_json())

    assert restored.has_configuration_definitions
    assert restored.has_parameter_group(0)
    assert not restored.has_parameter_group(1)
    assert not restored.is_complete


def test_unicode_preserved(complete_dictionary):
    serialized = complete_dictionary.to_json()

    assert "Ustawienia ogólne" in serialized
    assert "Temperatura zewnętrzna" in serialized
    assert "WYŁ." in serialized


def test_integer_dictionary_keys_restored(complete_dictionary):
    restored = HeatmiDictionary.from_json(
        complete_dictionary.to_json()
    )

    assert 0 in restored.configuration.configuration.enum_dictionaries
    assert 0 in restored.configuration.parameter_groups
    assert 0x0174 in restored.system_status.enums
    assert 0x0159 in restored.module_status.definitions


def test_group_flags_round_trip(complete_dictionary):
    restored = HeatmiDictionary.from_json(
        complete_dictionary.to_json()
    )

    groups = restored.configuration.configuration.groups

    assert groups[0].flags == 0x0001
    assert groups[1].flags == 0x0002


def test_timestamps_preserved(complete_dictionary):
    created_at = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    updated_at = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)

    complete_dictionary.created_at = created_at
    complete_dictionary.updated_at = updated_at

    restored = HeatmiDictionary.from_json(
        complete_dictionary.to_json()
    )

    assert restored.created_at == created_at
    assert restored.updated_at == updated_at


@pytest.mark.parametrize("version", [0, 2, 100, None, "1", True])
def test_unsupported_schema_version(complete_dictionary, version):
    data = complete_dictionary.to_dict()

    data["schema_version"] = version

    with pytest.raises(HeatmiDictionaryVersionError):
        HeatmiDictionary.from_dict(data)


@pytest.mark.parametrize(
    "value",
    [
        "",
        "{",
        "invalid JSON",
        "null",
        "[]",
        "123",
    ],
)
def test_invalid_json(value):
    with pytest.raises(HeatmiDictionaryError):
        HeatmiDictionary.from_json(value)


def test_missing_required_field(complete_dictionary):
    data = complete_dictionary.to_dict()

    del data["configuration"]

    with pytest.raises(HeatmiDictionaryError):
        HeatmiDictionary.from_dict(data)


def test_invalid_metadata(complete_dictionary):
    data = complete_dictionary.to_dict()

    data["device_id"] = 123

    with pytest.raises(HeatmiDictionaryError):
        HeatmiDictionary.from_dict(data)


def test_invalid_completed_sections(complete_dictionary):
    data = complete_dictionary.to_dict()

    data["completed_sections"] = "group_names"

    with pytest.raises(HeatmiDictionaryError):
        HeatmiDictionary.from_dict(data)


def test_missing_completed_parameter_group(complete_dictionary):
    data = complete_dictionary.to_dict()

    del data["configuration"]["parameter_groups"]["0"]

    with pytest.raises(HeatmiDictionaryError):
        HeatmiDictionary.from_dict(data)


def test_missing_completed_module_definitions(complete_dictionary):
    data = complete_dictionary.to_dict()

    data["module_status"]["definitions"] = {}

    with pytest.raises(HeatmiDictionaryError):
        HeatmiDictionary.from_dict(data)


def test_missing_completed_system_enums(complete_dictionary):
    data = complete_dictionary.to_dict()

    data["system_status"]["enums"] = {}

    with pytest.raises(HeatmiDictionaryError):
        HeatmiDictionary.from_dict(data)


def test_invalid_definition_name(complete_dictionary):
    data = complete_dictionary.to_dict()

    data["configuration"]["groups"][0]["name"] = ""

    with pytest.raises(HeatmiDictionaryError):
        HeatmiDictionary.from_dict(data)


def test_invalid_definition_id(complete_dictionary):
    data = complete_dictionary.to_dict()

    data["configuration"]["groups"][0]["id"] = 65536

    with pytest.raises(HeatmiDictionaryError):
        HeatmiDictionary.from_dict(data)


def test_invalid_timestamp(complete_dictionary):
    data = complete_dictionary.to_dict()

    data["created_at"] = "invalid date"

    with pytest.raises(HeatmiDictionaryError):
        HeatmiDictionary.from_dict(data)


def test_timestamp_without_timezone(complete_dictionary):
    data = complete_dictionary.to_dict()

    data["created_at"] = "2026-12-05T12:00:00"

    with pytest.raises(HeatmiDictionaryError):
        HeatmiDictionary.from_dict(data)


def test_clone(complete_dictionary):
    cloned = complete_dictionary.clone()

    assert cloned is not complete_dictionary
    assert cloned.to_dict() == complete_dictionary.to_dict()


def test_clone_is_independent(complete_dictionary):
    cloned = complete_dictionary.clone()

    cloned.invalidate_parameter_group(0)
    cloned.language = "en"
    cloned.module_status.definitions[0x0159] = "Compressor frequency"

    assert complete_dictionary.has_parameter_group(0)
    assert complete_dictionary.language == "pl"

    assert (
        complete_dictionary.module_status.definitions[0x0159]
        == "Częstotliwość sprężarki"
    )


def test_reserved_dictionaries_round_trip(complete_dictionary):
    complete_dictionary.energy_statistics_names[1] = "Energy consumption"
    complete_dictionary.error_descriptions[2] = "Communication error"

    restored = HeatmiDictionary.from_json(
        complete_dictionary.to_json()
    )

    assert restored.energy_statistics_names == {
        1: "Energy consumption",
    }

    assert restored.error_descriptions == {
        2: "Communication error",
    }


def test_to_dict_is_json_compatible(complete_dictionary):
    data = complete_dictionary.to_dict()

    serialized = json.dumps(data, ensure_ascii=False)

    assert json.loads(serialized) == data