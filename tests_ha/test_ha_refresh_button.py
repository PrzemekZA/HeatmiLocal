"""Tests for the Heatmi configuration refresh button."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import EntityCategory

from custom_components.heatmi_local.button import HeatmiRefreshParametersButton
from custom_components.heatmi_local.const import CONF_DEVICE_ID

from test_ha_entities import get_entity_id, setup_entry, start_session


@pytest.fixture
async def button_entry(hass, device_data, runtime_mocks):
    entry = await setup_entry(hass, device_data)

    start_session(entry.runtime_data)

    await hass.async_block_till_done()

    return entry


@pytest.fixture
def refresh_button(button_entry):
    return HeatmiRefreshParametersButton(button_entry.runtime_data, button_entry)


async def test_registration(hass, button_entry):
    entity_id = get_entity_id(hass, button_entry, "button", "refresh_parameters")

    assert entity_id is not None

    registry = er.async_get(hass)
    entity = registry.async_get(entity_id)

    assert entity.unique_id == f"{button_entry.data[CONF_DEVICE_ID]}_refresh_parameters"
    assert entity.entity_category == EntityCategory.CONFIG
    assert entity.disabled_by is None

    state = hass.states.get(entity_id)

    assert state is not None
    assert state.state != "unavailable"


async def test_unavailable_before_connection(hass, device_data, runtime_mocks):
    entry = await setup_entry(hass, device_data)

    entity_id = get_entity_id(hass, entry, "button", "refresh_parameters")

    assert entity_id is not None
    assert hass.states.get(entity_id).state == "unavailable"


async def test_button_metadata(refresh_button):
    assert refresh_button.translation_key == "refresh_parameters"
    assert refresh_button.entity_category == EntityCategory.CONFIG
    assert refresh_button.entity_registry_enabled_default
    assert refresh_button.icon == "mdi:refresh"
    assert not refresh_button.should_poll


async def test_press(refresh_button, monkeypatch):
    refresh = AsyncMock()

    monkeypatch.setattr(refresh_button.coordinator.client, "refresh_all_parameter_groups", refresh)

    await refresh_button.async_press()

    refresh.assert_awaited_once_with()


async def test_press_service(hass, button_entry, monkeypatch):
    refresh = AsyncMock()

    monkeypatch.setattr(button_entry.runtime_data.client, "refresh_all_parameter_groups", refresh)

    entity_id = get_entity_id(hass, button_entry, "button", "refresh_parameters")

    await hass.services.async_call("button", "press", {"entity_id": entity_id}, blocking=True)

    refresh.assert_awaited_once_with()


async def test_press_unavailable(refresh_button, monkeypatch):
    refresh = AsyncMock()

    monkeypatch.setattr(refresh_button.coordinator.client, "refresh_all_parameter_groups", refresh)

    state = refresh_button.coordinator.state

    state.set_disconnected(state.session_id, "Test disconnect")

    with pytest.raises(HomeAssistantError, match="Heatmi is not available"):
        await refresh_button.async_press()

    refresh.assert_not_awaited()


async def test_refresh_error(refresh_button, monkeypatch):
    error = RuntimeError("Test refresh failure")
    refresh = AsyncMock(side_effect=error)

    monkeypatch.setattr(refresh_button.coordinator.client, "refresh_all_parameter_groups", refresh)

    with pytest.raises(HomeAssistantError, match="Heatmi operation failed") as result:
        await refresh_button.async_press()

    assert result.value.__cause__ is None
    assert result.value.__suppress_context__
    assert "Test refresh failure" not in str(result.value)

    refresh.assert_awaited_once_with()


async def test_refresh_cancellation(refresh_button, monkeypatch):
    refresh = AsyncMock(side_effect=asyncio.CancelledError)

    monkeypatch.setattr(refresh_button.coordinator.client, "refresh_all_parameter_groups", refresh)

    with pytest.raises(asyncio.CancelledError):
        await refresh_button.async_press()

    refresh.assert_awaited_once_with()


async def test_reconnect(hass, button_entry):
    coordinator = button_entry.runtime_data
    state = coordinator.state

    entity_id = get_entity_id(hass, button_entry, "button", "refresh_parameters")

    state.set_disconnected(state.session_id, "Test disconnect")

    await hass.async_block_till_done()

    assert hass.states.get(entity_id).state == "unavailable"

    start_session(coordinator)

    await hass.async_block_till_done()

    assert hass.states.get(entity_id).state != "unavailable"
    assert get_entity_id(hass, button_entry, "button", "refresh_parameters") == entity_id


async def test_reload(hass, button_entry):
    old_coordinator = button_entry.runtime_data

    entity_id = get_entity_id(hass, button_entry, "button", "refresh_parameters")

    assert await hass.config_entries.async_reload(button_entry.entry_id)

    await hass.async_block_till_done()

    assert button_entry.runtime_data is not old_coordinator
    assert not old_coordinator._listeners

    start_session(button_entry.runtime_data)

    await hass.async_block_till_done()

    assert get_entity_id(hass, button_entry, "button", "refresh_parameters") == entity_id

    registry = er.async_get(hass)

    entries = er.async_entries_for_config_entry(registry, button_entry.entry_id)

    assert sum(entity.entity_id.startswith("button.") for entity in entries) == 1


async def test_unload(hass, button_entry):
    coordinator = button_entry.runtime_data

    entity_id = get_entity_id(hass, button_entry, "button", "refresh_parameters")

    assert await hass.config_entries.async_unload(button_entry.entry_id)

    await hass.async_block_till_done()

    assert not coordinator._listeners

    state = hass.states.get(entity_id)

    if state is not None:
        assert state.state == "unavailable"
        assert state.attributes.get("restored") is True