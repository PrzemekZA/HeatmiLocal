"""Tests for user-defined Heatmi dictionary names."""

import json

from datetime import datetime, timezone

import pytest

from custom_components.heatmi_local.heatmi.dictionary import (
    HeatmiDictionaryVersionError,
)

from custom_components.heatmi_local.heatmi.dictionary_overrides import (
    HeatmiDictionaryOverrideError,
    HeatmiDictionaryOverrides,
    HeatmiDictionarySection,
)


@pytest.fixture
def overrides():
    return HeatmiDictionaryOverrides(
        device_id="test-device"
    )


@pytest.fixture
def populated_overrides(overrides):

    overrides.set_override(
        HeatmiDictionarySection.GROUP_NAMES,
        "018C",
        "Ustawienia główne",
    )

    overrides.set_override(
        HeatmiDictionarySection.PARAMETER_NAMES,
        "01B5",
        "Krzywa grzewcza strefy 1",
    )

    overrides.set_override(
        HeatmiDictionarySection.CONFIGURATION_ENUMS,
        "23:5",
        "Krzywa podłogowa 5",
    )

    overrides.set_override(
        HeatmiDictionarySection.SYSTEM_STATUS_NAMES,
        "1:0101",
        "Temperatura w domu",
    )

    overrides.set_override(
        HeatmiDictionarySection.SYSTEM_STATUS_ENUMS,
        "0174",
        "Aktywny",
    )

    overrides.set_override(
        HeatmiDictionarySection.MODULE_STATUS_NAMES,
        "0159",
        "Obroty sprężarki",
    )

    return overrides


def test_empty_overrides(overrides):

    assert overrides.schema_version == 1
    assert overrides.device_id == "test-device"
    assert overrides.is_empty
    assert overrides.total_override_count == 0


def test_default_timestamps(overrides):

    assert overrides.created_at.tzinfo == timezone.utc
    assert overrides.updated_at.tzinfo == timezone.utc


def test_independent_instances():

    first = HeatmiDictionaryOverrides()
    second = HeatmiDictionaryOverrides()

    first.set_override(
        HeatmiDictionarySection.GROUP_NAMES,
        "018C",
        "Custom name",
    )

    assert second.is_empty


def test_group_key():

    assert HeatmiDictionaryOverrides.group_key(0x018C) == "018C"


def test_parameter_key():

    assert HeatmiDictionaryOverrides.parameter_key(0x01B5) == "01B5"


def test_configuration_enum_key():

    assert (
        HeatmiDictionaryOverrides.configuration_enum_key(0x23, 5)
        == "23:5"
    )


def test_system_status_key():

    assert (
        HeatmiDictionaryOverrides.system_status_key(1, 0x0101)
        == "1:0101"
    )


def test_system_enum_key():

    assert HeatmiDictionaryOverrides.system_enum_key(0x0174) == "0174"


def test_module_status_key():

    assert HeatmiDictionaryOverrides.module_status_key(0x0159) == "0159"


@pytest.mark.parametrize(
    "value",
    [-1, 65536, True, None, "396"],
)
def test_invalid_identifier(value):

    with pytest.raises(HeatmiDictionaryOverrideError):
        HeatmiDictionaryOverrides.group_key(value)


def test_invalid_enum_dictionary_id():

    with pytest.raises(HeatmiDictionaryOverrideError):
        HeatmiDictionaryOverrides.configuration_enum_key(256, 0)


def test_invalid_enum_index():

    with pytest.raises(HeatmiDictionaryOverrideError):
        HeatmiDictionaryOverrides.configuration_enum_key(0, -1)


def test_invalid_system_status_index():

    with pytest.raises(HeatmiDictionaryOverrideError):
        HeatmiDictionaryOverrides.system_status_key(0, 0x0101)


@pytest.mark.parametrize(
    ("section", "key"),
    [
        (HeatmiDictionarySection.GROUP_NAMES, "018C"),
        (HeatmiDictionarySection.PARAMETER_NAMES, "01B5"),
        (HeatmiDictionarySection.CONFIGURATION_ENUMS, "23:5"),
        (HeatmiDictionarySection.SYSTEM_STATUS_NAMES, "1:0101"),
        (HeatmiDictionarySection.SYSTEM_STATUS_ENUMS, "0174"),
        (HeatmiDictionarySection.MODULE_STATUS_NAMES, "0159"),
    ],
)
def test_set_and_get_override(overrides, section, key):

    overrides.set_override(section, key, "Własna nazwa")

    assert overrides.get_override(section, key) == "Własna nazwa"
    assert overrides.has_override(section, key)
    assert overrides.total_override_count == 1


def test_missing_override(overrides):

    assert overrides.get_override(
        HeatmiDictionarySection.GROUP_NAMES,
        "018C",
    ) is None


def test_replace_override(overrides):

    section = HeatmiDictionarySection.GROUP_NAMES

    overrides.set_override(section, "018C", "First")
    overrides.set_override(section, "018C", "Second")

    assert overrides.get_override(section, "018C") == "Second"
    assert overrides.total_override_count == 1


def test_override_name_is_trimmed(overrides):

    section = HeatmiDictionarySection.GROUP_NAMES

    overrides.set_override(section, "018C", "  Własna nazwa  ")

    assert overrides.get_override(section, "018C") == "Własna nazwa"


@pytest.mark.parametrize("name", ["", " ", "\t", None])
def test_empty_name_removes_override(overrides, name):

    section = HeatmiDictionarySection.GROUP_NAMES

    overrides.set_override(section, "018C", "Custom")
    overrides.set_override(section, "018C", name)

    assert not overrides.has_override(section, "018C")
    assert overrides.is_empty


@pytest.mark.parametrize("name", [123, True, [], {}])
def test_invalid_override_name(overrides, name):

    with pytest.raises(HeatmiDictionaryOverrideError):

        overrides.set_override(
            HeatmiDictionarySection.GROUP_NAMES,
            "018C",
            name,
        )


@pytest.mark.parametrize(
    ("section", "key"),
    [
        (HeatmiDictionarySection.GROUP_NAMES, "18C"),
        (HeatmiDictionarySection.GROUP_NAMES, "018c"),
        (HeatmiDictionarySection.GROUP_NAMES, "0x018C"),
        (HeatmiDictionarySection.GROUP_NAMES, "ZZZZ"),
        (HeatmiDictionarySection.PARAMETER_NAMES, "10000"),
        (HeatmiDictionarySection.CONFIGURATION_ENUMS, "23:-1"),
        (HeatmiDictionarySection.CONFIGURATION_ENUMS, "23:05"),
        (HeatmiDictionarySection.CONFIGURATION_ENUMS, "100:5"),
        (HeatmiDictionarySection.SYSTEM_STATUS_NAMES, "0:0101"),
        (HeatmiDictionarySection.SYSTEM_STATUS_NAMES, "1:101"),
        (HeatmiDictionarySection.SYSTEM_STATUS_NAMES, "1:FFFFF"),
    ],
)
def test_invalid_override_keys(overrides, section, key):

    with pytest.raises(HeatmiDictionaryOverrideError):
        overrides.set_override(section, key, "Invalid")


def test_unknown_section(overrides):

    with pytest.raises(HeatmiDictionaryOverrideError):
        overrides.set_override("unknown", "018C", "Invalid")


def test_remove_override(overrides):

    section = HeatmiDictionarySection.GROUP_NAMES

    overrides.set_override(section, "018C", "Custom")

    assert overrides.remove_override(section, "018C")
    assert not overrides.has_override(section, "018C")


def test_remove_missing_override(overrides):

    assert not overrides.remove_override(
        HeatmiDictionarySection.GROUP_NAMES,
        "018C",
    )


def test_clear_section(populated_overrides):

    populated_overrides.clear_section(
        HeatmiDictionarySection.GROUP_NAMES
    )

    assert populated_overrides.group_names == {}
    assert populated_overrides.total_override_count == 5


def test_clear_all(populated_overrides):

    populated_overrides.clear()

    assert populated_overrides.is_empty
    assert populated_overrides.total_override_count == 0


def test_total_override_count(populated_overrides):

    assert populated_overrides.total_override_count == 6


def test_section_count(populated_overrides):

    for section in HeatmiDictionarySection:
        assert populated_overrides.section_count(section) == 1


def test_sections_are_independent(overrides):

    overrides.set_override(
        HeatmiDictionarySection.GROUP_NAMES,
        "018C",
        "Group",
    )

    overrides.set_override(
        HeatmiDictionarySection.PARAMETER_NAMES,
        "018C",
        "Parameter",
    )

    assert overrides.group_names["018C"] == "Group"
    assert overrides.parameter_names["018C"] == "Parameter"


def test_get_section_returns_copy(populated_overrides):

    section = populated_overrides.get_section(
        HeatmiDictionarySection.GROUP_NAMES
    )

    section["018C"] = "Changed"

    assert populated_overrides.group_names["018C"] == "Ustawienia główne"


def test_set_override_updates_timestamp(overrides):

    overrides.updated_at = datetime(
        2020, 1, 1, tzinfo=timezone.utc
    )

    previous = overrides.updated_at

    overrides.set_override(
        HeatmiDictionarySection.GROUP_NAMES,
        "018C",
        "Custom",
    )

    assert overrides.updated_at > previous


def test_unchanged_override_preserves_timestamp(overrides):

    section = HeatmiDictionarySection.GROUP_NAMES

    overrides.set_override(section, "018C", "Custom")

    previous = overrides.updated_at

    overrides.set_override(section, "018C", "Custom")

    assert overrides.updated_at == previous


def test_matches_device(overrides):

    assert overrides.matches_device("test-device")
    assert not overrides.matches_device("other-device")
    assert not overrides.matches_device("")


def test_dict_round_trip(populated_overrides):

    data = populated_overrides.to_dict()

    restored = HeatmiDictionaryOverrides.from_dict(data)

    assert restored.to_dict() == data


def test_json_round_trip(populated_overrides):

    restored = HeatmiDictionaryOverrides.from_json(
        populated_overrides.to_json()
    )

    assert restored.to_dict() == populated_overrides.to_dict()
    assert restored.total_override_count == 6


def test_empty_round_trip(overrides):

    restored = HeatmiDictionaryOverrides.from_json(
        overrides.to_json()
    )

    assert restored.is_empty
    assert restored.to_dict() == overrides.to_dict()


def test_unicode_preserved(populated_overrides):

    serialized = populated_overrides.to_json()

    assert "Ustawienia główne" in serialized
    assert "Krzywa grzewcza strefy 1" in serialized
    assert "Obroty sprężarki" in serialized


def test_json_compatible(populated_overrides):

    data = populated_overrides.to_dict()

    assert json.loads(json.dumps(data)) == data


def test_clone(populated_overrides):

    cloned = populated_overrides.clone()

    assert cloned is not populated_overrides
    assert cloned.to_dict() == populated_overrides.to_dict()


def test_clone_is_independent(populated_overrides):

    cloned = populated_overrides.clone()

    cloned.clear()

    assert cloned.is_empty
    assert populated_overrides.total_override_count == 6


@pytest.mark.parametrize(
    "version",
    [0, 2, 999, None, True, "1"],
)
def test_unsupported_schema(overrides, version):

    data = overrides.to_dict()

    data["schema_version"] = version

    with pytest.raises(HeatmiDictionaryVersionError):
        HeatmiDictionaryOverrides.from_dict(data)


@pytest.mark.parametrize(
    "value",
    ["", "{", "invalid", "null", "[]", "123"],
)
def test_invalid_json(value):

    with pytest.raises(HeatmiDictionaryOverrideError):
        HeatmiDictionaryOverrides.from_json(value)


def test_missing_device_id(overrides):

    data = overrides.to_dict()

    del data["device_id"]

    with pytest.raises(HeatmiDictionaryOverrideError):
        HeatmiDictionaryOverrides.from_dict(data)


def test_invalid_device_id(overrides):

    data = overrides.to_dict()

    data["device_id"] = 123

    with pytest.raises(HeatmiDictionaryOverrideError):
        HeatmiDictionaryOverrides.from_dict(data)


def test_invalid_section_data(overrides):

    data = overrides.to_dict()

    data["overrides"]["group_names"] = []

    with pytest.raises(HeatmiDictionaryOverrideError):
        HeatmiDictionaryOverrides.from_dict(data)


def test_unknown_serialized_section(overrides):

    data = overrides.to_dict()

    data["overrides"]["unknown"] = {}

    with pytest.raises(HeatmiDictionaryOverrideError):
        HeatmiDictionaryOverrides.from_dict(data)


def test_invalid_serialized_key(overrides):

    data = overrides.to_dict()

    data["overrides"]["group_names"]["invalid"] = "Custom"

    with pytest.raises(HeatmiDictionaryOverrideError):
        HeatmiDictionaryOverrides.from_dict(data)


def test_invalid_serialized_name(overrides):

    data = overrides.to_dict()

    data["overrides"]["group_names"]["018C"] = ""

    with pytest.raises(HeatmiDictionaryOverrideError):
        HeatmiDictionaryOverrides.from_dict(data)


def test_invalid_timestamp(overrides):

    data = overrides.to_dict()

    data["created_at"] = "invalid date"

    with pytest.raises(HeatmiDictionaryOverrideError):
        HeatmiDictionaryOverrides.from_dict(data)


def test_timestamp_without_timezone(overrides):

    data = overrides.to_dict()

    data["created_at"] = "2026-12-05T12:00:00"

    with pytest.raises(HeatmiDictionaryOverrideError):
        HeatmiDictionaryOverrides.from_dict(data)


def test_direct_invalid_mutation_rejected(overrides):

    overrides.group_names["018C"] = ""

    with pytest.raises(HeatmiDictionaryOverrideError):
        overrides.to_json()


def test_missing_sections_default_to_empty(overrides):

    data = overrides.to_dict()

    del data["overrides"]["module_status_names"]

    restored = HeatmiDictionaryOverrides.from_dict(data)

    assert restored.module_status_names == {}