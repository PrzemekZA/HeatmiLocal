"""Regression coverage for config-entry ownership and persistent user data.

The HA runtime is real; no test contacts a physical heat pump.
"""

import asyncio
from unittest.mock import AsyncMock

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT, EVENT_HOMEASSISTANT_STOP
from homeassistant.helpers import entity_registry as er, issue_registry as ir

from custom_components import heatmi_local
from custom_components.heatmi_local.const import CONF_DEVICE_ID, CONF_LOCAL_KEY, CONF_SYSTEM_STATUS_INTERVAL, DOMAIN
from custom_components.heatmi_local.heatmi.client import HeatmiClient
from custom_components.heatmi_local.heatmi.dictionary import HeatmiDictionary
from custom_components.heatmi_local.heatmi.dictionary_overrides import HeatmiDictionaryOverrides, HeatmiDictionarySection
from custom_components.heatmi_local.settings import async_update_dictionary_issue
from custom_components.heatmi_local.temperature_shortcuts import TemperatureShortcuts
from test_ha_entities import create_dhw, create_entry, create_zone, get_entity_id, setup_entry, start_session


# The shared runtime_mocks fixture replaces these methods. The persistence test
# restores the actual disk-loading/start/stop methods and stubs only the worker.
_CLIENT_START = HeatmiClient.start
_CLIENT_STOP = HeatmiClient.stop


async def test_shutdown_stops_only_current_runtimes_after_reload(hass, device_data, runtime_mocks, monkeypatch):
    first = await setup_entry(hass, device_data)
    second = await setup_entry(hass, {**device_data, CONF_DEVICE_ID: "heatmi-test-002", CONF_NAME: "Heatmi Second",
                                      CONF_HOST: "192.168.1.101"})
    old = first.runtime_data
    assert await hass.config_entries.async_reload(first.entry_id)
    await hass.async_block_till_done()
    current = first.runtime_data
    other = second.runtime_data
    assert current is not old and not old.is_running
    assert current.is_running and other.is_running
    assert runtime_mocks["client_stop"].await_count == 1
    assert runtime_mocks["scheduler_stop"].await_count == 1

    old_stop = AsyncMock(wraps=old.async_stop)
    monkeypatch.setattr(old, "async_stop", old_stop)

    # Exercise HA's actual event bus, rather than calling the coordinator directly.
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await hass.async_block_till_done()
    assert not current.is_running and not other.is_running
    old_stop.assert_not_awaited()
    assert runtime_mocks["client_stop"].await_count == 3
    assert runtime_mocks["scheduler_stop"].await_count == 3

    # Stopping the same coordinator again must not stop its resources twice.
    await current.async_stop()
    await other.async_stop()
    assert runtime_mocks["client_stop"].await_count == 3
    assert runtime_mocks["scheduler_stop"].await_count == 3


async def test_connection_and_interval_update_keeps_entry_entities_and_shortcuts(hass, device_data, runtime_mocks):
    entry = await setup_entry(hass, device_data)
    old = entry.runtime_data
    start_session(old, zone1=create_zone(1), dhw=create_dhw())
    await hass.async_block_till_done()
    entry_id = entry.entry_id
    unique_id = entry.unique_id
    registry = er.async_get(hass)
    dhw = get_entity_id(hass, entry, "water_heater", "dhw")
    zone = get_entity_id(hass, entry, "climate", "zone1")
    assert dhw and zone
    renamed_dhw = "water_heater.custom_heatmi_dhw"
    registry.async_update_entity(dhw, new_entity_id=renamed_dhw, name="My hot water")
    await hass.async_block_till_done()
    key = f"{entry_id}:dhw"
    shortcuts = TemperatureShortcuts(hass)
    assert await shortcuts.save(key, [45, 50], [], 30, 60) == [45, 50]

    updated_data = {**entry.data, CONF_HOST: "192.168.1.200", CONF_PORT: 6670, CONF_LOCAL_KEY: "fedcba9876543210"}
    updated_options = {**entry.options, CONF_SYSTEM_STATUS_INTERVAL: 30}
    assert hass.config_entries.async_update_entry(entry, data=updated_data, options=updated_options)
    await hass.async_block_till_done()
    current = entry.runtime_data
    assert entry.state == ConfigEntryState.LOADED
    assert current is not old and current.is_running and not old.is_running
    assert entry.entry_id == entry_id and entry.unique_id == unique_id
    assert entry.data == updated_data and entry.options == updated_options
    assert current.client.device._ip_address == updated_data[CONF_HOST]
    assert current.client.device._port == updated_data[CONF_PORT]
    assert current.client.device._local_key == updated_data[CONF_LOCAL_KEY].encode("utf-8")
    assert current.scheduler.config.system_status_interval == 30
    assert current.client.dictionary_storage.file_path == old.client.dictionary_storage.file_path
    assert current.client.overrides_storage.file_path == old.client.overrides_storage.file_path
    assert runtime_mocks["client_start"].await_count == 2
    runtime_mocks["client_stop"].assert_awaited_once()
    assert not old._listeners

    start_session(current, zone1=create_zone(1), dhw=create_dhw())
    await hass.async_block_till_done()
    assert get_entity_id(hass, entry, "water_heater", "dhw") == renamed_dhw
    assert get_entity_id(hass, entry, "climate", "zone1") == zone
    assert registry.async_get(renamed_dhw).name == "My hot water"
    assert hass.states.get(renamed_dhw) is not None
    assert await TemperatureShortcuts(hass).get(key) == [45, 50]


@pytest.mark.parametrize("error_type", [RuntimeError, asyncio.CancelledError])
async def test_platform_setup_exception_stops_partially_started_runtime(hass, device_data, runtime_mocks, monkeypatch,
                                                               error_type):
    entry = create_entry(hass, device_data)
    forward = AsyncMock(side_effect=error_type("Platform setup interrupted"))
    unload = AsyncMock(return_value=True)
    monkeypatch.setattr(type(hass.config_entries), "async_forward_entry_setups", forward)
    monkeypatch.setattr(type(hass.config_entries), "async_unload_platforms", unload)

    # Call the integration hook to examine cleanup before HA's own error handling.
    with pytest.raises(error_type):
        await heatmi_local.async_setup_entry(hass, entry)
    forward.assert_awaited_once_with(entry, heatmi_local.PLATFORMS)
    unload.assert_awaited_once_with(entry, heatmi_local.PLATFORMS)
    runtime_mocks["client_stop"].assert_awaited_once()
    runtime_mocks["scheduler_stop"].assert_awaited_once()
    assert not entry.runtime_data.is_running
    assert not entry.runtime_data.state._callbacks


async def test_failed_platform_unload_does_not_stop_still_loaded_runtime(hass, device_data, runtime_mocks, monkeypatch):
    entry = await setup_entry(hass, device_data)
    coordinator = entry.runtime_data
    with monkeypatch.context() as patch:
        failed_unload = AsyncMock(return_value=False)
        patch.setattr(type(hass.config_entries), "async_unload_platforms", failed_unload)
        assert not await heatmi_local.async_unload_entry(hass, entry)
        failed_unload.assert_awaited_once_with(entry, heatmi_local.PLATFORMS)
        assert coordinator.is_running
        runtime_mocks["client_stop"].assert_not_awaited()
        runtime_mocks["scheduler_stop"].assert_not_awaited()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert not coordinator.is_running
    assert not coordinator._listeners
    runtime_mocks["client_stop"].assert_awaited_once()
    runtime_mocks["scheduler_stop"].assert_awaited_once()


async def test_remove_entry_clears_own_persistent_repair_but_not_other_device(hass, device_data, runtime_mocks):
    first = await setup_entry(hass, device_data)
    second = await setup_entry(hass, {**device_data, CONF_DEVICE_ID: "heatmi-test-002", CONF_NAME: "Heatmi Second",
                                      CONF_HOST: "192.168.1.101"})
    first_issue = f"dictionary_overrides_{first.entry_id}"
    second_issue = f"dictionary_overrides_{second.entry_id}"
    registry = ir.async_get(hass)
    for entry in (first, second):
        entry.runtime_data.client.overrides_error = True
        async_update_dictionary_issue(hass, entry)
    assert registry.async_get_issue(DOMAIN, first_issue) is not None
    assert registry.async_get_issue(DOMAIN, second_issue) is not None

    assert await hass.config_entries.async_unload(first.entry_id)
    await hass.async_block_till_done()
    # Unloading (also part of a reload) is not permanent removal.
    assert registry.async_get_issue(DOMAIN, first_issue) is not None
    await hass.config_entries.async_remove(first.entry_id)
    await hass.async_block_till_done()
    assert hass.config_entries.async_get_entry(first.entry_id) is None
    assert registry.async_get_issue(DOMAIN, first_issue) is None
    assert registry.async_get_issue(DOMAIN, second_issue) is not None
    assert second.runtime_data.is_running


async def test_saved_dictionaries_survive_real_client_start_reload_and_readd(hass, device_data, runtime_mocks, monkeypatch):
    async def parked_worker(_client):
        # Avoid all TCP traffic while exercising the actual startup disk loads.
        await asyncio.Event().wait()

    monkeypatch.setattr(HeatmiClient, "start", _CLIENT_START)
    monkeypatch.setattr(HeatmiClient, "stop", _CLIENT_STOP)
    monkeypatch.setattr(HeatmiClient, "_run", parked_worker)
    entry = await setup_entry(hass, device_data)
    old = entry.runtime_data
    storage = old.client.dictionary_storage
    overrides_storage = old.client.overrides_storage
    dictionary = HeatmiDictionary(device_id=device_data[CONF_DEVICE_ID], language="pl")
    dictionary.update_module_status_definitions({0x0146: "Zawór EEV", 0x0159: "Sprężarka"})
    overrides = HeatmiDictionaryOverrides(device_id=device_data[CONF_DEVICE_ID])
    overrides.set_override(HeatmiDictionarySection.MODULE_STATUS_NAMES, overrides.module_status_key(0x0159), "Moja sprężarka")
    await storage.save(dictionary)
    await overrides_storage.save(overrides)
    saved_dictionary = (await storage.load()).to_dict()
    saved_overrides = (await overrides_storage.load()).to_dict()

    def assert_saved_runtime(client):
        assert client.resolver.dictionary.to_dict() == saved_dictionary
        assert client.resolver.overrides.to_dict() == saved_overrides
        assert client.resolver.resolve_module_status(0x0159).display_name == "Moja sprężarka"
        assert not client.overrides_error
        assert client.dictionary_storage.file_path == storage.file_path
        assert client.overrides_storage.file_path == overrides_storage.file_path

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert not old.is_running and old.client._task is None
    assert_saved_runtime(entry.runtime_data.client)
    old_entry_id = entry.entry_id
    reloaded = entry.runtime_data
    await hass.config_entries.async_remove(old_entry_id)
    await hass.async_block_till_done()
    assert not reloaded.is_running and reloaded.client._task is None
    assert (await storage.load()).to_dict() == saved_dictionary
    assert (await overrides_storage.load()).to_dict() == saved_overrides

    new_entry = await setup_entry(hass, device_data)
    assert new_entry.entry_id != old_entry_id
    try:
        assert_saved_runtime(new_entry.runtime_data.client)
    finally:
        assert await hass.config_entries.async_unload(new_entry.entry_id)
        await hass.async_block_till_done()
