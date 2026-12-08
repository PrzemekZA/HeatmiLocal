
"""Tests for Heatmi Home Assistant entities."""

from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

from homeassistant.components.climate.const import ClimateEntityFeature, HVACMode
from homeassistant.components.water_heater import WaterHeaterEntityFeature
from homeassistant.const import CONF_NAME
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.heatmi_local.climate import HeatmiClimateEntity
from custom_components.heatmi_local.const import CONF_DEVICE_ID, DOMAIN
from custom_components.heatmi_local.heatmi.decoders.basic import (
    HeatingEmitterType,
    HeatPumpBasicState,
    HeatPumpDhwState,
    HeatPumpZoneState,
)
from custom_components.heatmi_local.water_heater import HeatmiWaterHeaterEntity


def create_zone(zone_number=1, **changes):
    """Create sample heating zone data."""

    zone = HeatPumpZoneState(
        dps_id=106 if zone_number == 1 else 108,
        zone_number=zone_number,
        enabled=True,
        target_temperature=30,
        min_temperature=20,
        max_temperature=45,
        measured_temperature=32.5,
        heating_emitter_type=HeatingEmitterType.FLOOR_HEATING,
        heating_active=True,
        raw_data=bytes(244),
    )

    return replace(zone, **changes)


def create_dhw(**changes):
    """Create sample domestic hot water data."""

    dhw = HeatPumpDhwState(
        dps_id=110,
        enabled=True,
        target_temperature=50,
        min_temperature=30,
        max_temperature=60,
        current_temperature=43.2,
        heating_active=True,
        raw_data=bytes(244),
    )

    return replace(dhw, **changes)


def create_entry(hass, data):
    """Create a Heatmi configuration entry."""

    entry = MockConfigEntry(
        domain=DOMAIN,
        title=data[CONF_NAME],
        data=data,
        unique_id=data[CONF_DEVICE_ID],
    )

    entry.add_to_hass(hass)

    return entry


async def setup_entry(hass, data):
    """Set up a Heatmi configuration entry."""

    entry = create_entry(hass, data)

    assert await hass.config_entries.async_setup(entry.entry_id)

    await hass.async_block_till_done()

    return entry


def publish_basic(coordinator, **sections):
    """Publish a basic DPS report in the current session."""

    state = coordinator.state

    state.update_basic(
        HeatPumpBasicState(**sections),
        state.session_id,
    )


def start_session(coordinator, **sections):
    """Start a ready communication session with sample data."""

    state = coordinator.state
    session_id = state.start_session()

    publish_basic(coordinator, **sections)

    state.set_ready(session_id)

    return session_id


def get_entity_id(hass, entry, platform, key):
    """Find a registered Heatmi entity."""

    registry = er.async_get(hass)

    return registry.async_get_entity_id(
        platform,
        DOMAIN,
        f"{entry.data[CONF_DEVICE_ID]}_{key}",
    )


@pytest.fixture
async def ready_entry(hass, device_data, runtime_mocks):
    """Create a running integration with all basic sections."""

    entry = await setup_entry(hass, device_data)

    start_session(
        entry.runtime_data,
        zone1=create_zone(1),
        zone2=create_zone(2),
        dhw=create_dhw(),
    )

    await hass.async_block_till_done()

    return entry


@pytest.fixture
def climate_entity(ready_entry):
    """Create a climate entity for direct control tests."""

    return HeatmiClimateEntity(
        ready_entry.runtime_data,
        ready_entry,
        1,
    )


@pytest.fixture
def dhw_entity(ready_entry):
    """Create a water heater entity for direct control tests."""

    return HeatmiWaterHeaterEntity(
        ready_entry.runtime_data,
        ready_entry,
    )


async def test_no_entities_before_data(
    hass,
    device_data,
    runtime_mocks,
):
    entry = await setup_entry(hass, device_data)

    assert get_entity_id(hass, entry, "climate", "zone1") is None
    assert get_entity_id(hass, entry, "climate", "zone2") is None
    assert get_entity_id(hass, entry, "water_heater", "dhw") is None


async def test_dynamic_entity_discovery(
    hass,
    device_data,
    runtime_mocks,
):
    entry = await setup_entry(hass, device_data)
    coordinator = entry.runtime_data

    start_session(
        coordinator,
        zone1=create_zone(1),
        dhw=create_dhw(),
    )

    await hass.async_block_till_done()

    assert get_entity_id(hass, entry, "climate", "zone1") is not None
    assert get_entity_id(hass, entry, "water_heater", "dhw") is not None
    assert get_entity_id(hass, entry, "climate", "zone2") is None

    publish_basic(coordinator, zone2=create_zone(2))

    await hass.async_block_till_done()

    assert get_entity_id(hass, entry, "climate", "zone2") is not None


async def test_no_duplicate_entities(hass, ready_entry):
    coordinator = ready_entry.runtime_data
    registry = er.async_get(hass)

    before = er.async_entries_for_config_entry(
        registry,
        ready_entry.entry_id,
    )

    assert len(before) == 11

    for _ in range(5):

        publish_basic(
            coordinator,
            zone1=create_zone(1),
            zone2=create_zone(2),
            dhw=create_dhw(),
        )

    await hass.async_block_till_done()

    after = er.async_entries_for_config_entry(
        registry,
        ready_entry.entry_id,
    )

    assert len(after) == 11

    assert {item.entity_id for item in before} == {
        item.entity_id for item in after
    }


async def test_entities_share_device(hass, ready_entry):
    entity_registry = er.async_get(hass)
    device_registry = dr.async_get(hass)

    entities = er.async_entries_for_config_entry(
        entity_registry,
        ready_entry.entry_id,
    )

    devices = dr.async_entries_for_config_entry(
        device_registry,
        ready_entry.entry_id,
    )

    assert len(entities) == 11
    assert len(devices) == 1

    assert all(
        entity.device_id == devices[0].id
        for entity in entities
    )

    assert (
        DOMAIN,
        ready_entry.data[CONF_DEVICE_ID],
    ) in devices[0].identifiers


async def test_climate_initial_state(hass, ready_entry):
    entity_id = get_entity_id(
        hass, ready_entry, "climate", "zone1"
    )

    state = hass.states.get(entity_id)

    assert state is not None
    assert state.state == HVACMode.HEAT
    assert state.attributes["temperature"] == 30
    assert state.attributes.get("current_temperature") is None
    assert state.attributes["min_temp"] == 20
    assert state.attributes["max_temp"] == 45


async def test_dhw_initial_state(hass, ready_entry):
    entity_id = get_entity_id(
        hass, ready_entry, "water_heater", "dhw"
    )

    state = hass.states.get(entity_id)

    assert state is not None
    assert state.state == "on"
    assert state.attributes["temperature"] == 50
    assert state.attributes["current_temperature"] == 43.2
    assert state.attributes["min_temp"] == 30
    assert state.attributes["max_temp"] == 60


async def test_external_zone_update(hass, ready_entry):
    coordinator = ready_entry.runtime_data

    entity_id = get_entity_id(
        hass, ready_entry, "climate", "zone1"
    )

    publish_basic(
        coordinator,
        zone1=create_zone(
            enabled=False,
            target_temperature=34,
        ),
    )

    await hass.async_block_till_done()

    state = hass.states.get(entity_id)

    assert state.state == HVACMode.OFF
    assert state.attributes["temperature"] == 34


async def test_external_dhw_update(hass, ready_entry):
    coordinator = ready_entry.runtime_data

    entity_id = get_entity_id(
        hass, ready_entry, "water_heater", "dhw"
    )

    publish_basic(
        coordinator,
        dhw=create_dhw(
            enabled=False,
            target_temperature=55,
            current_temperature=48.5,
        ),
    )

    await hass.async_block_till_done()

    state = hass.states.get(entity_id)

    assert state.state == "off"
    assert state.attributes["temperature"] == 55
    assert state.attributes["current_temperature"] == 48.5


async def test_zone_temperatures_are_independent(hass, ready_entry):
    coordinator = ready_entry.runtime_data

    zone1_id = get_entity_id(
        hass, ready_entry, "climate", "zone1"
    )

    zone2_id = get_entity_id(
        hass, ready_entry, "climate", "zone2"
    )

    publish_basic(
        coordinator,
        zone2=create_zone(2, target_temperature=38),
    )

    await hass.async_block_till_done()

    assert hass.states.get(zone1_id).attributes["temperature"] == 30
    assert hass.states.get(zone2_id).attributes["temperature"] == 38


async def test_disconnect_and_reconnect(hass, ready_entry):
    coordinator = ready_entry.runtime_data
    state = coordinator.state

    entity_ids = [
        get_entity_id(hass, ready_entry, "climate", "zone1"),
        get_entity_id(hass, ready_entry, "climate", "zone2"),
        get_entity_id(hass, ready_entry, "water_heater", "dhw"),
    ]

    state.set_disconnected(
        state.session_id,
        "Connection lost",
        reconnecting=True,
    )

    await hass.async_block_till_done()

    for entity_id in entity_ids:
        assert hass.states.get(entity_id).state == "unavailable"

    session_id = state.start_session()

    publish_basic(
        coordinator,
        zone1=create_zone(),
        dhw=create_dhw(),
    )

    await hass.async_block_till_done()

    for entity_id in entity_ids:
        assert hass.states.get(entity_id).state == "unavailable"

    state.set_ready(session_id)

    await hass.async_block_till_done()

    assert hass.states.get(entity_ids[0]).state == HVACMode.HEAT
    assert hass.states.get(entity_ids[1]).state == "unavailable"
    assert hass.states.get(entity_ids[2]).state == "on"

    publish_basic(coordinator, zone2=create_zone(2))

    await hass.async_block_till_done()

    assert hass.states.get(entity_ids[1]).state == HVACMode.HEAT


async def test_unknown_enabled_state(hass, ready_entry):
    coordinator = ready_entry.runtime_data

    publish_basic(
        coordinator,
        zone1=create_zone(enabled=None),
        dhw=create_dhw(enabled=None),
    )

    await hass.async_block_till_done()

    zone_id = get_entity_id(
        hass, ready_entry, "climate", "zone1"
    )

    dhw_id = get_entity_id(
        hass, ready_entry, "water_heater", "dhw"
    )

    assert hass.states.get(zone_id).state == "unavailable"
    assert hass.states.get(dhw_id).state == "unavailable"


async def test_climate_heating_curve_features(hass, ready_entry):
    coordinator = ready_entry.runtime_data

    entity_id = get_entity_id(
        hass, ready_entry, "climate", "zone1"
    )

    state = hass.states.get(entity_id)

    assert state.attributes["supported_features"] & ClimateEntityFeature.TARGET_TEMPERATURE

    publish_basic(
        coordinator,
        zone1=create_zone(
            target_temperature=32,
            min_temperature=32,
            max_temperature=32,
        ),
    )

    await hass.async_block_till_done()

    state = hass.states.get(entity_id)

    assert not state.attributes["supported_features"] & ClimateEntityFeature.TARGET_TEMPERATURE
    assert state.attributes["target_water_temperature"] == 32
    assert state.attributes["manual_temperature_available"] is False
    assert state.attributes["supported_features"] & ClimateEntityFeature.TURN_ON
    assert state.attributes["supported_features"] & ClimateEntityFeature.TURN_OFF

    publish_basic(coordinator, zone1=create_zone())

    await hass.async_block_till_done()

    state = hass.states.get(entity_id)

    assert state.attributes["supported_features"] & ClimateEntityFeature.TARGET_TEMPERATURE


async def test_dhw_fixed_temperature_features(hass, ready_entry):
    coordinator = ready_entry.runtime_data

    entity_id = get_entity_id(
        hass, ready_entry, "water_heater", "dhw"
    )

    publish_basic(
        coordinator,
        dhw=create_dhw(
            min_temperature=50,
            max_temperature=50,
        ),
    )

    await hass.async_block_till_done()

    state = hass.states.get(entity_id)

    assert not state.attributes["supported_features"] & WaterHeaterEntityFeature.TARGET_TEMPERATURE
    assert state.attributes["supported_features"] & WaterHeaterEntityFeature.OPERATION_MODE


@pytest.mark.parametrize(
    ("mode", "enabled"),
    [
        (HVACMode.HEAT, True),
        (HVACMode.OFF, False),
    ],
)
async def test_climate_set_mode(
    climate_entity,
    monkeypatch,
    mode,
    enabled,
):
    command = AsyncMock()

    monkeypatch.setattr(
        climate_entity.coordinator.client,
        "set_zone_enabled",
        command,
    )

    await climate_entity.async_set_hvac_mode(mode)

    command.assert_awaited_once_with(1, enabled)


@pytest.mark.parametrize("zone_number", [1, 2])
async def test_climate_set_temperature(
    ready_entry,
    monkeypatch,
    zone_number,
):
    coordinator = ready_entry.runtime_data

    entity = HeatmiClimateEntity(
        coordinator,
        ready_entry,
        zone_number,
    )

    command = AsyncMock()

    monkeypatch.setattr(
        coordinator.client,
        "set_zone_temperature",
        command,
    )

    await entity.async_set_temperature(temperature=35.0)

    command.assert_awaited_once_with(zone_number, 35)

    assert entity._reported_target_temperature == 30


async def test_climate_combined_control(
    climate_entity,
    monkeypatch,
):
    command = AsyncMock()

    monkeypatch.setattr(
        climate_entity.coordinator.client,
        "set_zone",
        command,
    )

    await climate_entity.async_set_temperature(
        temperature=35,
        hvac_mode=HVACMode.HEAT,
    )

    command.assert_awaited_once_with(1, True, 35)


@pytest.mark.parametrize(
    "temperature",
    [
        19,
        46,
        30.5,
        True,
        False,
        "30",
        float("nan"),
        float("inf"),
        float("-inf"),
    ],
)
async def test_climate_invalid_temperature(
    climate_entity,
    monkeypatch,
    temperature,
):
    command = AsyncMock()

    monkeypatch.setattr(
        climate_entity.coordinator.client,
        "set_zone_temperature",
        command,
    )

    with pytest.raises(HomeAssistantError):
        await climate_entity.async_set_temperature(
            temperature=temperature,
        )

    command.assert_not_awaited()


async def test_climate_invalid_mode(
    climate_entity,
    monkeypatch,
):
    command = AsyncMock()

    monkeypatch.setattr(
        climate_entity.coordinator.client,
        "set_zone_enabled",
        command,
    )

    with pytest.raises(HomeAssistantError):
        await climate_entity.async_set_hvac_mode(HVACMode.COOL)

    command.assert_not_awaited()


async def test_climate_curve_blocks_temperature(
    climate_entity,
    monkeypatch,
):
    coordinator = climate_entity.coordinator

    publish_basic(
        coordinator,
        zone1=create_zone(
            min_temperature=30,
            max_temperature=30,
        ),
    )

    command = AsyncMock()

    monkeypatch.setattr(
        coordinator.client,
        "set_zone_temperature",
        command,
    )

    with pytest.raises(HomeAssistantError):
        await climate_entity.async_set_temperature(
            temperature=30,
        )

    command.assert_not_awaited()


@pytest.mark.parametrize(
    ("mode", "enabled"),
    [
        ("on", True),
        ("off", False),
    ],
)
async def test_dhw_set_mode(
    dhw_entity,
    monkeypatch,
    mode,
    enabled,
):
    command = AsyncMock()

    monkeypatch.setattr(
        dhw_entity.coordinator.client,
        "set_dhw_enabled",
        command,
    )

    await dhw_entity.async_set_operation_mode(mode)

    command.assert_awaited_once_with(enabled)


async def test_dhw_set_temperature(
    dhw_entity,
    monkeypatch,
):
    command = AsyncMock()

    monkeypatch.setattr(
        dhw_entity.coordinator.client,
        "set_dhw_temperature",
        command,
    )

    await dhw_entity.async_set_temperature(
        temperature=55.0,
    )

    command.assert_awaited_once_with(55)

    assert dhw_entity._reported_target_temperature == 50


async def test_dhw_combined_control(
    dhw_entity,
    monkeypatch,
):
    command = AsyncMock()

    monkeypatch.setattr(
        dhw_entity.coordinator.client,
        "set_dhw",
        command,
    )

    await dhw_entity.async_set_temperature(
        temperature=55,
        operation_mode="on",
    )

    command.assert_awaited_once_with(True, 55)


@pytest.mark.parametrize(
    "temperature",
    [
        29,
        61,
        50.5,
        True,
        False,
        "50",
        float("nan"),
        float("inf"),
        float("-inf"),
    ],
)
async def test_dhw_invalid_temperature(
    dhw_entity,
    monkeypatch,
    temperature,
):
    command = AsyncMock()

    monkeypatch.setattr(
        dhw_entity.coordinator.client,
        "set_dhw_temperature",
        command,
    )

    with pytest.raises(HomeAssistantError):
        await dhw_entity.async_set_temperature(
            temperature=temperature,
        )

    command.assert_not_awaited()


async def test_dhw_invalid_mode(dhw_entity, monkeypatch):
    command = AsyncMock()

    monkeypatch.setattr(
        dhw_entity.coordinator.client,
        "set_dhw_enabled",
        command,
    )

    with pytest.raises(HomeAssistantError):
        await dhw_entity.async_set_operation_mode("boost")

    command.assert_not_awaited()


async def test_climate_unavailable_control(
    climate_entity,
    monkeypatch,
):
    coordinator = climate_entity.coordinator

    coordinator.state.set_disconnected(
        coordinator.state.session_id,
    )

    command = AsyncMock()

    monkeypatch.setattr(
        coordinator.client,
        "set_zone_enabled",
        command,
    )

    with pytest.raises(HomeAssistantError):
        await climate_entity.async_turn_on()

    command.assert_not_awaited()


async def test_dhw_unavailable_control(
    dhw_entity,
    monkeypatch,
):
    coordinator = dhw_entity.coordinator

    coordinator.state.set_disconnected(
        coordinator.state.session_id,
    )

    command = AsyncMock()

    monkeypatch.setattr(
        coordinator.client,
        "set_dhw_enabled",
        command,
    )

    with pytest.raises(HomeAssistantError):
        await dhw_entity.async_turn_on()

    command.assert_not_awaited()


async def test_climate_control_error(
    climate_entity,
    monkeypatch,
):
    command = AsyncMock(
        side_effect=TimeoutError("Confirmation timeout")
    )

    monkeypatch.setattr(
        climate_entity.coordinator.client,
        "set_zone_temperature",
        command,
    )

    with pytest.raises(HomeAssistantError) as error:
        await climate_entity.async_set_temperature(
            temperature=35,
        )

    assert error.value.__cause__ is None
    assert error.value.__suppress_context__
    assert climate_entity._reported_target_temperature == 30


async def test_dhw_control_error(
    dhw_entity,
    monkeypatch,
):
    command = AsyncMock(
        side_effect=TimeoutError("Confirmation timeout")
    )

    monkeypatch.setattr(
        dhw_entity.coordinator.client,
        "set_dhw_temperature",
        command,
    )

    with pytest.raises(HomeAssistantError) as error:
        await dhw_entity.async_set_temperature(
            temperature=55,
        )

    assert error.value.__cause__ is None
    assert error.value.__suppress_context__
    assert dhw_entity._reported_target_temperature == 50


async def test_climate_service_call(
    hass,
    ready_entry,
    monkeypatch,
):
    coordinator = ready_entry.runtime_data

    command = AsyncMock()

    monkeypatch.setattr(
        coordinator.client,
        "set_zone_temperature",
        command,
    )

    entity_id = get_entity_id(
        hass, ready_entry, "climate", "zone1"
    )

    await hass.services.async_call(
        "climate",
        "set_temperature",
        {
            "entity_id": entity_id,
            "temperature": 35,
        },
        blocking=True,
    )

    command.assert_awaited_once_with(1, 35)


async def test_dhw_service_call(
    hass,
    ready_entry,
    monkeypatch,
):
    coordinator = ready_entry.runtime_data

    command = AsyncMock()

    monkeypatch.setattr(
        coordinator.client,
        "set_dhw_temperature",
        command,
    )

    entity_id = get_entity_id(
        hass, ready_entry, "water_heater", "dhw"
    )

    await hass.services.async_call(
        "water_heater",
        "set_temperature",
        {
            "entity_id": entity_id,
            "temperature": 55,
        },
        blocking=True,
    )

    command.assert_awaited_once_with(55)


async def test_entity_cleanup_on_unload(hass, ready_entry):
    coordinator = ready_entry.runtime_data

    entity_ids = [
        get_entity_id(hass, ready_entry, "climate", "zone1"),
        get_entity_id(hass, ready_entry, "climate", "zone2"),
        get_entity_id(hass, ready_entry, "water_heater", "dhw"),
        get_entity_id(hass, ready_entry, "button", "refresh_parameters"),
    ]

    assert await hass.config_entries.async_unload(
        ready_entry.entry_id,
    )

    await hass.async_block_till_done()

    assert not coordinator.is_running
    assert not coordinator._listeners

    for entity_id in entity_ids:

        state = hass.states.get(entity_id)

        assert state is None or state.state == "unavailable"


async def test_entity_ids_preserved_after_reload(
    hass,
    ready_entry,
):
    old_ids = [
        get_entity_id(hass, ready_entry, "climate", "zone1"),
        get_entity_id(hass, ready_entry, "climate", "zone2"),
        get_entity_id(hass, ready_entry, "water_heater", "dhw"),
        get_entity_id(hass, ready_entry, "button", "refresh_parameters"),
    ]

    old_coordinator = ready_entry.runtime_data

    assert await hass.config_entries.async_reload(
        ready_entry.entry_id,
    )

    coordinator = ready_entry.runtime_data

    assert coordinator is not old_coordinator
    assert not old_coordinator._listeners

    start_session(
        coordinator,
        zone1=create_zone(1),
        zone2=create_zone(2),
        dhw=create_dhw(),
    )

    await hass.async_block_till_done()

    new_ids = [
        get_entity_id(hass, ready_entry, "climate", "zone1"),
        get_entity_id(hass, ready_entry, "climate", "zone2"),
        get_entity_id(hass, ready_entry, "water_heater", "dhw"),
        get_entity_id(hass, ready_entry, "button", "refresh_parameters"),
    ]

    assert old_ids == new_ids

    for entity_id in new_ids:
        assert hass.states.get(entity_id).state != "unavailable"


async def test_multiple_devices_entity_isolation(
    hass,
    device_data,
    ready_entry,
):
    second_data = dict(device_data)

    second_data[CONF_DEVICE_ID] = "heatmi-test-002"
    second_data[CONF_NAME] = "Heatmi Second"

    second_entry = await setup_entry(hass, second_data)

    start_session(
        second_entry.runtime_data,
        zone1=create_zone(target_temperature=40),
        dhw=create_dhw(target_temperature=55),
    )

    await hass.async_block_till_done()

    first_zone = get_entity_id(
        hass, ready_entry, "climate", "zone1"
    )

    second_zone = get_entity_id(
        hass, second_entry, "climate", "zone1"
    )

    assert first_zone != second_zone

    assert hass.states.get(first_zone).attributes["temperature"] == 30
    assert hass.states.get(second_zone).attributes["temperature"] == 40

    assert await hass.config_entries.async_unload(
        ready_entry.entry_id,
    )

    await hass.async_block_till_done()

    assert second_entry.runtime_data.is_running
    assert hass.states.get(second_zone).state == HVACMode.HEAT
    assert hass.states.get(second_zone).attributes["temperature"] == 40
