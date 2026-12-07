"""Tests for Heatmi Home Assistant configuration select controls."""

import asyncio
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from homeassistant.exceptions import HomeAssistantError

from custom_components.heatmi_local.heatmi.decoders.configuration import (
    HeatPumpConfiguration,
    HeatPumpConfigurationParameter,
    HeatPumpEnumItem,
)
from custom_components.heatmi_local.heatmi.decoders.basic import (
    HeatingEmitterType,
)
from custom_components.heatmi_local.heatmi.exceptions import (
    HeatmiControlConfirmationError,
    HeatmiControlValidationError,
    HeatmiNotReadyError,
)
from custom_components.heatmi_local.select import HeatmiConfigurationSelect

from test_ha_entities import (
    create_zone,
    publish_basic,
    setup_entry,
    start_session,
)


ZONE1_PARAMETER_ID = 0x01B5
ZONE2_PARAMETER_ID = 0x01B7
ENUM_DICTIONARY_ID = 0x23

FLOOR_OPTIONS = ["OFF", *[f"L{i}" for i in range(1, 9)], "#9"]
RADIATOR_OPTIONS = ["OFF", *[f"H{i}" for i in range(1, 9)], "#9"]


def create_parameter(zone_number, raw_value=5, **changes):
    """Create a sample heating curve parameter."""

    names = FLOOR_OPTIONS[:-1] + RADIATOR_OPTIONS[1:]

    parameter = HeatPumpConfigurationParameter(
        group_index=0,
        index=26 if zone_number == 1 else 28,
        id=ZONE1_PARAMETER_ID if zone_number == 1 else ZONE2_PARAMETER_ID,
        name=f"Zone {zone_number} heating curve",
        format=0x0043,
        raw_value=raw_value,
        raw_min_value=0,
        raw_max_value=17,
        value=names[raw_value],
        min_value="OFF",
        max_value="#9",
    )

    return replace(parameter, **changes)


@pytest.fixture
async def configuration_selects(hass, device_data, runtime_mocks, monkeypatch):
    """Create two configuration selects without registering the platform."""

    entry = await setup_entry(hass, device_data)
    coordinator = entry.runtime_data
    state = coordinator.state

    start_session(
        coordinator,
        zone1=create_zone(1),
        zone2=create_zone(2),
    )

    parameters = {
        ZONE1_PARAMETER_ID: create_parameter(1),
        ZONE2_PARAMETER_ID: create_parameter(2),
    }

    names = FLOOR_OPTIONS[:-1] + RADIATOR_OPTIONS[1:]

    items = [
        HeatPumpEnumItem(
            id=0x2300 + index,
            dictionary_id=ENUM_DICTIONARY_ID,
            index=index,
            name=name,
        )
        for index, name in enumerate(names)
    ]

    configuration = HeatPumpConfiguration(
        enum_dictionaries={
            ENUM_DICTIONARY_ID: items,
        },
    )

    resolver = Mock()

    resolver.dictionary = SimpleNamespace(
        configuration=SimpleNamespace(
            configuration=configuration,
        ),
    )

    resolver.get_configuration_enum_name.side_effect = (
        lambda dictionary_id, index, original_name: original_name
    )

    group = SimpleNamespace(
        available=True,
        session_id=state.session_id,
        data=tuple(parameters.values()),
    )

    def get_parameter(group_index, parameter_index):
        """Return a parameter by its protocol position."""

        for parameter in parameters.values():

            if (
                parameter.group_index == group_index
                and parameter.index == parameter_index
            ):
                return parameter

        return None

    monkeypatch.setattr(
        type(state),
        "dictionary_resolver",
        property(lambda self: resolver),
    )

    monkeypatch.setattr(
        state,
        "get_parameter_by_id",
        lambda parameter_id, available_only=True: (
            parameters.get(parameter_id)
            if group.available or not available_only
            else None
        ),
    )

    monkeypatch.setattr(state, "get_parameter", get_parameter)
    monkeypatch.setattr(state, "get_parameter_group", lambda index: group)
    monkeypatch.setattr(state, "is_parameter_group_visible", lambda index: True)

    zone1 = HeatmiConfigurationSelect(
        coordinator,
        entry,
        parameters[ZONE1_PARAMETER_ID],
    )

    zone2 = HeatmiConfigurationSelect(
        coordinator,
        entry,
        parameters[ZONE2_PARAMETER_ID],
    )

    command = AsyncMock()

    monkeypatch.setattr(coordinator.client, "set_parameter", command)

    return SimpleNamespace(
        coordinator=coordinator,
        state=state,
        zone1=zone1,
        zone2=zone2,
        parameters=parameters,
        group=group,
        command=command,
        resolver=resolver,
    )


def update_parameter(context, zone_number, raw_value=5, **changes):
    """Simulate an updated parameter report."""

    parameter = create_parameter(zone_number, raw_value, **changes)

    context.parameters[parameter.id] = parameter
    context.group.data = tuple(context.parameters.values())

    return parameter


# ------------------------------------------------------------------
# Initial state
# ------------------------------------------------------------------


def test_initial_options(configuration_selects):

    context = configuration_selects

    assert context.zone1.available
    assert context.zone2.available

    assert context.zone1.options == FLOOR_OPTIONS
    assert context.zone2.options == FLOOR_OPTIONS

    assert context.zone1.current_option == "L5"
    assert context.zone2.current_option == "L5"


# ------------------------------------------------------------------
# Control requests
# ------------------------------------------------------------------


@pytest.mark.parametrize(
    "zone_number, parameter_id",
    [
        (1, ZONE1_PARAMETER_ID),
        (2, ZONE2_PARAMETER_ID),
    ],
)
@pytest.mark.parametrize(
    "option, raw_value",
    [
        ("OFF", 0),
        ("L1", 1),
        ("L6", 6),
        ("L8", 8),
        ("#9", 17),
    ],
)
async def test_select_option(
    configuration_selects,
    zone_number,
    parameter_id,
    option,
    raw_value,
):

    context = configuration_selects

    entity = context.zone1 if zone_number == 1 else context.zone2

    await entity.async_select_option(option)

    context.command.assert_awaited_once_with(parameter_id, raw_value)

    assert entity.current_option == "L5"


@pytest.mark.parametrize("zone_number", [1, 2])
async def test_radiator_curve_control(configuration_selects, zone_number):

    context = configuration_selects

    zone = create_zone(
        zone_number,
        heating_emitter_type=HeatingEmitterType.RADIATOR,
    )

    publish_basic(
        context.coordinator,
        **{f"zone{zone_number}": zone},
    )

    entity = context.zone1 if zone_number == 1 else context.zone2

    assert entity.options == RADIATOR_OPTIONS

    await entity.async_select_option("H3")

    context.command.assert_awaited_once_with(entity.parameter_id, 11)


async def test_independent_zone_control(configuration_selects):

    context = configuration_selects

    await context.zone1.async_select_option("L6")
    await context.zone2.async_select_option("L8")

    assert context.command.await_count == 2

    assert context.command.await_args_list[0].args == (
        ZONE1_PARAMETER_ID,
        6,
    )

    assert context.command.await_args_list[1].args == (
        ZONE2_PARAMETER_ID,
        8,
    )

    assert context.zone1.current_option == "L5"
    assert context.zone2.current_option == "L5"


# ------------------------------------------------------------------
# Invalid options and dynamic restrictions
# ------------------------------------------------------------------


@pytest.mark.parametrize(
    "option",
    [
        "Unknown",
        "H1",
        "H8",
        "",
        "5",
        "l5",
        " L5 ",
        None,
    ],
)
async def test_invalid_option(configuration_selects, option):

    context = configuration_selects

    with pytest.raises(HomeAssistantError):
        await context.zone1.async_select_option(option)

    context.command.assert_not_awaited()


async def test_emitter_change_before_write(configuration_selects):

    context = configuration_selects

    assert "L6" in context.zone1.options

    publish_basic(
        context.coordinator,
        zone1=create_zone(
            1,
            heating_emitter_type=HeatingEmitterType.RADIATOR,
        ),
    )

    assert "L6" not in context.zone1.options

    with pytest.raises(HomeAssistantError):
        await context.zone1.async_select_option("L6")

    context.command.assert_not_awaited()


async def test_parameter_limits_change_before_write(configuration_selects):

    context = configuration_selects

    assert "L8" in context.zone1.options

    update_parameter(context, 1, raw_max_value=6)

    assert "L8" not in context.zone1.options

    with pytest.raises(HomeAssistantError):
        await context.zone1.async_select_option("L8")

    context.command.assert_not_awaited()


@pytest.mark.parametrize(
    "emitter_type",
    [
        HeatingEmitterType.CONVECTOR,
        None,
    ],
)
async def test_unsupported_emitter(configuration_selects, emitter_type):

    context = configuration_selects

    publish_basic(
        context.coordinator,
        zone1=create_zone(
            1,
            heating_emitter_type=emitter_type,
        ),
    )

    assert not context.zone1.available
    assert context.zone1.options == []

    with pytest.raises(HomeAssistantError):
        await context.zone1.async_select_option("OFF")

    context.command.assert_not_awaited()

    assert context.zone2.available


@pytest.mark.parametrize("parameter_format", [0x0443, 0x0843, 0x0C43])
async def test_parameter_not_writable(configuration_selects, parameter_format):

    context = configuration_selects

    update_parameter(context, 1, format=parameter_format)

    assert not context.zone1.available

    with pytest.raises(HomeAssistantError):
        await context.zone1.async_select_option("L6")

    context.command.assert_not_awaited()


async def test_unavailable_parameter_group(configuration_selects):

    context = configuration_selects

    context.group.available = False

    assert not context.zone1.available

    with pytest.raises(HomeAssistantError):
        await context.zone1.async_select_option("L6")

    context.command.assert_not_awaited()


async def test_disconnected_control(configuration_selects):

    context = configuration_selects

    context.state.set_disconnected(context.state.session_id)

    assert not context.zone1.available
    assert not context.zone2.available

    with pytest.raises(HomeAssistantError):
        await context.zone1.async_select_option("L6")

    context.command.assert_not_awaited()


# ------------------------------------------------------------------
# Confirmed state and non-optimistic updates
# ------------------------------------------------------------------


async def test_no_optimistic_update(configuration_selects):

    context = configuration_selects

    await context.zone1.async_select_option("L6")

    assert context.zone1.current_option == "L5"
    assert context.zone2.current_option == "L5"

    update_parameter(context, 1, raw_value=6)

    assert context.zone1.current_option == "L6"
    assert context.zone2.current_option == "L5"


async def test_confirmed_update_during_command(configuration_selects):

    context = configuration_selects

    async def confirm(parameter_id, raw_value):

        assert parameter_id == ZONE1_PARAMETER_ID
        assert context.zone1.current_option == "L5"

        update_parameter(context, 1, raw_value=raw_value)

    context.command.side_effect = confirm

    await context.zone1.async_select_option("L7")

    assert context.zone1.current_option == "L7"
    assert context.zone2.current_option == "L5"


async def test_pending_write_does_not_change_state(configuration_selects):

    context = configuration_selects

    started = asyncio.Event()
    release = asyncio.Event()

    async def confirm(parameter_id, raw_value):

        started.set()

        await release.wait()

        update_parameter(context, 1, raw_value=raw_value)

    context.command.side_effect = confirm

    task = asyncio.create_task(
        context.zone1.async_select_option("L6")
    )

    try:

        await asyncio.wait_for(started.wait(), timeout=2)

        assert not task.done()
        assert context.zone1.current_option == "L5"
        assert context.zone2.current_option == "L5"

    finally:

        release.set()

        await asyncio.wait_for(task, timeout=2)

    assert context.zone1.current_option == "L6"


def test_external_parameter_update(configuration_selects):

    context = configuration_selects

    update_parameter(context, 2, raw_value=8)

    assert context.zone1.current_option == "L5"
    assert context.zone2.current_option == "L8"

    context.command.assert_not_awaited()


def test_incompatible_reported_curve(configuration_selects):

    context = configuration_selects

    publish_basic(
        context.coordinator,
        zone1=create_zone(
            1,
            heating_emitter_type=HeatingEmitterType.RADIATOR,
        ),
    )

    assert context.zone1.available
    assert context.zone1.current_option is None

    attributes = context.zone1.extra_state_attributes

    assert attributes["reported_option"] == "L5"
    assert attributes["current_value_allowed"] is False
    assert attributes["allowed_raw_values"] == [0, *range(9, 18)]

    context.command.assert_not_awaited()


# ------------------------------------------------------------------
# Error handling
# ------------------------------------------------------------------


@pytest.mark.parametrize(
    "error_type",
    [
        TimeoutError,
        HeatmiControlConfirmationError,
        HeatmiControlValidationError,
        HeatmiNotReadyError,
    ],
)
async def test_control_error(configuration_selects, error_type):

    context = configuration_selects

    original_error = error_type("Control failed")

    context.command.side_effect = original_error

    with pytest.raises(HomeAssistantError) as error:
        await context.zone1.async_select_option("L6")

    assert error.value.__cause__ is None
    assert error.value.__suppress_context__

    assert context.zone1.current_option == "L5"
    assert context.zone2.current_option == "L5"


async def test_rejected_queued_write(configuration_selects):

    context = configuration_selects

    async def reject(parameter_id, raw_value):

        publish_basic(
            context.coordinator,
            zone1=create_zone(
                1,
                heating_emitter_type=HeatingEmitterType.RADIATOR,
            ),
        )

        raise HeatmiControlValidationError("Heating curve no longer allowed")

    context.command.side_effect = reject

    with pytest.raises(HomeAssistantError) as error:
        await context.zone1.async_select_option("L6")

    assert error.value.__cause__ is None
    assert error.value.__suppress_context__

    assert context.zone1.current_option is None
    assert context.zone1.options == RADIATOR_OPTIONS
    assert context.zone2.current_option == "L5"

    assert context.parameters[ZONE1_PARAMETER_ID].raw_value == 5


async def test_failed_confirmation_preserves_reported_value(
    configuration_selects,
):

    context = configuration_selects

    async def reject(parameter_id, raw_value):

        update_parameter(context, 1, raw_value=7)

        raise HeatmiControlConfirmationError("Unexpected confirmed value")

    context.command.side_effect = reject

    with pytest.raises(HomeAssistantError):
        await context.zone1.async_select_option("L6")

    assert context.zone1.current_option == "L7"
    assert context.zone2.current_option == "L5"


async def test_failed_write_does_not_block_other_zone(configuration_selects):

    context = configuration_selects

    context.command.side_effect = [
        HeatmiControlConfirmationError("Confirmation failed"),
        None,
    ]

    with pytest.raises(HomeAssistantError):
        await context.zone1.async_select_option("L6")

    await context.zone2.async_select_option("L8")

    assert context.command.await_count == 2

    assert context.command.await_args_list[1].args == (
        ZONE2_PARAMETER_ID,
        8,
    )