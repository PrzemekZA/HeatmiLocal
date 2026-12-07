"""Unit tests for Heatmi configuration enumeration mapping."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from custom_components.heatmi_local.configuration_enum import (
    HeatmiEnumOption,
    get_configuration_enum_name,
    get_configuration_enum_options,
    get_configuration_enum_raw_value,
)
from custom_components.heatmi_local.heatmi.decoders.configuration import (
    HeatPumpConfiguration,
)
from custom_components.heatmi_local.heatmi.dictionary_resolver import (
    HeatmiDictionaryResolver,
)
from custom_components.heatmi_local.heatmi.decoders.basic import (
    HeatingEmitterType,
    get_allowed_heating_curves,
)

from test_parameter_write_policy import (
    create_state,
    change_parameter,
    get_enum_dictionary,
    ENUM_DICTIONARY_ID,
    FLOOR_CURVES,
    RADIATOR_CURVES,
)


def create_enum_state(allowed_curves=FLOOR_CURVES):
    """Create a simulated state with a functional enum resolver."""

    state = create_state(allowed_curves)

    configuration = HeatPumpConfiguration(
        enum_dictionaries=get_enum_dictionary(state),
    )

    dictionary = SimpleNamespace(
        device_id="test-device",
        configuration=SimpleNamespace(
            configuration=configuration,
        ),
    )

    overrides = Mock()
    overrides.device_id = dictionary.device_id
    overrides.get_override.return_value = None
    overrides.configuration_enum_key.side_effect = (
        lambda dictionary_id, index: f"{dictionary_id:02X}:{index}"
    )

    state.dictionary_resolver = HeatmiDictionaryResolver(dictionary, overrides)

    return state


def get_options(state, writable_only=False, parameter=None):
    """Return enumeration options for the simulated parameter."""

    if parameter is None:
        parameter = state.get_parameter.return_value

    return get_configuration_enum_options(
        state,
        parameter,
        writable_only=writable_only,
    )


def get_raw_values(options):
    """Return raw values from enumeration options."""

    return tuple(option.raw_value for option in options)


def rename_item(state, index, name):
    """Change an original dictionary item name."""

    items = get_enum_dictionary(state)[ENUM_DICTIONARY_ID]

    items[index] = replace(items[index], name=name)


# ------------------------------------------------------------------
# Basic enumeration mapping
# ------------------------------------------------------------------


def test_all_dictionary_options():

    state = create_enum_state()

    options = get_options(state)

    assert len(options) == 18
    assert get_raw_values(options) == tuple(range(18))


def test_original_option_names():

    state = create_enum_state()

    options = get_options(state)

    assert options[0] == HeatmiEnumOption(0, "OFF")
    assert options[5] == HeatmiEnumOption(5, "L5")
    assert options[11] == HeatmiEnumOption(11, "H3")
    assert options[17] == HeatmiEnumOption(17, "#9")


@pytest.mark.parametrize("raw_value", range(18))
def test_raw_value_round_trip(raw_value):

    state = create_enum_state()

    options = get_options(state)

    name = get_configuration_enum_name(options, raw_value)

    assert name is not None
    assert get_configuration_enum_raw_value(options, name) == raw_value


def test_zero_raw_value():

    state = create_enum_state()

    options = get_options(state)

    assert get_configuration_enum_raw_value(options, "OFF") == 0


@pytest.mark.parametrize("raw_value", [-1, 18, 65535])
def test_unknown_raw_value(raw_value):

    state = create_enum_state()

    assert get_configuration_enum_name(get_options(state), raw_value) is None


def test_unknown_option_name():

    state = create_enum_state()

    assert get_configuration_enum_raw_value(get_options(state), "Unknown") is None


def test_unknown_current_raw_value():

    state = create_enum_state()

    parameter = change_parameter(state, raw_value=65535, value="65535")

    options = get_options(state)

    assert len(options) == 18
    assert get_configuration_enum_name(options, parameter.raw_value) is None


# ------------------------------------------------------------------
# Dynamic heating curve restrictions
# ------------------------------------------------------------------


@pytest.mark.parametrize(
    "emitter_type, expected",
    [
        (HeatingEmitterType.FLOOR_HEATING, FLOOR_CURVES),
        (HeatingEmitterType.RADIATOR, RADIATOR_CURVES),
        (HeatingEmitterType.CONVECTOR, ()),
        (None, ()),
    ],
)
@pytest.mark.parametrize("zone_number", [1, 2])
def test_heating_curve_options(emitter_type, expected, zone_number):

    state = create_enum_state(get_allowed_heating_curves(emitter_type))

    if zone_number == 2:
        change_parameter(state, id=0x01B7, index=28)

    options = get_options(state, writable_only=True)

    assert get_raw_values(options) == expected

    state.get_allowed_heating_curves.assert_called_with(zone_number)


def test_emitter_change():

    state = create_enum_state(FLOOR_CURVES)

    assert get_raw_values(get_options(state, True)) == FLOOR_CURVES

    state.get_allowed_heating_curves.return_value = RADIATOR_CURVES

    assert get_raw_values(get_options(state, True)) == RADIATOR_CURVES

    state.get_allowed_heating_curves.return_value = ()

    assert get_options(state, True) == ()

    state.get_allowed_heating_curves.return_value = FLOOR_CURVES

    assert get_raw_values(get_options(state, True)) == FLOOR_CURVES


def test_independent_zone_options():

    state = create_enum_state()

    zone1 = state.get_parameter.return_value

    zone2 = replace(
        zone1,
        id=0x01B7,
        index=28,
        name="Zone 2 heating curve",
    )

    parameters = {
        (0, 26): zone1,
        (0, 28): zone2,
    }

    state.get_parameter.side_effect = (
        lambda group_index, parameter_index:
        parameters.get((group_index, parameter_index))
    )

    state.get_parameter_group.return_value.data = (zone1, zone2)

    allowed_curves = {
        1: FLOOR_CURVES,
        2: RADIATOR_CURVES,
    }

    state.get_allowed_heating_curves.side_effect = allowed_curves.get

    assert get_raw_values(get_options(state, True, zone1)) == FLOOR_CURVES
    assert get_raw_values(get_options(state, True, zone2)) == RADIATOR_CURVES

    allowed_curves[1] = ()

    assert get_options(state, True, zone1) == ()
    assert get_raw_values(get_options(state, True, zone2)) == RADIATOR_CURVES

    allowed_curves[1] = RADIATOR_CURVES
    allowed_curves[2] = FLOOR_CURVES

    assert get_raw_values(get_options(state, True, zone1)) == RADIATOR_CURVES
    assert get_raw_values(get_options(state, True, zone2)) == FLOOR_CURVES


def test_incompatible_current_curve():

    state = create_enum_state(RADIATOR_CURVES)

    parameter = state.get_parameter.return_value

    all_options = get_options(state)
    allowed_options = get_options(state, True)

    assert parameter.raw_value == 5
    assert get_configuration_enum_name(all_options, 5) == "L5"
    assert get_configuration_enum_name(allowed_options, 5) is None
    assert get_raw_values(allowed_options) == RADIATOR_CURVES

    assert state.get_parameter.return_value == parameter


# ------------------------------------------------------------------
# Dynamic minimum and maximum values
# ------------------------------------------------------------------


@pytest.mark.parametrize(
    "minimum, maximum, expected",
    [
        (0, 17, FLOOR_CURVES),
        (2, 6, (2, 3, 4, 5, 6)),
        (5, 5, (5,)),
        (0, 0, (0,)),
        (17, 17, (17,)),
        (9, 16, ()),
        (17, 0, ()),
        (-1, 17, ()),
        (0, 65536, ()),
    ],
)
def test_dynamic_parameter_limits(minimum, maximum, expected):

    state = create_enum_state()

    change_parameter(
        state,
        raw_min_value=minimum,
        raw_max_value=maximum,
    )

    assert get_raw_values(get_options(state, True)) == expected


def test_limits_change_at_runtime():

    state = create_enum_state()

    assert get_raw_values(get_options(state, True)) == FLOOR_CURVES

    change_parameter(state, raw_min_value=3, raw_max_value=5)

    assert get_raw_values(get_options(state, True)) == (3, 4, 5)

    change_parameter(state, raw_min_value=0, raw_max_value=17)

    assert get_raw_values(get_options(state, True)) == FLOOR_CURVES


# ------------------------------------------------------------------
# Missing and invalid dictionaries
# ------------------------------------------------------------------


def test_missing_resolver():

    state = create_enum_state()

    state.dictionary_resolver = None

    assert get_options(state) == ()
    assert get_options(state, True) == ()


def test_missing_dictionary():

    state = create_enum_state()

    get_enum_dictionary(state).clear()

    assert get_options(state) == ()
    assert get_options(state, True) == ()


def test_empty_dictionary():

    state = create_enum_state()

    get_enum_dictionary(state)[ENUM_DICTIONARY_ID] = []

    assert get_options(state) == ()
    assert get_options(state, True) == ()


def test_missing_dictionary_item():

    state = create_enum_state()

    dictionaries = get_enum_dictionary(state)

    dictionaries[ENUM_DICTIONARY_ID] = [
        item
        for item in dictionaries[ENUM_DICTIONARY_ID]
        if item.index != 5
    ]

    assert get_configuration_enum_name(get_options(state), 5) is None
    assert 5 not in get_raw_values(get_options(state, True))


def test_duplicate_raw_indexes():

    state = create_enum_state()

    items = get_enum_dictionary(state)[ENUM_DICTIONARY_ID]

    items.append(replace(items[5], name="Duplicate"))

    assert get_options(state) == ()
    assert get_options(state, True) == ()


def test_unsorted_dictionary():

    state = create_enum_state()

    get_enum_dictionary(state)[ENUM_DICTIONARY_ID].reverse()

    assert get_raw_values(get_options(state)) == tuple(range(18))


# ------------------------------------------------------------------
# Custom and duplicate names
# ------------------------------------------------------------------


def test_custom_enum_name():

    state = create_enum_state()

    overrides = state.dictionary_resolver.overrides

    overrides.get_override.side_effect = (
        lambda section, key: "Custom curve" if key == "23:5" else None
    )

    options = get_options(state)

    assert get_configuration_enum_name(options, 5) == "Custom curve"
    assert get_configuration_enum_raw_value(options, "Custom curve") == 5


@pytest.mark.parametrize("name", ["", " ", "   "])
def test_empty_enum_name(name):

    state = create_enum_state()

    rename_item(state, 5, name)

    assert get_configuration_enum_name(get_options(state), 5) == "0x0005"


def test_whitespace_is_removed():

    state = create_enum_state()

    rename_item(state, 5, "  Custom curve  ")

    assert get_configuration_enum_name(get_options(state), 5) == "Custom curve"


def test_duplicate_enum_names():

    state = create_enum_state()

    rename_item(state, 5, "Curve")
    rename_item(state, 6, "Curve")

    options = get_options(state)

    assert get_configuration_enum_name(options, 5) == "Curve [0x0005]"
    assert get_configuration_enum_name(options, 6) == "Curve [0x0006]"

    assert get_configuration_enum_raw_value(options, "Curve [0x0005]") == 5
    assert get_configuration_enum_raw_value(options, "Curve [0x0006]") == 6

    assert len({option.name for option in options}) == len(options)


def test_duplicate_custom_names():

    state = create_enum_state()

    overrides = state.dictionary_resolver.overrides

    overrides.get_override.side_effect = (
        lambda section, key:
        "Custom curve" if key in ("23:5", "23:6") else None
    )

    options = get_options(state)

    assert get_configuration_enum_name(options, 5) == "Custom curve [0x0005]"
    assert get_configuration_enum_name(options, 6) == "Custom curve [0x0006]"


def test_generated_name_collision():

    state = create_enum_state()

    rename_item(state, 5, "Curve")
    rename_item(state, 6, "Curve")
    rename_item(state, 7, "Curve [0x0005]")

    options = get_options(state)

    assert len({option.name for option in options}) == len(options)

    for option in options:
        assert get_configuration_enum_raw_value(options, option.name) == option.raw_value


def test_names_remain_stable_when_options_change():

    state = create_enum_state(FLOOR_CURVES)

    rename_item(state, 5, "Curve")
    rename_item(state, 11, "Curve")

    all_options = get_options(state)
    floor_options = get_options(state, True)

    assert get_configuration_enum_name(floor_options, 5) == (
        get_configuration_enum_name(all_options, 5)
    )

    state.get_allowed_heating_curves.return_value = RADIATOR_CURVES

    radiator_options = get_options(state, True)

    assert get_configuration_enum_name(radiator_options, 11) == (
        get_configuration_enum_name(all_options, 11)
    )


# ------------------------------------------------------------------
# Parameter availability and write permissions
# ------------------------------------------------------------------


@pytest.mark.parametrize(
    "changes",
    [
        {"format": 0x0843},
        {"format": 0x0443},
        {"format": 0x0C43},
        {"id": 0x01B8},
        {"index": 25},
        {"group_index": 1},
    ],
)
def test_non_writable_parameter(changes):

    state = create_enum_state()

    change_parameter(state, **changes)

    assert len(get_options(state)) == 18
    assert get_options(state, True) == ()


def test_parameter_without_value():

    state = create_enum_state()

    change_parameter(state, value=None)

    assert get_options(state) == ()
    assert get_options(state, True) == ()


def test_non_enum_parameter():

    state = create_enum_state()

    change_parameter(state, format=0x0001, value=25)

    assert get_options(state) == ()
    assert get_options(state, True) == ()


def test_client_not_ready():

    state = create_enum_state()

    state.is_ready = False

    assert len(get_options(state)) == 18
    assert get_options(state, True) == ()


def test_parameter_group_unavailable():

    state = create_enum_state()

    state.get_parameter_group.return_value.available = False

    assert get_options(state, True) == ()


def test_hidden_parameter_group():

    state = create_enum_state()

    state.is_parameter_group_visible.return_value = False

    assert get_options(state, True) == ()


def test_zone_unavailable():

    state = create_enum_state()

    state.get_zone.return_value.available = False

    assert get_options(state, True) == ()


def test_zone_from_previous_session():

    state = create_enum_state()

    state.get_zone.return_value.session_id = 0

    assert get_options(state, True) == ()


# ------------------------------------------------------------------
# State consistency
# ------------------------------------------------------------------


def test_mapping_does_not_modify_parameter():

    state = create_enum_state()

    original = state.get_parameter.return_value

    get_options(state)
    get_options(state, True)

    assert state.get_parameter.return_value == original
    assert original.raw_value == 5
    assert original.value == "L5"


def test_mapping_does_not_modify_dictionary():

    state = create_enum_state()

    items = get_enum_dictionary(state)[ENUM_DICTIONARY_ID]

    original = tuple(items)

    get_options(state)
    get_options(state, True)

    assert tuple(items) == original