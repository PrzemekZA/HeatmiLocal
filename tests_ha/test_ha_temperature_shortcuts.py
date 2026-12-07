"""Temperature shortcuts: validation, durable storage and WebSocket integration."""

from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component

from custom_components.heatmi_local.temperature_shortcuts import (
    DATA_KEY,
    TemperatureShortcuts,
    async_setup_shortcuts,
    validate_shortcuts,
)
from test_ha_configuration_select_lifecycle import install_dictionary, publish_group
from test_ha_entities import create_dhw, create_zone, get_entity_id, setup_entry, start_session


@pytest.fixture
async def shortcuts_entry(hass, device_data, runtime_mocks):
    entry = await setup_entry(hass, device_data)
    start_session(entry.runtime_data, zone1=create_zone(1), zone2=create_zone(2), dhw=create_dhw())
    install_dictionary(entry)
    publish_group(entry, first=0, second=0)
    await hass.async_block_till_done()
    return entry


@pytest.mark.parametrize("values", [None, "45", [True], [45.5], ["45"], [45, 45], [19], [61], list(range(20, 33))])
def test_invalid_shortcuts(values):
    with pytest.raises(ValueError):
        validate_shortcuts(values, [], 20, 60)


def test_preserve_old_shortcuts_when_range_changes():
    assert validate_shortcuts([25, 30], [30, 25], 31, 31) == [25, 30]
    assert validate_shortcuts([30, 32], [25, 30], 31, 45) == [30, 32]
    assert validate_shortcuts([], [25, 30], None, None) == []
    with pytest.raises(ValueError):
        validate_shortcuts([25, 33], [25], 31, 31)
    with pytest.raises(ValueError):
        validate_shortcuts([40], [], None, 60)


async def test_storage_isolation_and_conflict(hass):
    manager = TemperatureShortcuts(hass)
    persisted_data = {}

    async def write(data):
        persisted_data.clear()
        persisted_data.update(data)

    manager.store = Mock(async_load=AsyncMock(side_effect=lambda: dict(persisted_data)), async_save=AsyncMock(side_effect=write))
    assert await manager.get("entry:zone1") == []
    assert await manager.save("entry:zone1", [30, 25], [], 20, 45) == [30, 25]
    assert await manager.save("entry:dhw", [45, 55], [], 20, 60) == [45, 55]
    assert await manager.get("entry:zone2") == []
    assert await manager.get("other:zone1") == []
    with pytest.raises(ValueError):
        await manager.save("entry:zone1", [31], [], 20, 45)
    assert await manager.get("entry:zone1") == [30, 25]
    persisted = manager.store.async_save.await_args.args[0]
    fresh = TemperatureShortcuts(hass)
    fresh.store = Mock(async_load=AsyncMock(return_value=persisted))
    assert await fresh.get("entry:zone1") == [30, 25]
    assert await fresh.get("entry:dhw") == [45, 55]


async def test_failed_write_does_not_replace_loaded_values(hass):
    manager = TemperatureShortcuts(hass)
    manager.store = Mock(async_load=AsyncMock(return_value={"entry:dhw": [50]}), async_save=AsyncMock(side_effect=OSError))
    with pytest.raises(OSError):
        await manager.save("entry:dhw", [55], [50], 20, 60)
    assert await manager.get("entry:dhw") == [50]


async def test_silent_store_failure_detected(hass):
    manager = TemperatureShortcuts(hass)
    manager.store = Mock(async_load=AsyncMock(return_value={"entry:dhw": [50]}), async_save=AsyncMock())
    with pytest.raises(OSError):
        await manager.save("entry:dhw", [55], [50], 20, 60)
    assert await manager.get("entry:dhw") == [50]


async def test_websocket_api_and_entity_rename(hass, hass_ws_client, shortcuts_entry, monkeypatch):
    assert await async_setup_component(hass, "websocket_api", {})
    async_setup_shortcuts(hass)
    manager = hass.data[DATA_KEY]
    # Use HA's real storage implementation and reload it through a fresh manager below.
    client = await hass_ws_client(hass)
    dhw = get_entity_id(hass, shortcuts_entry, "water_heater", "dhw")
    zone = get_entity_id(hass, shortcuts_entry, "climate", "zone1")
    command = AsyncMock()
    monkeypatch.setattr(shortcuts_entry.runtime_data.client, "set_dhw_temperature", command)

    async def send(msg_id, kind, entity_id, **kwargs):
        await client.send_json({"id": msg_id, "type": f"heatmi_local/shortcuts/{kind}", "entity_id": entity_id, **kwargs})
        return await client.receive_json()

    assert (await send(1, "get", dhw))["result"] == []
    response = await send(2, "save", dhw, values=[45, 50], expected=[])
    assert response["success"] is True
    assert response["result"] == [45, 50]
    assert (await send(3, "get", zone))["result"] == []
    assert not (await send(4, "save", dhw, values=[99], expected=[45, 50]))["success"]
    assert not (await send(5, "save", dhw, values=[55], expected=[]))["success"]
    assert not (await send(6, "get", "sensor.other"))["success"]
    assert (await send(7, "get", dhw))["result"] == [45, 50]
    command.assert_not_awaited()
    fresh = TemperatureShortcuts(hass)
    assert await fresh.get(f"{shortcuts_entry.entry_id}:dhw") == [45, 50]
    assert await manager.get(f"{shortcuts_entry.entry_id}:zone1") == []
    # Configuration is keyed by entry and thermostat role, not entity_id.
    registry = er.async_get(hass)
    new_id = "water_heater.heatmi_renamed_dhw"
    registry.async_update_entity(dhw, new_entity_id=new_id)
    await hass.async_block_till_done()
    assert (await send(8, "get", new_id))["result"] == [45, 50]
