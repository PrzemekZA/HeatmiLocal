"""Tests for Heatmi dictionary name resolution."""

import pytest

from custom_components.heatmi_local.heatmi.dictionary import (
    HeatmiDictionary,
)

from custom_components.heatmi_local.heatmi.dictionary_overrides import (
    HeatmiDictionaryOverrides,
    HeatmiDictionarySection,
)

from custom_components.heatmi_local.heatmi.dictionary_resolver import (
    HeatmiDictionaryResolver,
    HeatmiResolvedName,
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


DEVICE_ID = "test-device"

SECTION = HeatmiDictionarySection


@pytest.fixture
def dictionary():

    result = HeatmiDictionary(device_id=DEVICE_ID)

    configuration = HeatPumpConfiguration(
        groups=[
            HeatPumpParameterGroup(
                index=0,
                id=0x018C,
                name="General settings",
            ),
        ],

        enum_dictionaries={
            0x23: [
                HeatPumpEnumItem(
                    id=0x0200,
                    dictionary_id=0x23,
                    index=0,
                    name="OFF",
                ),
                HeatPumpEnumItem(
                    id=0x0201,
                    dictionary_id=0x23,
                    index=1,
                    name="CURVE#1.L",
                ),
            ],
        },
    )

    result.update_configuration_definitions(configuration)

    result.update_parameter_group(
        0,
        [
            HeatPumpConfigurationParameter(
                group_index=0,
                index=0,
                id=0x01B5,
                name="A_ZONE_HEAT_CURVE",
            ),
        ],
    )

    result.update_system_status_definitions(
        [
            HeatPumpStatusParameter(
                index=1,
                name="TR",
                format=0x0101,
                raw_value=225,
                value=22.5,
                unit="°C",
            ),
            HeatPumpStatusParameter(
                index=2,
                name="S3V1",
                format=0xFFFE,
                raw_value=0x0174,
                value="ON",
            ),
        ],
        {
            0x0174: "ON",
            0x0175: "OFF",
        },
    )

    result.update_module_status_definitions({
        0x0159: "COMPf.CUR",
        0x0149: "TD",
    })

    return result


@pytest.fixture
def overrides():

    return HeatmiDictionaryOverrides(
        device_id=DEVICE_ID
    )


@pytest.fixture
def resolver(dictionary, overrides):

    return HeatmiDictionaryResolver(
        dictionary, overrides
    )


@pytest.fixture
def populated_overrides(overrides):

    entries = [
        (SECTION.GROUP_NAMES, "018C", "Ustawienia ogólne"),
        (SECTION.PARAMETER_NAMES, "01B5", "Krzywa grzewcza"),
        (SECTION.CONFIGURATION_ENUMS, "23:1", "Krzywa podłogowa 1"),
        (SECTION.SYSTEM_STATUS_NAMES, "1:0101", "Temperatura w domu"),
        (SECTION.SYSTEM_STATUS_ENUMS, "0174", "Włączony"),
        (SECTION.MODULE_STATUS_NAMES, "0159", "Częstotliwość sprężarki"),
    ]

    for section, key, name in entries:

        overrides.set_override(section, key, name)

    return overrides


def test_resolved_original_name():

    result = HeatmiResolvedName(
        section=SECTION.PARAMETER_NAMES,
        key="01B5",
        original_name="Original",
    )

    assert result.display_name == "Original"
    assert not result.has_override


def test_resolved_custom_name():

    result = HeatmiResolvedName(
        section=SECTION.PARAMETER_NAMES,
        key="01B5",
        original_name="Original",
        custom_name="Custom",
    )

    assert result.display_name == "Custom"
    assert result.has_override


def test_resolver_device_mismatch(dictionary):

    overrides = HeatmiDictionaryOverrides(
        device_id="other-device"
    )

    with pytest.raises(ValueError):

        HeatmiDictionaryResolver(dictionary, overrides)


def test_resolver_properties(resolver, dictionary, overrides):

    assert resolver.dictionary is dictionary
    assert resolver.overrides is overrides


@pytest.mark.parametrize(
    ("method", "args", "expected"),
    [
        ("get_group_name", (0x018C,), "General settings"),
        ("get_parameter_name", (0x01B5,), "A_ZONE_HEAT_CURVE"),
        ("get_configuration_enum_name", (0x23, 1), "CURVE#1.L"),
        ("get_system_status_name", (1, 0x0101), "TR"),
        ("get_system_enum_name", (0x0174,), "ON"),
        ("get_module_status_name", (0x0159,), "COMPf.CUR"),
    ],
)
def test_original_names(resolver, method, args, expected):

    assert getattr(resolver, method)(*args) == expected


@pytest.mark.parametrize(
    ("method", "args", "expected"),
    [
        ("get_group_name", (0x018C,), "Ustawienia ogólne"),
        ("get_parameter_name", (0x01B5,), "Krzywa grzewcza"),
        ("get_configuration_enum_name", (0x23, 1), "Krzywa podłogowa 1"),
        ("get_system_status_name", (1, 0x0101), "Temperatura w domu"),
        ("get_system_enum_name", (0x0174,), "Włączony"),
        ("get_module_status_name", (0x0159,), "Częstotliwość sprężarki"),
    ],
)
def test_custom_names(
    dictionary,
    populated_overrides,
    method,
    args,
    expected,
):

    resolver = HeatmiDictionaryResolver(
        dictionary, populated_overrides
    )

    assert getattr(resolver, method)(*args) == expected


@pytest.mark.parametrize(
    ("method", "args"),
    [
        ("get_group_name", (0xFFFF,)),
        ("get_parameter_name", (0xFFFF,)),
        ("get_configuration_enum_name", (0x23, 999)),
        ("get_configuration_enum_name", (0xFF, 0)),
        ("get_system_status_name", (99, 0x0101)),
        ("get_system_status_name", (1, 0x0001)),
        ("get_system_enum_name", (0xFFFF,)),
        ("get_module_status_name", (0xFFFF,)),
    ],
)
def test_missing_names(resolver, method, args):

    assert getattr(resolver, method)(*args) is None


@pytest.mark.parametrize(
    ("method", "args"),
    [
        ("get_group_name", (0xFFFF,)),
        ("get_parameter_name", (0xFFFF,)),
        ("get_configuration_enum_name", (0x23, 999)),
        ("get_system_status_name", (99, 0x0101)),
        ("get_system_enum_name", (0xFFFF,)),
        ("get_module_status_name", (0xFFFF,)),
    ],
)
def test_fallback_names(resolver, method, args):

    assert (
        getattr(resolver, method)(*args, fallback="Unknown")
        == "Unknown"
    )


def test_fallback_does_not_replace_original(resolver):

    assert (
        resolver.get_parameter_name(0x01B5, fallback="Unknown")
        == "A_ZONE_HEAT_CURVE"
    )


def test_full_resolved_parameter(resolver):

    result = resolver.resolve_parameter(0x01B5)

    assert result is not None
    assert result.section == SECTION.PARAMETER_NAMES
    assert result.key == "01B5"
    assert result.original_name == "A_ZONE_HEAT_CURVE"
    assert result.custom_name is None
    assert not result.has_override


def test_full_resolved_custom_parameter(
    dictionary,
    populated_overrides,
):

    resolver = HeatmiDictionaryResolver(
        dictionary, populated_overrides
    )

    result = resolver.resolve_parameter(0x01B5)

    assert result is not None
    assert result.original_name == "A_ZONE_HEAT_CURVE"
    assert result.custom_name == "Krzywa grzewcza"
    assert result.display_name == "Krzywa grzewcza"
    assert result.has_override


def test_override_change_visible_immediately(resolver, overrides):

    overrides.set_override(
        SECTION.PARAMETER_NAMES,
        "01B5",
        "Nowa nazwa",
    )

    assert resolver.get_parameter_name(0x01B5) == "Nowa nazwa"


def test_removed_override_restores_original(
    dictionary,
    populated_overrides,
):

    resolver = HeatmiDictionaryResolver(
        dictionary, populated_overrides
    )

    populated_overrides.remove_override(
        SECTION.PARAMETER_NAMES, "01B5"
    )

    assert (
        resolver.get_parameter_name(0x01B5)
        == "A_ZONE_HEAT_CURVE"
    )


def test_replace_dictionary(
    dictionary,
    populated_overrides,
):

    resolver = HeatmiDictionaryResolver(
        dictionary, populated_overrides
    )

    replacement = dictionary.clone()

    replacement.update_parameter_group(
        0,
        [
            HeatPumpConfigurationParameter(
                group_index=0,
                index=0,
                id=0x01B5,
                name="Oryginalna polska nazwa",
            ),
        ],
    )

    resolver.replace_dictionary(replacement)

    result = resolver.resolve_parameter(0x01B5)

    assert result is not None
    assert result.original_name == "Oryginalna polska nazwa"
    assert result.custom_name == "Krzywa grzewcza"
    assert result.display_name == "Krzywa grzewcza"


def test_replace_dictionary_device_mismatch(resolver):

    replacement = HeatmiDictionary(
        device_id="other-device"
    )

    with pytest.raises(ValueError):

        resolver.replace_dictionary(replacement)


def test_replace_overrides(resolver):

    replacement = HeatmiDictionaryOverrides(
        device_id=DEVICE_ID
    )

    replacement.set_override(
        SECTION.PARAMETER_NAMES,
        "01B5",
        "New name",
    )

    resolver.replace_overrides(replacement)

    assert resolver.get_parameter_name(0x01B5) == "New name"


def test_replace_overrides_device_mismatch(resolver):

    replacement = HeatmiDictionaryOverrides(
        device_id="other-device"
    )

    with pytest.raises(ValueError):

        resolver.replace_overrides(replacement)


@pytest.mark.parametrize(
    ("section", "count"),
    [
        (SECTION.GROUP_NAMES, 1),
        (SECTION.PARAMETER_NAMES, 1),
        (SECTION.CONFIGURATION_ENUMS, 2),
        (SECTION.SYSTEM_STATUS_NAMES, 2),
        (SECTION.SYSTEM_STATUS_ENUMS, 2),
        (SECTION.MODULE_STATUS_NAMES, 2),
    ],
)
def test_get_entries(resolver, section, count):

    entries = resolver.get_entries(section)

    assert len(entries) == count

    assert all(
        entry.section == section
        for entry in entries
    )


def test_get_all_entries(resolver):

    entries = resolver.get_all_entries()

    assert len(entries) == 6

    assert sum(
        len(items)
        for items in entries.values()
    ) == 10


def test_entry_count_matches_dictionary(resolver, dictionary):

    entries = resolver.get_all_entries()

    assert sum(
        len(items)
        for items in entries.values()
    ) == dictionary.total_definition_count


def test_get_entries_includes_custom_names(
    dictionary,
    populated_overrides,
):

    resolver = HeatmiDictionaryResolver(
        dictionary, populated_overrides
    )

    entries = resolver.get_entries(
        SECTION.PARAMETER_NAMES
    )

    assert entries[0].original_name == "A_ZONE_HEAT_CURVE"
    assert entries[0].custom_name == "Krzywa grzewcza"


def test_orphaned_override_not_used(resolver, overrides):

    overrides.set_override(
        SECTION.PARAMETER_NAMES,
        "FFFF",
        "Orphaned name",
    )

    assert resolver.resolve_parameter(0xFFFF) is None

    assert resolver.get_parameter_name(0xFFFF) is None

    assert (
        resolver.get_parameter_name(0xFFFF, fallback="Unknown")
        == "Unknown"
    )


def test_get_orphaned_overrides(resolver, overrides):

    overrides.set_override(
        SECTION.PARAMETER_NAMES,
        "01B5",
        "Existing",
    )

    overrides.set_override(
        SECTION.PARAMETER_NAMES,
        "FFFF",
        "Missing",
    )

    result = resolver.get_orphaned_overrides(
        SECTION.PARAMETER_NAMES
    )

    assert result == {
        "FFFF": "Missing",
    }


def test_active_override_count(
    dictionary,
    populated_overrides,
):

    resolver = HeatmiDictionaryResolver(
        dictionary, populated_overrides
    )

    assert resolver.active_override_count == 6
    assert resolver.orphaned_override_count == 0


def test_orphaned_override_count(resolver, overrides):

    overrides.set_override(
        SECTION.PARAMETER_NAMES,
        "FFFF",
        "Missing",
    )

    overrides.set_override(
        SECTION.MODULE_STATUS_NAMES,
        "FFFF",
        "Missing module",
    )

    assert resolver.active_override_count == 0
    assert resolver.orphaned_override_count == 2


def test_removed_parameter_preserves_override(
    dictionary,
    populated_overrides,
):

    resolver = HeatmiDictionaryResolver(
        dictionary, populated_overrides
    )

    dictionary.invalidate_parameter_group(0)

    assert resolver.resolve_parameter(0x01B5) is None

    assert (
        populated_overrides.get_override(
            SECTION.PARAMETER_NAMES, "01B5"
        )
        == "Krzywa grzewcza"
    )

    assert resolver.orphaned_override_count == 1


def test_returning_parameter_restores_custom_name(
    dictionary,
    populated_overrides,
):

    resolver = HeatmiDictionaryResolver(
        dictionary, populated_overrides
    )

    dictionary.invalidate_parameter_group(0)

    dictionary.update_parameter_group(
        0,
        [
            HeatPumpConfigurationParameter(
                group_index=0,
                index=0,
                id=0x01B5,
                name="New original name",
            ),
        ],
    )

    assert (
        resolver.get_parameter_name(0x01B5)
        == "Krzywa grzewcza"
    )

    assert resolver.orphaned_override_count == 0


def test_system_status_format_mismatch(
    dictionary,
    populated_overrides,
):

    resolver = HeatmiDictionaryResolver(
        dictionary, populated_overrides
    )

    dictionary.update_system_status_definitions(
        [
            HeatPumpStatusParameter(
                index=1,
                name="Different parameter",
                format=0x0001,
                raw_value=20,
                value=20,
                unit="°C",
            ),
        ],
        {},
    )

    assert resolver.resolve_system_status(1, 0x0101) is None

    assert (
        resolver.get_system_status_name(1, 0x0001)
        == "Different parameter"
    )

    assert resolver.get_orphaned_overrides(
        SECTION.SYSTEM_STATUS_NAMES
    ) == {
        "1:0101": "Temperatura w domu",
    }


def test_resolver_does_not_modify_data(
    dictionary,
    populated_overrides,
):

    resolver = HeatmiDictionaryResolver(
        dictionary, populated_overrides
    )

    original_dictionary = dictionary.to_dict()

    original_overrides = populated_overrides.to_dict()

    resolver.get_all_entries()

    resolver.get_parameter_name(0x01B5)

    _ = resolver.active_override_count
    _ = resolver.orphaned_override_count

    assert dictionary.to_dict() == original_dictionary

    assert populated_overrides.to_dict() == original_overrides


def test_empty_dictionary():

    dictionary = HeatmiDictionary(
        device_id=DEVICE_ID
    )

    overrides = HeatmiDictionaryOverrides(
        device_id=DEVICE_ID
    )

    resolver = HeatmiDictionaryResolver(
        dictionary, overrides
    )

    assert resolver.active_override_count == 0
    assert resolver.orphaned_override_count == 0

    assert all(
        not entries
        for entries in resolver.get_all_entries().values()
    )