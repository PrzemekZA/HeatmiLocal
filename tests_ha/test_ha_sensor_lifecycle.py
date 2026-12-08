
"""Tests for Heatmi entity lifecycle and device isolation."""

from dataclasses import replace

import pytest

from homeassistant.const import CONF_NAME
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.heatmi_local.const import CONF_DEVICE_ID, DOMAIN

from test_ha_entities import (
    create_dhw,
    create_zone,
    get_entity_id,
    publish_basic,
    setup_entry,
    start_session,
)
from test_ha_module_status_sensors import (
    create_module_parameters,
    publish_module,
)
from test_ha_system_status_sensors import (
    create_system_parameters,
    publish_system,
)


def publish_all_data(entry):
    """Publish all supported sections in a new session."""

    start_session(
        entry.runtime_data,
        zone1=create_zone(1),
        zone2=create_zone(2),
        dhw=create_dhw(),
    )

    publish_system(entry, create_system_parameters())
    publish_module(entry, create_module_parameters())


def get_registry_entries(hass, entry):
    """Return all registered entities for a configuration entry."""

    return er.async_entries_for_config_entry(
        er.async_get(hass),
        entry.entry_id,
    )


def get_registered_ids(hass, entry):
    """Return unique IDs and entity IDs for a configuration entry."""

    return {
        entity.unique_id: entity.entity_id
        for entity in get_registry_entries(hass, entry)
    }


def get_platform_counts(hass, entry):
    """Count registered entities by Home Assistant domain."""

    counts = {}

    for entity in get_registry_entries(hass, entry):

        domain = entity.entity_id.split(".", 1)[0]

        counts[domain] = counts.get(domain, 0) + 1

    return counts


@pytest.fixture
async def full_entry(hass, device_data, runtime_mocks):
    """Create a Heatmi integration with all available data."""

    entry = await setup_entry(hass, device_data)

    publish_all_data(entry)

    await hass.async_block_till_done()

    return entry


async def test_all_platforms_coexist(hass, full_entry):

    counts = get_platform_counts(hass, full_entry)

    assert counts == {
        "climate": 2,
        "water_heater": 1,
        "sensor": 39,
        "binary_sensor": 3,
        "button": 1,
    }

    assert sum(counts.values()) == 46


async def test_all_entities_share_one_device(hass, full_entry):

    devices = dr.async_entries_for_config_entry(
        dr.async_get(hass),
        full_entry.entry_id,
    )

    entities = get_registry_entries(hass, full_entry)

    assert len(devices) == 1
    assert len(entities) == 46

    device = devices[0]

    assert (
        DOMAIN,
        full_entry.data[CONF_DEVICE_ID],
    ) in device.identifiers

    assert all(
        entity.device_id == device.id
        for entity in entities
    )


async def test_all_entities_enabled_by_default(hass, full_entry):

    entities = get_registry_entries(hass, full_entry)

    assert len(entities) == 46

    for entity in entities:

        assert entity.disabled_by is None

        state = hass.states.get(entity.entity_id)

        assert state is not None
        assert state.state != "unavailable"


async def test_all_unique_ids_are_distinct(hass, full_entry):

    entities = get_registry_entries(hass, full_entry)

    unique_ids = {
        entity.unique_id
        for entity in entities
    }

    assert len(unique_ids) == 46

    prefix = f"{full_entry.data[CONF_DEVICE_ID]}_"

    assert all(
        unique_id.startswith(prefix)
        for unique_id in unique_ids
    )


async def test_repeated_reports_do_not_duplicate_entities(
    hass,
    full_entry,
):
    before = get_registered_ids(hass, full_entry)

    for _ in range(5):

        publish_basic(
            full_entry.runtime_data,
            zone1=create_zone(1),
            zone2=create_zone(2),
            dhw=create_dhw(),
        )

        publish_system(full_entry, create_system_parameters())
        publish_module(full_entry, create_module_parameters())

    await hass.async_block_till_done()

    after = get_registered_ids(hass, full_entry)

    assert len(after) == 46
    assert before == after


async def test_system_error_does_not_affect_other_platforms(
    hass,
    full_entry,
):
    state = full_entry.runtime_data.state

    assert state.set_section_error(
        "system_status",
        "System status timeout",
        state.session_id,
    )

    await hass.async_block_till_done()

    prefix = f"{full_entry.data[CONF_DEVICE_ID]}_sys_"

    for entity in get_registry_entries(hass, full_entry):

        entity_state = hass.states.get(entity.entity_id)

        assert entity_state is not None

        if entity.unique_id.startswith(prefix):
            assert entity_state.state == "unavailable"
        else:
            assert entity_state.state != "unavailable"

    publish_system(full_entry, create_system_parameters())

    await hass.async_block_till_done()

    for entity in get_registry_entries(hass, full_entry):
        assert hass.states.get(entity.entity_id).state != "unavailable"


async def test_module_error_does_not_affect_other_platforms(
    hass,
    full_entry,
):
    state = full_entry.runtime_data.state

    assert state.set_section_error(
        "module_status",
        "Module status timeout",
        state.session_id,
    )

    await hass.async_block_till_done()

    prefix = f"{full_entry.data[CONF_DEVICE_ID]}_module_"

    for entity in get_registry_entries(hass, full_entry):

        entity_state = hass.states.get(entity.entity_id)

        assert entity_state is not None

        if entity.unique_id.startswith(prefix):
            assert entity_state.state == "unavailable"
        else:
            assert entity_state.state != "unavailable"

    publish_module(full_entry, create_module_parameters())

    await hass.async_block_till_done()

    for entity in get_registry_entries(hass, full_entry):
        assert hass.states.get(entity.entity_id).state != "unavailable"


async def test_data_entities_unavailable_after_disconnect(
    hass,
    full_entry,
):
    state = full_entry.runtime_data.state

    registered_ids = get_registered_ids(hass, full_entry)

    state.set_disconnected(
        state.session_id,
        "Connection lost",
        reconnecting=True,
    )

    await hass.async_block_till_done()

    assert len(registered_ids) == 46

    for unique_id, entity_id in registered_ids.items():

        entity_state = hass.states.get(entity_id)

        assert entity_state is not None
        assert entity_state.state == ("reconnecting" if unique_id.endswith("_connection_status") else "unavailable")

    assert get_registered_ids(hass, full_entry) == registered_ids


async def test_sections_recover_independently(hass, full_entry):

    coordinator = full_entry.runtime_data
    state = coordinator.state

    registered_ids = get_registered_ids(hass, full_entry)

    state.set_disconnected(
        state.session_id,
        "Connection lost",
        reconnecting=True,
    )

    session_id = state.start_session()

    publish_basic(
        coordinator,
        zone1=create_zone(1),
        zone2=create_zone(2),
        dhw=create_dhw(),
    )

    state.set_ready(session_id)

    await hass.async_block_till_done()

    device_id = full_entry.data[CONF_DEVICE_ID]

    system_prefix = f"{device_id}_sys_"
    module_prefix = f"{device_id}_module_"

    for unique_id, entity_id in registered_ids.items():

        entity_state = hass.states.get(entity_id)

        if unique_id.startswith((system_prefix, module_prefix)):
            assert entity_state.state == "unavailable"
        else:
            assert entity_state.state != "unavailable"

    publish_system(full_entry, create_system_parameters())

    await hass.async_block_till_done()

    for unique_id, entity_id in registered_ids.items():

        entity_state = hass.states.get(entity_id)

        if unique_id.startswith(module_prefix):
            assert entity_state.state == "unavailable"
        else:
            assert entity_state.state != "unavailable"

    publish_module(full_entry, create_module_parameters())

    await hass.async_block_till_done()

    for entity_id in registered_ids.values():
        assert hass.states.get(entity_id).state != "unavailable"

    assert get_registered_ids(hass, full_entry) == registered_ids


async def test_all_entity_ids_preserved_after_reload(
    hass,
    full_entry,
):
    before = get_registered_ids(hass, full_entry)

    old_coordinator = full_entry.runtime_data

    assert await hass.config_entries.async_reload(
        full_entry.entry_id
    )

    assert full_entry.runtime_data is not old_coordinator
    assert not old_coordinator._listeners

    publish_all_data(full_entry)

    await hass.async_block_till_done()

    after = get_registered_ids(hass, full_entry)

    assert len(after) == 46
    assert before == after

    for entity_id in after.values():
        assert hass.states.get(entity_id).state != "unavailable"


@pytest.mark.parametrize(
    ("platform", "key"),
    [
        ("climate", "zone1"),
        ("water_heater", "dhw"),
        ("sensor", "dhw_temperature"),
        ("sensor", "sys_001"),
        ("sensor", "module_016D"),
        ("binary_sensor", "zone1_heating_active"),
        ("button", "refresh_parameters"),
    ],
)
async def test_custom_entity_name_preserved_after_reload(
    hass,
    full_entry,
    platform,
    key,
):
    registry = er.async_get(hass)

    entity_id = get_entity_id(
        hass, full_entry, platform, key
    )

    assert entity_id is not None

    custom_name = "My custom Heatmi entity"

    registry.async_update_entity(
        entity_id,
        name=custom_name,
    )

    assert await hass.config_entries.async_reload(
        full_entry.entry_id
    )

    publish_all_data(full_entry)

    await hass.async_block_till_done()

    entity = registry.async_get(entity_id)

    assert entity is not None
    assert entity.name == custom_name

    assert get_entity_id(
        hass, full_entry, platform, key
    ) == entity_id


@pytest.mark.parametrize(
    ("platform", "key"),
    [
        ("sensor", "dhw_temperature"),
        ("sensor", "sys_001"),
        ("sensor", "module_016D"),
        ("binary_sensor", "zone1_heating_active"),
        ("button", "refresh_parameters"),
    ],
)
async def test_custom_entity_id_preserved_after_reload(
    hass,
    full_entry,
    platform,
    key,
):
    registry = er.async_get(hass)

    entity_id = get_entity_id(
        hass, full_entry, platform, key
    )

    assert entity_id is not None

    new_entity_id = f"{platform}.my_custom_heatmi_entity"

    registry.async_update_entity(
        entity_id,
        new_entity_id=new_entity_id,
    )

    await hass.async_block_till_done()

    assert await hass.config_entries.async_reload(
        full_entry.entry_id
    )

    publish_all_data(full_entry)

    await hass.async_block_till_done()

    assert get_entity_id(
        hass, full_entry, platform, key
    ) == new_entity_id

    assert registry.async_get(entity_id) is None
    assert registry.async_get(new_entity_id) is not None

    assert hass.states.get(new_entity_id) is not None


@pytest.mark.parametrize(
    ("platform", "key"),
    [
        ("sensor", "dhw_temperature"),
        ("sensor", "sys_001"),
        ("sensor", "module_016D"),
        ("binary_sensor", "zone1_heating_active"),
        ("button", "refresh_parameters"),
    ],
)
async def test_user_disabled_entity_preserved_after_reload(
    hass,
    full_entry,
    platform,
    key,
):
    registry = er.async_get(hass)

    entity_id = get_entity_id(
        hass, full_entry, platform, key
    )

    assert entity_id is not None

    registry.async_update_entity(
        entity_id,
        disabled_by=er.RegistryEntryDisabler.USER,
    )

    await hass.async_block_till_done()

    assert await hass.config_entries.async_reload(
        full_entry.entry_id
    )

    publish_all_data(full_entry)

    await hass.async_block_till_done()

    entity = registry.async_get(entity_id)

    assert entity is not None
    assert entity.disabled_by == er.RegistryEntryDisabler.USER

    assert hass.states.get(entity_id) is None

    assert len(get_registry_entries(hass, full_entry)) == 46

    for other in get_registry_entries(hass, full_entry):

        if other.entity_id != entity_id:
            assert other.disabled_by is None


async def test_user_disabled_entity_can_be_enabled_again(
    hass,
    full_entry,
):
    registry = er.async_get(hass)

    entity_id = get_entity_id(
        hass, full_entry, "sensor", "module_016D"
    )

    assert entity_id is not None

    registry.async_update_entity(
        entity_id,
        disabled_by=er.RegistryEntryDisabler.USER,
    )

    await hass.async_block_till_done()

    assert await hass.config_entries.async_reload(
        full_entry.entry_id
    )

    publish_all_data(full_entry)

    await hass.async_block_till_done()

    assert hass.states.get(entity_id) is None

    registry.async_update_entity(
        entity_id,
        disabled_by=None,
    )

    await hass.async_block_till_done()

    assert await hass.config_entries.async_reload(
        full_entry.entry_id
    )

    publish_all_data(full_entry)

    await hass.async_block_till_done()

    entity = registry.async_get(entity_id)

    assert entity is not None
    assert entity.disabled_by is None

    state = hass.states.get(entity_id)

    assert state is not None
    assert float(state.state) == pytest.approx(1380)


async def test_all_listeners_removed_after_unload(
    hass,
    full_entry,
):
    coordinator = full_entry.runtime_data

    registered_ids = get_registered_ids(hass, full_entry)

    assert coordinator.is_running
    assert coordinator._listeners

    assert await hass.config_entries.async_unload(
        full_entry.entry_id
    )

    await hass.async_block_till_done()

    assert not coordinator.is_running
    assert not coordinator._listeners

    for entity_id in registered_ids.values():

        state = hass.states.get(entity_id)

        assert state is None or state.state == "unavailable"


async def test_repeated_reload_does_not_accumulate_listeners(
    hass,
    full_entry,
):
    expected_count = len(
        full_entry.runtime_data._listeners
    )

    assert expected_count > 0

    for _ in range(3):

        old_coordinator = full_entry.runtime_data

        assert await hass.config_entries.async_reload(
            full_entry.entry_id
        )

        assert not old_coordinator.is_running
        assert not old_coordinator._listeners

        publish_all_data(full_entry)

        await hass.async_block_till_done()

        assert len(
            full_entry.runtime_data._listeners
        ) == expected_count

        assert len(
            get_registry_entries(hass, full_entry)
        ) == 46


@pytest.fixture
async def second_full_entry(hass, device_data, full_entry):
    """Create a second independent Heatmi device."""

    second_data = dict(device_data)

    second_data[CONF_DEVICE_ID] = "heatmi-test-002"
    second_data[CONF_NAME] = "Heatmi Second"

    entry = await setup_entry(hass, second_data)

    publish_all_data(entry)

    await hass.async_block_till_done()

    return entry


async def test_two_devices_have_independent_entities(
    hass,
    full_entry,
    second_full_entry,
):
    first_ids = get_registered_ids(hass, full_entry)
    second_ids = get_registered_ids(hass, second_full_entry)

    assert len(first_ids) == 46
    assert len(second_ids) == 46

    assert not set(first_ids).intersection(second_ids)

    assert not set(first_ids.values()).intersection(
        second_ids.values()
    )

    first_devices = dr.async_entries_for_config_entry(
        dr.async_get(hass),
        full_entry.entry_id,
    )

    second_devices = dr.async_entries_for_config_entry(
        dr.async_get(hass),
        second_full_entry.entry_id,
    )

    assert len(first_devices) == 1
    assert len(second_devices) == 1

    assert first_devices[0].id != second_devices[0].id


async def test_two_devices_have_independent_sensor_values(
    hass,
    full_entry,
    second_full_entry,
):
    publish_basic(
        second_full_entry.runtime_data,
        dhw=create_dhw(current_temperature=52.5),
    )

    system_parameters = [
        replace(parameter, raw_value=245, value=24.5)
        if parameter.index == 1
        else parameter
        for parameter in create_system_parameters()
    ]

    publish_system(second_full_entry, system_parameters)

    module_parameters = [
        replace(parameter, raw_value=1500, numeric_value=1500)
        if parameter.id == 0x016D
        else parameter
        for parameter in create_module_parameters()
    ]

    publish_module(second_full_entry, module_parameters)

    await hass.async_block_till_done()

    expected = (
        ("dhw_temperature", 43.2, 52.5),
        ("sys_001", 21.6, 24.5),
        ("module_016D", 1380, 1500),
    )

    for key, first_value, second_value in expected:

        first_id = get_entity_id(
            hass, full_entry, "sensor", key
        )

        second_id = get_entity_id(
            hass, second_full_entry, "sensor", key
        )

        assert first_id != second_id

        assert float(
            hass.states.get(first_id).state
        ) == pytest.approx(first_value)

        assert float(
            hass.states.get(second_id).state
        ) == pytest.approx(second_value)


async def test_disconnect_does_not_affect_second_device(
    hass,
    full_entry,
    second_full_entry,
):
    state = full_entry.runtime_data.state

    state.set_disconnected(
        state.session_id,
        "Connection lost",
        reconnecting=True,
    )

    await hass.async_block_till_done()

    for entity in get_registry_entries(hass, full_entry):
        assert hass.states.get(entity.entity_id).state == ("reconnecting" if entity.unique_id.endswith("_connection_status") else "unavailable")

    for entity in get_registry_entries(hass, second_full_entry):
        assert hass.states.get(entity.entity_id).state != "unavailable"


async def test_unload_does_not_affect_second_device(
    hass,
    full_entry,
    second_full_entry,
):
    second_ids = get_registered_ids(
        hass, second_full_entry
    )

    assert await hass.config_entries.async_unload(
        full_entry.entry_id
    )

    await hass.async_block_till_done()

    assert second_full_entry.runtime_data.is_running

    assert get_registered_ids(
        hass, second_full_entry
    ) == second_ids

    for entity_id in second_ids.values():

        state = hass.states.get(entity_id)

        assert state is not None
        assert state.state != "unavailable"
