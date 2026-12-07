"""Unit tests for Heatmi configuration parameter write safety policy."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from custom_components.heatmi_local.heatmi.decoders.configuration import (
    HeatPumpConfigurationParameter,
    HeatPumpEnumItem,
)
from custom_components.heatmi_local.heatmi.exceptions import (
    HeatmiNotReadyError,
    HeatmiControlValidationError,
)
from custom_components.heatmi_local.heatmi.parameter_write_policy import (
    HeatmiParameterWritePolicy,
)
from custom_components.heatmi_local.heatmi.state import HeatmiState


Policy = HeatmiParameterWritePolicy

PARAMETER_ID = 0x01B5
GROUP_INDEX = 0
PARAMETER_INDEX = 26
ENUM_DICTIONARY_ID = 0x23

FLOOR_CURVES = (*range(0, 9), 17)
RADIATOR_CURVES = (0, *range(9, 18))


def create_state(allowed_curves=FLOOR_CURVES):
    """Create a simulated synchronized Heatmi state."""

    state = Mock(spec=HeatmiState)

    state.is_ready = True
    state.session_id = 1

    parameter = HeatPumpConfigurationParameter(
        group_index=GROUP_INDEX,
        index=PARAMETER_INDEX,
        id=PARAMETER_ID,
        name="Zone 1 heating curve",
        format=0x0043,
        raw_value=5,
        raw_min_value=0,
        raw_max_value=17,
        value="L5",
        min_value="OFF",
        max_value="#9",
    )

    state.get_parameter.return_value = parameter

    state.get_parameter_group.return_value = SimpleNamespace(
        available=True,
        session_id=1,
        data=(parameter,),
    )

    state.is_parameter_group_visible.return_value = True

    state.get_zone.return_value = SimpleNamespace(
        available=True,
        session_id=1,
        data=object(),
        last_updated=None,
    )

    state.get_allowed_heating_curves.return_value = allowed_curves

    names = (
        ["OFF"]
        + [f"L{i}" for i in range(1, 9)]
        + [f"H{i}" for i in range(1, 9)]
        + ["#9"]
    )

    items = [
        HeatPumpEnumItem(
            id=0x2300 + index,
            dictionary_id=ENUM_DICTIONARY_ID,
            index=index,
            name=name,
        )
        for index, name in enumerate(names)
    ]

    configuration = SimpleNamespace(
        enum_dictionaries={
            ENUM_DICTIONARY_ID: items,
        }
    )

    state.dictionary_resolver = SimpleNamespace(
        dictionary=SimpleNamespace(
            configuration=SimpleNamespace(
                configuration=configuration,
            )
        )
    )

    return state


def change_parameter(state, **changes):
    """Modify the simulated parameter."""

    parameter = replace(
        state.get_parameter.return_value,
        **changes,
    )

    state.get_parameter.return_value = parameter

    state.get_parameter_group.return_value.data = (parameter,)

    return parameter


def get_enum_dictionary(state):
    """Return simulated configuration enumeration dictionaries."""

    return (
        state.dictionary_resolver
        .dictionary
        .configuration
        .configuration
        .enum_dictionaries
    )


# ------------------------------------------------------------------
# Whitelist
# ------------------------------------------------------------------


def test_both_heating_curves_are_supported():

    assert set(Policy.ALLOWED_PARAMETERS) == {PARAMETER_ID, 0x01B7}

    assert Policy.is_supported(PARAMETER_ID)
    assert Policy.is_supported(0x01B7)


def test_write_rule():

    rule = Policy.get_rule(PARAMETER_ID)

    assert rule.parameter_id == PARAMETER_ID
    assert rule.group_index == GROUP_INDEX
    assert rule.parameter_index == PARAMETER_INDEX
    assert rule.enum_dictionary_id == ENUM_DICTIONARY_ID


def test_whitelist_is_immutable():

    with pytest.raises(TypeError):

        Policy.ALLOWED_PARAMETERS[0x01B7] = Policy.get_rule(PARAMETER_ID)


@pytest.mark.parametrize(
    "parameter_id",
    [
        0x01B4,
        0x01B6,
        0x01B8,
        0x041D,
        0x0000,
        0xFFFF,
        -1,
        65536,
        True,
        False,
        None,
        "0x01B5",
        437.0,
    ],
)
def test_unsupported_parameter(parameter_id):

    state = create_state()

    assert not Policy.is_supported(parameter_id)

    with pytest.raises(HeatmiControlValidationError):

        Policy.validate(state, parameter_id, 5)

    state.get_parameter.assert_not_called()


# ------------------------------------------------------------------
# Raw value validation
# ------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw_value",
    [
        -1,
        65536,
        18,
        100,
        True,
        False,
        None,
        "5",
        5.0,
        5.5,
    ],
)
def test_invalid_raw_value(raw_value):

    state = create_state()

    with pytest.raises(HeatmiControlValidationError):

        Policy.validate(state, PARAMETER_ID, raw_value)


# ------------------------------------------------------------------
# Connection and session validation
# ------------------------------------------------------------------


def test_client_not_ready():

    state = create_state()

    state.is_ready = False

    with pytest.raises(HeatmiNotReadyError):

        Policy.validate(state, PARAMETER_ID, 5)


def test_parameter_group_unavailable():

    state = create_state()

    state.get_parameter_group.return_value.available = False

    with pytest.raises(HeatmiNotReadyError):

        Policy.validate(state, PARAMETER_ID, 5)


def test_parameter_group_from_previous_session():

    state = create_state()

    state.get_parameter_group.return_value.session_id = 0

    with pytest.raises(HeatmiNotReadyError):

        Policy.validate(state, PARAMETER_ID, 5)


def test_parameter_missing():

    state = create_state()

    state.get_parameter.return_value = None

    with pytest.raises(HeatmiControlValidationError):

        Policy.validate(state, PARAMETER_ID, 5)


# ------------------------------------------------------------------
# Parameter identity
# ------------------------------------------------------------------


@pytest.mark.parametrize(
    "changes",
    [
        {"id": 0x01B7},
        {"group_index": 1},
        {"index": 25},
        {"index": 27},
    ],
)
def test_parameter_identity_mismatch(changes):

    state = create_state()

    change_parameter(state, **changes)

    with pytest.raises(HeatmiControlValidationError):

        Policy.validate(state, PARAMETER_ID, 5)


def test_correct_parameter_identity():

    state = create_state()

    rule = Policy.validate(state, PARAMETER_ID, 5)

    assert rule.parameter_id == PARAMETER_ID
    assert rule.group_index == GROUP_INDEX
    assert rule.parameter_index == PARAMETER_INDEX

    state.get_parameter.assert_called_once_with(
        GROUP_INDEX,
        PARAMETER_INDEX,
    )


# ------------------------------------------------------------------
# Visibility and read-only flags
# ------------------------------------------------------------------


def test_hidden_parameter_group():

    state = create_state()

    state.is_parameter_group_visible.return_value = False

    with pytest.raises(HeatmiControlValidationError):

        Policy.validate(state, PARAMETER_ID, 5)


def test_hidden_parameter():

    state = create_state()

    parameter = change_parameter(state, format=0x0443)

    assert not parameter.is_visible

    with pytest.raises(HeatmiControlValidationError):

        Policy.validate(state, PARAMETER_ID, 5)


def test_read_only_parameter():

    state = create_state()

    parameter = change_parameter(state, format=0x0843)

    assert parameter.is_read_only

    with pytest.raises(HeatmiControlValidationError):

        Policy.validate(state, PARAMETER_ID, 5)


def test_hidden_and_read_only_parameter():

    state = create_state()

    parameter = change_parameter(state, format=0x0C43)

    assert not parameter.is_visible
    assert parameter.is_read_only

    with pytest.raises(HeatmiControlValidationError):

        Policy.validate(state, PARAMETER_ID, 5)


def test_parameter_without_value():

    state = create_state()

    change_parameter(state, value=None)

    with pytest.raises(HeatmiControlValidationError):

        Policy.validate(state, PARAMETER_ID, 5)


# ------------------------------------------------------------------
# Parameter format
# ------------------------------------------------------------------


@pytest.mark.parametrize(
    "parameter_format",
    [
        0x0001,
        0x000D,
        0x000E,
        0x000F,
        0x0036,
        0x0037,
        0x0038,
        0x0042,
        0x0044,
    ],
)
def test_unexpected_parameter_format(parameter_format):

    state = create_state()

    change_parameter(state, format=parameter_format)

    with pytest.raises(HeatmiControlValidationError):

        Policy.validate(state, PARAMETER_ID, 5)


def test_correct_enum_format():

    state = create_state()

    parameter = state.get_parameter.return_value

    assert parameter.is_enum
    assert parameter.enum_dictionary_id == ENUM_DICTIONARY_ID

    Policy.validate(state, PARAMETER_ID, 5)


def test_observed_heating_curve_parameter():

    state = create_state()

    # Actual parameter record received from the heat pump:
    # 01 B5 00 43 00 04 00 11 00 00

    record = bytes.fromhex("01 B5 00 43 00 04 00 11 00 00")

    parameter = change_parameter(
        state,
        id=int.from_bytes(record[0:2], "big"),
        format=int.from_bytes(record[2:4], "big"),
        raw_value=int.from_bytes(record[4:6], "big"),
        raw_max_value=int.from_bytes(record[6:8], "big"),
        raw_min_value=int.from_bytes(record[8:10], "big"),
        value="L4",
    )

    assert parameter.id == 0x01B5
    assert parameter.format == 0x0043
    assert parameter.enum_dictionary_id == 0x23
    assert parameter.raw_value == 4
    assert parameter.raw_min_value == 0
    assert parameter.raw_max_value == 17
    assert parameter.is_visible
    assert not parameter.is_read_only

    rule = Policy.validate(state, PARAMETER_ID, 5)

    assert rule.enum_dictionary_id == 0x23
    assert rule.parameter_index == 26


# ------------------------------------------------------------------
# Dynamic parameter limits
# ------------------------------------------------------------------


@pytest.mark.parametrize(
    "minimum, maximum",
    [
        (17, 0),
        (-1, 17),
        (0, 65536),
        (65536, 65536),
    ],
)
def test_invalid_parameter_limits(minimum, maximum):

    state = create_state()

    change_parameter(
        state,
        raw_min_value=minimum,
        raw_max_value=maximum,
    )

    with pytest.raises(HeatmiControlValidationError):

        Policy.validate(state, PARAMETER_ID, 5)


@pytest.mark.parametrize("raw_value", [1, 7])
def test_value_outside_dynamic_limits(raw_value):

    state = create_state()

    change_parameter(
        state,
        raw_min_value=2,
        raw_max_value=6,
    )

    with pytest.raises(HeatmiControlValidationError):

        Policy.validate(state, PARAMETER_ID, raw_value)


@pytest.mark.parametrize("raw_value", [2, 4, 6])
def test_value_inside_dynamic_limits(raw_value):

    state = create_state()

    change_parameter(
        state,
        raw_min_value=2,
        raw_max_value=6,
    )

    Policy.validate(state, PARAMETER_ID, raw_value)


# ------------------------------------------------------------------
# Enumeration dictionary validation
# ------------------------------------------------------------------


def test_missing_dictionary_resolver():

    state = create_state()

    state.dictionary_resolver = None

    with pytest.raises(HeatmiNotReadyError):

        Policy.validate(state, PARAMETER_ID, 5)


def test_missing_enum_dictionary():

    state = create_state()

    get_enum_dictionary(state).clear()

    with pytest.raises(HeatmiControlValidationError):

        Policy.validate(state, PARAMETER_ID, 5)


def test_empty_enum_dictionary():

    state = create_state()

    get_enum_dictionary(state)[ENUM_DICTIONARY_ID] = []

    with pytest.raises(HeatmiControlValidationError):

        Policy.validate(state, PARAMETER_ID, 5)


def test_missing_enum_value():

    state = create_state()

    dictionaries = get_enum_dictionary(state)

    dictionaries[ENUM_DICTIONARY_ID] = [
        item
        for item in dictionaries[ENUM_DICTIONARY_ID]
        if item.index != 5
    ]

    with pytest.raises(HeatmiControlValidationError):

        Policy.validate(state, PARAMETER_ID, 5)


def test_custom_enum_name_does_not_change_raw_value():

    state = create_state()

    dictionaries = get_enum_dictionary(state)

    dictionaries[ENUM_DICTIONARY_ID] = [
        replace(item, name="Custom curve name")
        if item.index == 5
        else item
        for item in dictionaries[ENUM_DICTIONARY_ID]
    ]

    Policy.validate(state, PARAMETER_ID, 5)


# ------------------------------------------------------------------
# Heating zone availability
# ------------------------------------------------------------------


def test_heating_zone_unavailable():

    state = create_state()

    state.get_zone.return_value.available = False

    with pytest.raises(HeatmiNotReadyError):

        Policy.validate(state, PARAMETER_ID, 5)


def test_heating_zone_without_data():

    state = create_state()

    state.get_zone.return_value.data = None

    with pytest.raises(HeatmiNotReadyError):

        Policy.validate(state, PARAMETER_ID, 5)


def test_heating_zone_from_previous_session():

    state = create_state()

    state.get_zone.return_value.session_id = 0

    with pytest.raises(HeatmiNotReadyError):

        Policy.validate(state, PARAMETER_ID, 5)


# ------------------------------------------------------------------
# Floor heating curves
# ------------------------------------------------------------------


@pytest.mark.parametrize("raw_value", FLOOR_CURVES)
def test_allowed_floor_heating_curve(raw_value):

    state = create_state(FLOOR_CURVES)

    rule = Policy.validate(state, PARAMETER_ID, raw_value)

    assert rule.parameter_id == PARAMETER_ID


@pytest.mark.parametrize("raw_value", range(9, 17))
def test_forbidden_floor_heating_curve(raw_value):

    state = create_state(FLOOR_CURVES)

    with pytest.raises(HeatmiControlValidationError):

        Policy.validate(state, PARAMETER_ID, raw_value)


# ------------------------------------------------------------------
# Radiator heating curves
# ------------------------------------------------------------------


@pytest.mark.parametrize("raw_value", RADIATOR_CURVES)
def test_allowed_radiator_heating_curve(raw_value):

    state = create_state(RADIATOR_CURVES)

    rule = Policy.validate(state, PARAMETER_ID, raw_value)

    assert rule.parameter_id == PARAMETER_ID


@pytest.mark.parametrize("raw_value", range(1, 9))
def test_forbidden_radiator_heating_curve(raw_value):

    state = create_state(RADIATOR_CURVES)

    with pytest.raises(HeatmiControlValidationError):

        Policy.validate(state, PARAMETER_ID, raw_value)


# ------------------------------------------------------------------
# Convector and unknown emitter
# ------------------------------------------------------------------


@pytest.mark.parametrize("raw_value", range(18))
def test_no_allowed_heating_curves(raw_value):

    state = create_state(())

    with pytest.raises(HeatmiControlValidationError):

        Policy.validate(state, PARAMETER_ID, raw_value)


# ------------------------------------------------------------------
# Runtime emitter changes
# ------------------------------------------------------------------


def test_emitter_change_is_respected():

    state = create_state(FLOOR_CURVES)

    Policy.validate(state, PARAMETER_ID, 5)

    state.get_allowed_heating_curves.return_value = RADIATOR_CURVES

    with pytest.raises(HeatmiControlValidationError):

        Policy.validate(state, PARAMETER_ID, 5)

    Policy.validate(state, PARAMETER_ID, 11)


def test_emitter_becomes_unknown():

    state = create_state(FLOOR_CURVES)

    Policy.validate(state, PARAMETER_ID, 5)

    state.get_allowed_heating_curves.return_value = ()

    with pytest.raises(HeatmiControlValidationError):

        Policy.validate(state, PARAMETER_ID, 5)


# ------------------------------------------------------------------
# State consistency
# ------------------------------------------------------------------


def test_validation_does_not_modify_parameter():

    state = create_state()

    original = state.get_parameter.return_value

    Policy.validate(state, PARAMETER_ID, 6)

    assert state.get_parameter.return_value == original
    assert original.raw_value == 5
    assert original.value == "L5"


def test_validation_does_not_modify_current_curve():

    state = create_state(RADIATOR_CURVES)

    original = state.get_parameter.return_value

    # The current curve L5 is incompatible with a radiator.
    # Validation must not change it automatically.

    Policy.validate(state, PARAMETER_ID, 11)

    assert state.get_parameter.return_value == original
    assert original.raw_value == 5
    assert original.value == "L5"


def test_validation_uses_current_parameter_limits():

    state = create_state()

    Policy.validate(state, PARAMETER_ID, 6)

    change_parameter(state, raw_max_value=5)

    with pytest.raises(HeatmiControlValidationError):

        Policy.validate(state, PARAMETER_ID, 6)