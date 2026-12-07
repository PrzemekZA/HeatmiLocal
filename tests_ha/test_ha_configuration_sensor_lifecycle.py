
"""Integration tests for Heatmi configuration sensors."""

from dataclasses import replace

import pytest

from homeassistant.const import CONF_NAME
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import EntityCategory

from custom_components.heatmi_local.const import CONF_DEVICE_ID
from custom_components.heatmi_local.heatmi.decoders.configuration import (
    HeatPumpConfiguration,
    HeatPumpConfigurationParameter,
    HeatPumpEnumItem,
    HeatPumpParameterGroup,
)
from custom_components.heatmi_local.heatmi.dictionary import HeatmiDictionary
from custom_components.heatmi_local.heatmi.dictionary_overrides import HeatmiDictionaryOverrides
from custom_components.heatmi_local.heatmi.dictionary_resolver import HeatmiDictionaryResolver

from test_ha_entities import get_entity_id, setup_entry, start_session
from test_ha_sensor_lifecycle import get_registered_ids


TEMPERATURE_ID = 0x0200
ENUM_ID = 0x0201
DURATION_ID = 0x0202
SIGNED_ID = 0x0203
HIDDEN_ID = 0x0204
UNKNOWN_ID = 0x0205
SECOND_GROUP_ID = 0x0300

ENUM_NAMES = ["OFF", "Mode A", "Mode B"]


def parameters():
    """Build the first configuration parameter group."""

    return [
        HeatPumpConfigurationParameter(
            group_index=0,
            index=0,
            id=TEMPERATURE_ID,
            name="Configuration temperature",
            format=0x0101,
            raw_value=355,
            raw_min_value=200,
            raw_max_value=600,
            value=35.5,
            min_value=20.0,
            max_value=60.0,
            unit="°C",
        ),
        HeatPumpConfigurationParameter(
            group_index=0,
            index=1,
            id=ENUM_ID,
            name="Configuration mode",
            format=0x0043,
            raw_value=1,
            raw_min_value=0,
            raw_max_value=2,
            value="Mode A",
            min_value="OFF",
            max_value="Mode B",
        ),
        HeatPumpConfigurationParameter(
            group_index=0,
            index=2,
            id=DURATION_ID,
            name="Configuration duration",
            format=0x000D,
            raw_value=12,
            raw_min_value=0,
            raw_max_value=24,
            value=12,
            min_value=0,
            max_value=24,
            unit="h",
        ),
        HeatPumpConfigurationParameter(
            group_index=0,
            index=3,
            id=SIGNED_ID,
            name="Configuration correction",
            format=0x080F,
            raw_value=65533,
            value=-3,
        ),
        HeatPumpConfigurationParameter(
            group_index=0,
            index=4,
            id=HIDDEN_ID,
            name="Hidden parameter",
            format=0x0400,
            raw_value=5,
            value=5,
        ),
        HeatPumpConfigurationParameter(
            group_index=0,
            index=5,
            id=UNKNOWN_ID,
            name="Unknown parameter",
            format=0x001F,
            raw_value=0,
            value=0,
        ),
    ]


def second_group_parameters():
    """Build the second configuration parameter group."""

    return [
        HeatPumpConfigurationParameter(
            group_index=1,
            index=0,
            id=SECOND_GROUP_ID,
            name="Second group delay",
            format=0x000E,
            raw_value=15,
            raw_min_value=0,
            raw_max_value=60,
            value=15,
            min_value=0,
            max_value=60,
            unit="min",
        ),
    ]


def install_dictionary(entry, first_flags=0, second_flags=0):
    """Install real dictionary definitions."""

    device_id = entry.data[CONF_DEVICE_ID]

    dictionary = HeatmiDictionary(device_id=device_id)

    dictionary.update_configuration_definitions(
        HeatPumpConfiguration(
            groups=[
                HeatPumpParameterGroup(
                    index=0,
                    id=1,
                    name="Main configuration",
                    flags=first_flags,
                ),
                HeatPumpParameterGroup(
                    index=1,
                    id=2,
                    name="Additional configuration",
                    flags=second_flags,
                ),
            ],
            enum_dictionaries={
                0x23: [
                    HeatPumpEnumItem(
                        id=0x2300 + index,
                        dictionary_id=0x23,
                        index=index,
                        name=name,
                    )
                    for index, name in enumerate(ENUM_NAMES)
                ],
            },
        )
    )

    dictionary.update_parameter_group(0, parameters())
    dictionary.update_parameter_group(1, second_group_parameters())

    resolver = HeatmiDictionaryResolver(
        dictionary,
        HeatmiDictionaryOverrides(device_id=device_id),
    )

    entry.runtime_data.state.set_dictionary_resolver(resolver)

    return resolver


def publish_group(entry, group_index=0, changes=None):
    """Publish a complete configuration parameter report."""

    state = entry.runtime_data.state

    items = parameters() if group_index == 0 else second_group_parameters()

    changes = changes or {}

    items = [
        replace(parameter, **changes.get(parameter.id, {}))
        for parameter in items
    ]

    assert state.update_parameter_group(
        group_index,
        items,
        state.session_id,
    )


def sensor_id(hass, entry, parameter_id):
    """Return a registered configuration sensor entity ID."""

    return get_entity_id(
        hass,
        entry,
        "sensor",
        f"config_{parameter_id:04X}",
    )


def sensor_state(hass, entry, parameter_id):
    """Return the Home Assistant state of a configuration sensor."""

    entity_id = sensor_id(hass, entry, parameter_id)

    assert entity_id is not None

    result = hass.states.get(entity_id)

    assert result is not None

    return result


def publish_configuration(entry):
    """Initialize a session and publish both configuration groups."""

    start_session(entry.runtime_data)

    install_dictionary(entry)

    publish_group(entry, 0)
    publish_group(entry, 1)


@pytest.fixture
async def configuration_entry(hass, device_data, runtime_mocks):
    """Create an integration entry with configuration data."""

    entry = await setup_entry(hass, device_data)

    publish_configuration(entry)

    await hass.async_block_till_done()

    return entry


# ------------------------------------------------------------------
# Dynamic discovery
# ------------------------------------------------------------------


async def test_discovery_after_first_value(hass, device_data, runtime_mocks):

    entry = await setup_entry(hass, device_data)

    start_session(entry.runtime_data)

    install_dictionary(entry)

    await hass.async_block_till_done()

    assert sensor_id(hass, entry, TEMPERATURE_ID) is None
    assert sensor_id(hass, entry, ENUM_ID) is None
    assert sensor_id(hass, entry, SECOND_GROUP_ID) is None

    publish_group(entry, 0)

    await hass.async_block_till_done()

    assert sensor_state(hass, entry, TEMPERATURE_ID).state == "35.5"
    assert sensor_state(hass, entry, ENUM_ID).state == "Mode A"
    assert sensor_id(hass, entry, SECOND_GROUP_ID) is None

    publish_group(entry, 1)

    await hass.async_block_till_done()

    assert sensor_state(hass, entry, SECOND_GROUP_ID).state == "15"


async def test_zero_value_discovery(hass, configuration_entry):

    assert sensor_state(
        hass,
        configuration_entry,
        UNKNOWN_ID,
    ).state == "0"


async def test_hidden_parameter_not_registered(hass, configuration_entry):

    assert sensor_id(hass, configuration_entry, HIDDEN_ID) is None


async def test_hidden_group_not_registered(hass, device_data, runtime_mocks):

    entry = await setup_entry(hass, device_data)

    start_session(entry.runtime_data)

    install_dictionary(entry, second_flags=0x1000)

    publish_group(entry, 0)
    publish_group(entry, 1)

    await hass.async_block_till_done()

    assert sensor_id(hass, entry, TEMPERATURE_ID) is not None
    assert sensor_id(hass, entry, SECOND_GROUP_ID) is None


async def test_unknown_initial_enum(hass, device_data, runtime_mocks):

    entry = await setup_entry(hass, device_data)

    start_session(entry.runtime_data)

    install_dictionary(entry)

    publish_group(
        entry,
        changes={
            ENUM_ID: {
                "raw_value": 99,
                "value": "99",
            },
        },
    )

    await hass.async_block_till_done()

    assert sensor_id(hass, entry, ENUM_ID) is None

    publish_group(entry)

    await hass.async_block_till_done()

    assert sensor_state(hass, entry, ENUM_ID).state == "Mode A"


# ------------------------------------------------------------------
# Registration and metadata
# ------------------------------------------------------------------


async def test_registration(hass, configuration_entry):

    registry = er.async_get(hass)

    parameter_ids = (
        TEMPERATURE_ID,
        ENUM_ID,
        DURATION_ID,
        SIGNED_ID,
        UNKNOWN_ID,
        SECOND_GROUP_ID,
    )

    device_ids = set()

    for parameter_id in parameter_ids:

        entity_id = sensor_id(hass, configuration_entry, parameter_id)

        assert entity_id is not None

        entity = registry.async_get(entity_id)

        assert entity is not None

        assert entity.unique_id == (
            f"{configuration_entry.data[CONF_DEVICE_ID]}"
            f"_config_{parameter_id:04X}"
        )

        assert entity.entity_category == EntityCategory.DIAGNOSTIC
        assert entity.disabled_by is None

        device_ids.add(entity.device_id)

    assert len(device_ids) == 1
    assert None not in device_ids

    assert len(get_registered_ids(hass, configuration_entry)) == 6


async def test_temperature_metadata(hass, configuration_entry):

    result = sensor_state(hass, configuration_entry, TEMPERATURE_ID)

    assert result.state == "35.5"
    assert result.attributes["device_class"] == "temperature"
    assert result.attributes["unit_of_measurement"] == "°C"
    assert "state_class" not in result.attributes
    assert result.attributes["friendly_name"].endswith("Configuration temperature")


async def test_duration_metadata(hass, configuration_entry):

    first = sensor_state(hass, configuration_entry, DURATION_ID)
    second = sensor_state(hass, configuration_entry, SECOND_GROUP_ID)

    assert first.state == "12"
    assert first.attributes["device_class"] == "duration"
    assert first.attributes["unit_of_measurement"] == "h"

    assert second.state == "15"
    assert second.attributes["device_class"] == "duration"
    assert second.attributes["unit_of_measurement"] == "min"

    assert "state_class" not in first.attributes
    assert "state_class" not in second.attributes


async def test_enum_metadata(hass, configuration_entry):

    result = sensor_state(hass, configuration_entry, ENUM_ID)

    assert result.state == "Mode A"
    assert result.attributes["device_class"] == "enum"
    assert result.attributes["options"] == ENUM_NAMES
    assert "unit_of_measurement" not in result.attributes
    assert "state_class" not in result.attributes


async def test_signed_and_unknown_metadata(hass, configuration_entry):

    signed = sensor_state(hass, configuration_entry, SIGNED_ID)
    unknown = sensor_state(hass, configuration_entry, UNKNOWN_ID)

    assert signed.state == "-3"
    assert unknown.state == "0"

    for result in (signed, unknown):

        assert "unit_of_measurement" not in result.attributes
        assert "device_class" not in result.attributes
        assert "state_class" not in result.attributes


# ------------------------------------------------------------------
# Updates and recovery
# ------------------------------------------------------------------


async def test_external_updates(hass, configuration_entry):

    entry = configuration_entry

    before = get_registered_ids(hass, entry)

    for _ in range(3):

        publish_group(
            entry,
            changes={
                TEMPERATURE_ID: {
                    "raw_value": 425,
                    "value": 42.5,
                },
                ENUM_ID: {
                    "raw_value": 0,
                    "value": "OFF",
                },
            },
        )

        await hass.async_block_till_done()

    assert sensor_state(hass, entry, TEMPERATURE_ID).state == "42.5"
    assert sensor_state(hass, entry, ENUM_ID).state == "OFF"

    assert get_registered_ids(hass, entry) == before


async def test_unknown_enum_recovery(hass, configuration_entry):

    entry = configuration_entry

    entity_id = sensor_id(hass, entry, ENUM_ID)

    publish_group(
        entry,
        changes={
            ENUM_ID: {
                "raw_value": 99,
                "value": "99",
            },
        },
    )

    await hass.async_block_till_done()

    assert sensor_state(hass, entry, ENUM_ID).state == "unavailable"

    publish_group(entry)

    await hass.async_block_till_done()

    assert sensor_state(hass, entry, ENUM_ID).state == "Mode A"
    assert sensor_id(hass, entry, ENUM_ID) == entity_id


async def test_hidden_parameter_recovery(hass, configuration_entry):

    entry = configuration_entry

    entity_id = sensor_id(hass, entry, TEMPERATURE_ID)

    publish_group(
        entry,
        changes={
            TEMPERATURE_ID: {
                "format": 0x0501,
            },
        },
    )

    await hass.async_block_till_done()

    assert sensor_state(hass, entry, TEMPERATURE_ID).state == "unavailable"

    publish_group(entry)

    await hass.async_block_till_done()

    assert sensor_state(hass, entry, TEMPERATURE_ID).state == "35.5"
    assert sensor_id(hass, entry, TEMPERATURE_ID) == entity_id


async def test_previously_hidden_parameter_discovery(hass, configuration_entry):

    entry = configuration_entry

    assert sensor_id(hass, entry, HIDDEN_ID) is None

    publish_group(
        entry,
        changes={
            HIDDEN_ID: {
                "format": 0x0000,
            },
        },
    )

    await hass.async_block_till_done()

    assert sensor_state(hass, entry, HIDDEN_ID).state == "5"


async def test_group_error_isolation(hass, configuration_entry):

    entry = configuration_entry
    state = entry.runtime_data.state

    before = get_registered_ids(hass, entry)

    assert state.set_section_error(
        state.parameter_group_section(0),
        "Timeout",
        state.session_id,
    )

    await hass.async_block_till_done()

    assert sensor_state(hass, entry, TEMPERATURE_ID).state == "unavailable"
    assert sensor_state(hass, entry, ENUM_ID).state == "unavailable"
    assert sensor_state(hass, entry, SECOND_GROUP_ID).state == "15"

    publish_group(entry, 0)

    await hass.async_block_till_done()

    assert sensor_state(hass, entry, TEMPERATURE_ID).state == "35.5"
    assert sensor_state(hass, entry, ENUM_ID).state == "Mode A"

    assert get_registered_ids(hass, entry) == before


async def test_changed_data_type(hass, configuration_entry):

    entry = configuration_entry

    entity_id = sensor_id(hass, entry, TEMPERATURE_ID)

    publish_group(
        entry,
        changes={
            TEMPERATURE_ID: {
                "format": 0x000D,
                "raw_value": 12,
                "value": 12,
                "unit": "h",
            },
        },
    )

    await hass.async_block_till_done()

    assert sensor_state(hass, entry, TEMPERATURE_ID).state == "unavailable"

    publish_group(entry)

    await hass.async_block_till_done()

    assert sensor_state(hass, entry, TEMPERATURE_ID).state == "35.5"
    assert sensor_id(hass, entry, TEMPERATURE_ID) == entity_id


# ------------------------------------------------------------------
# Connection lifecycle
# ------------------------------------------------------------------


async def test_reconnect(hass, configuration_entry):

    entry = configuration_entry
    state = entry.runtime_data.state

    before = get_registered_ids(hass, entry)

    old_session = state.session_id

    assert state.set_disconnected(old_session)

    await hass.async_block_till_done()

    assert sensor_state(hass, entry, TEMPERATURE_ID).state == "unavailable"
    assert sensor_state(hass, entry, SECOND_GROUP_ID).state == "unavailable"

    start_session(entry.runtime_data)

    assert not state.update_parameter_group(
        0,
        parameters(),
        old_session,
    )

    await hass.async_block_till_done()

    assert sensor_state(hass, entry, TEMPERATURE_ID).state == "unavailable"

    publish_group(entry, 0)

    await hass.async_block_till_done()

    assert sensor_state(hass, entry, TEMPERATURE_ID).state == "35.5"
    assert sensor_state(hass, entry, SECOND_GROUP_ID).state == "unavailable"

    publish_group(entry, 1)

    await hass.async_block_till_done()

    assert sensor_state(hass, entry, SECOND_GROUP_ID).state == "15"

    assert get_registered_ids(hass, entry) == before


async def test_reload_and_unload(hass, configuration_entry):

    entry = configuration_entry

    before = get_registered_ids(hass, entry)

    old_coordinator = entry.runtime_data

    listener_count = len(old_coordinator._listeners)

    assert await hass.config_entries.async_reload(entry.entry_id)

    assert not old_coordinator._listeners

    publish_configuration(entry)

    await hass.async_block_till_done()

    assert get_registered_ids(hass, entry) == before

    coordinator = entry.runtime_data

    assert len(coordinator._listeners) == listener_count

    assert await hass.config_entries.async_unload(entry.entry_id)

    await hass.async_block_till_done()

    assert not coordinator._listeners


async def test_two_devices(hass, configuration_entry, device_data):

    first = configuration_entry

    data = dict(device_data)

    data.update({
        CONF_DEVICE_ID: "heatmi-test-002",
        CONF_NAME: "Heatmi Second",
    })

    second = await setup_entry(hass, data)

    publish_configuration(second)

    publish_group(
        second,
        changes={
            TEMPERATURE_ID: {
                "raw_value": 450,
                "value": 45.0,
            },
        },
    )

    await hass.async_block_till_done()

    assert sensor_id(hass, first, TEMPERATURE_ID) != sensor_id(hass, second, TEMPERATURE_ID)

    assert sensor_state(hass, first, TEMPERATURE_ID).state == "35.5"
    assert float(sensor_state(hass, second, TEMPERATURE_ID).state) == 45.0

    assert len(get_registered_ids(hass, first)) == 6
    assert len(get_registered_ids(hass, second)) == 6


async def test_custom_name_preserved_after_reload(hass, configuration_entry):
    entry = configuration_entry
    registry = er.async_get(hass)
    entity_id = sensor_id(hass, entry, TEMPERATURE_ID)
    registry.async_update_entity(entity_id, name="My configuration temperature")
    await hass.async_block_till_done()

    assert await hass.config_entries.async_reload(entry.entry_id)
    publish_configuration(entry)
    await hass.async_block_till_done()

    assert sensor_id(hass, entry, TEMPERATURE_ID) == entity_id
    assert registry.async_get(entity_id).name == "My configuration temperature"
    assert sensor_state(hass, entry, TEMPERATURE_ID).state == "35.5"


async def test_custom_entity_id_preserved_after_reload(hass, configuration_entry):
    entry = configuration_entry
    registry = er.async_get(hass)
    entity_id = sensor_id(hass, entry, TEMPERATURE_ID)
    new_id = "sensor.my_configuration_temperature"
    registry.async_update_entity(entity_id, new_entity_id=new_id)
    await hass.async_block_till_done()

    assert await hass.config_entries.async_reload(entry.entry_id)
    publish_configuration(entry)
    await hass.async_block_till_done()

    assert sensor_id(hass, entry, TEMPERATURE_ID) == new_id
    assert registry.async_get(entity_id) is None
    assert registry.async_get(new_id) is not None
    assert sensor_state(hass, entry, TEMPERATURE_ID).state == "35.5"


async def test_disable_and_enable_after_reload(hass, configuration_entry):
    entry = configuration_entry
    registry = er.async_get(hass)
    entity_id = sensor_id(hass, entry, TEMPERATURE_ID)
    before = get_registered_ids(hass, entry)
    registry.async_update_entity(entity_id, disabled_by=er.RegistryEntryDisabler.USER)
    await hass.async_block_till_done()

    assert await hass.config_entries.async_reload(entry.entry_id)
    publish_configuration(entry)
    await hass.async_block_till_done()

    assert registry.async_get(entity_id).disabled_by == er.RegistryEntryDisabler.USER
    assert hass.states.get(entity_id) is None
    assert get_registered_ids(hass, entry) == before
    assert sensor_state(hass, entry, ENUM_ID).state == "Mode A"

    registry.async_update_entity(entity_id, disabled_by=None)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_reload(entry.entry_id)
    publish_configuration(entry)
    await hass.async_block_till_done()

    assert registry.async_get(entity_id).disabled_by is None
    assert sensor_id(hass, entry, TEMPERATURE_ID) == entity_id
    assert sensor_state(hass, entry, TEMPERATURE_ID).state == "35.5"
    assert get_registered_ids(hass, entry) == before
