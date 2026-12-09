"""Reconfiguration without replacement of an existing device or concurrent TCP sessions."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from homeassistant.config_entries import ConfigEntryState, SOURCE_RECONFIGURE
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er

from custom_components.heatmi_local import config_flow
from custom_components.heatmi_local.const import CONF_DEVICE_ID, CONF_LOCAL_KEY, CONF_SYSTEM_STATUS_INTERVAL, DOMAIN
from custom_components.heatmi_local.temperature_shortcuts import TemperatureShortcuts
from test_ha_entities import create_dhw, create_zone, get_entity_id, setup_entry, start_session
from test_ha_integration import create_entry


async def open_flow(hass, entry):
    return await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id})


def new_connection(**kwargs):
    return {CONF_HOST: "192.168.1.200", CONF_PORT: 6670, CONF_LOCAL_KEY: "fedcba9876543210", **kwargs}


async def submit(hass, flow, data):
    return await hass.config_entries.flow.async_configure(flow["flow_id"], user_input=data)


async def test_reconfigure_changes_connection_preserves_entry_and_user_data(hass, device_data, runtime_mocks, monkeypatch):
    entry = create_entry(hass, device_data, {CONF_SYSTEM_STATUS_INTERVAL: 30})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    other = await setup_entry(hass, {**device_data, CONF_DEVICE_ID: "heatmi-other", CONF_HOST: "192.168.1.101", CONF_NAME: "Other pump"})
    old = entry.runtime_data
    other_runtime = other.runtime_data
    start_session(old, zone1=create_zone(), dhw=create_dhw())
    await hass.async_block_till_done()
    entry_id = entry.entry_id
    unique_id = entry.unique_id
    options = dict(entry.options)
    registry = er.async_get(hass)
    dhw = get_entity_id(hass, entry, "water_heater", "dhw")
    zone = get_entity_id(hass, entry, "climate", "zone1")
    assert dhw and zone
    renamed = "water_heater.my_heatmi_hot_water"
    registry.async_update_entity(dhw, new_entity_id=renamed, name="My hot water")
    await hass.async_block_till_done()
    shortcut_key = f"{entry_id}:dhw"
    assert await TemperatureShortcuts(hass).save(shortcut_key, [45, 50], [], 30, 60) == [45, 50]
    expected = {**device_data, **new_connection()}

    async def probe(data):
        assert data == expected
        assert entry.state is ConfigEntryState.NOT_LOADED
        assert not old.is_running
        assert entry.setup_lock.locked()
        assert other_runtime.is_running
        assert dict(entry.data) == device_data
        runtime_mocks["client_stop"].assert_awaited_once()
        runtime_mocks["scheduler_stop"].assert_awaited_once()

    validate = AsyncMock(side_effect=probe)
    monkeypatch.setattr(config_flow, "validate_connection", validate)
    flow = await open_flow(hass, entry)
    assert flow["type"] is FlowResultType.FORM
    assert flow["step_id"] == "reconfigure"
    schema = flow["data_schema"]
    assert {str(field) for field in schema.schema} == {CONF_HOST, CONF_PORT, CONF_LOCAL_KEY}
    assert schema({}) == {CONF_HOST: device_data[CONF_HOST], CONF_PORT: device_data[CONF_PORT], CONF_LOCAL_KEY: ""}
    assert old.is_running
    validate.assert_not_awaited()
    result = await submit(hass, flow, new_connection())
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    validate.assert_awaited_once_with(expected)
    assert len(hass.config_entries.async_entries(DOMAIN)) == 2
    assert entry.entry_id == entry_id and entry.unique_id == unique_id
    assert entry.data == expected and entry.options == options
    assert entry.title == device_data[CONF_NAME]
    current = entry.runtime_data
    assert current is not old and current.is_running and not old.is_running
    assert current.client.device._ip_address == expected[CONF_HOST]
    assert current.client.device._port == expected[CONF_PORT]
    assert current.scheduler.config.system_status_interval == 30
    assert current.client.device._local_key == expected[CONF_LOCAL_KEY].encode("utf-8")
    assert current.client.dictionary_storage.file_path == old.client.dictionary_storage.file_path
    assert current.client.overrides_storage.file_path == old.client.overrides_storage.file_path
    assert other.runtime_data is other_runtime and other_runtime.is_running
    assert runtime_mocks["client_start"].await_count == 3
    runtime_mocks["client_stop"].assert_awaited_once()
    start_session(current, zone1=create_zone(), dhw=create_dhw())
    await hass.async_block_till_done()
    assert get_entity_id(hass, entry, "water_heater", "dhw") == renamed
    assert get_entity_id(hass, entry, "climate", "zone1") == zone
    assert registry.async_get(renamed).name == "My hot water"
    assert hass.states.get(renamed) is not None
    assert await TemperatureShortcuts(hass).get(shortcut_key) == [45, 50]


async def test_reconfigure_empty_key_and_unchanged_data(hass, device_data, runtime_mocks, monkeypatch):
    entry = await setup_entry(hass, device_data)
    old = entry.runtime_data
    validate = AsyncMock()
    monkeypatch.setattr(config_flow, "validate_connection", validate)
    result = await submit(hass, await open_flow(hass, entry), {CONF_HOST: device_data[CONF_HOST], CONF_PORT: device_data[CONF_PORT], CONF_LOCAL_KEY: ""})
    assert result["type"] is FlowResultType.ABORT
    assert entry.runtime_data is old
    validate.assert_not_awaited()
    runtime_mocks["client_stop"].assert_not_awaited()
    result = await submit(hass, await open_flow(hass, entry), new_connection(local_key=""))
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert entry.data[CONF_LOCAL_KEY] == device_data[CONF_LOCAL_KEY]
    validate.assert_awaited_once_with({**device_data, CONF_HOST: "192.168.1.200", CONF_PORT: 6670})
    assert entry.runtime_data is not old
    runtime_mocks["client_stop"].assert_awaited_once()


@pytest.mark.parametrize(("field", "value", "error"), [(CONF_HOST, "bad-address", "invalid_host"), (CONF_LOCAL_KEY, "short", "invalid_local_key"), (CONF_LOCAL_KEY, "ą" * 16, "invalid_local_key")])
async def test_reconfigure_invalid_input_does_not_stop_runtime(hass, device_data, runtime_mocks, monkeypatch, field, value, error):
    entry = await setup_entry(hass, device_data)
    old = entry.runtime_data
    validate = AsyncMock()
    monkeypatch.setattr(config_flow, "validate_connection", validate)
    result = await submit(hass, await open_flow(hass, entry), new_connection(**{field: value}))
    assert result["type"] is FlowResultType.FORM
    assert result["errors"][field] == error
    assert result["data_schema"]({})[CONF_LOCAL_KEY] == ""
    assert entry.runtime_data is old and old.is_running
    assert entry.data == device_data
    validate.assert_not_awaited()
    runtime_mocks["client_stop"].assert_not_awaited()


@pytest.mark.parametrize(("exception", "error"), [
    (config_flow.HeatmiCannotConnectError, "cannot_connect"),
    (config_flow.HeatmiInvalidResponseError, "invalid_response"),
    (config_flow.HeatmiAuthenticationError, "authentication_failed"),
    (config_flow.HeatmiUnsupportedDeviceError, "unsupported_device"),
    (RuntimeError, "unknown"),
])
async def test_reconfigure_failed_probe_restores_original_runtime(hass, device_data, runtime_mocks, monkeypatch, exception, error):
    entry = await setup_entry(hass, device_data)
    old = entry.runtime_data

    async def probe(_data):
        assert not old.is_running and entry.state is ConfigEntryState.NOT_LOADED
        assert entry.setup_lock.locked()
        raise exception("private fake key must not appear in UI")

    monkeypatch.setattr(config_flow, "validate_connection", AsyncMock(side_effect=probe))
    result = await submit(hass, await open_flow(hass, entry), new_connection())
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}
    assert result["data_schema"]({})[CONF_LOCAL_KEY] == ""
    await hass.async_block_till_done()
    assert entry.data == device_data and entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data is not old and entry.runtime_data.is_running and not old.is_running
    assert runtime_mocks["client_start"].await_count == 2
    runtime_mocks["client_stop"].assert_awaited_once()


async def test_reconfigure_unload_failure_never_probes(hass, device_data, runtime_mocks, monkeypatch):
    entry = await setup_entry(hass, device_data)
    old = entry.runtime_data
    validate = AsyncMock()
    monkeypatch.setattr(config_flow, "validate_connection", validate)
    with monkeypatch.context() as patch:
        failed = AsyncMock(return_value=False)
        patch.setattr(type(hass.config_entries), "async_unload", failed)
        result = await submit(hass, await open_flow(hass, entry), new_connection())
        failed.assert_awaited_once_with(entry.entry_id, _lock=False)
    assert result["errors"] == {"base": "reconfigure_unload_failed"}
    assert entry.runtime_data is old and old.is_running and entry.data == device_data
    validate.assert_not_awaited()
    runtime_mocks["client_stop"].assert_not_awaited()


async def test_reconfigure_failed_new_setup_restores_old_data(hass, device_data, runtime_mocks, monkeypatch):
    entry = await setup_entry(hass, device_data)
    old = entry.runtime_data
    validate = AsyncMock()
    monkeypatch.setattr(config_flow, "validate_connection", validate)
    runtime_mocks["client_start"].side_effect = [RuntimeError("candidate setup failure"), None]
    result = await submit(hass, await open_flow(hass, entry), new_connection())
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "reconfigure_reload_failed"}
    await hass.async_block_till_done()
    assert entry.data == device_data and entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data is not old and entry.runtime_data.is_running
    assert runtime_mocks["client_start"].await_count == 3
    assert runtime_mocks["client_stop"].await_count == 2
    validate.assert_awaited_once()


async def test_reconfigure_serializes_reload_and_rejects_stale_candidate(hass, device_data, runtime_mocks, monkeypatch):
    entry = await setup_entry(hass, device_data)
    entered = asyncio.Event()
    release = asyncio.Event()
    original = dict(entry.data)
    candidate = {**original, **new_connection()}

    async def probe(_data):
        assert entry.state is ConfigEntryState.NOT_LOADED
        entered.set()
        await release.wait()
        assert entry.state is ConfigEntryState.NOT_LOADED

    validate = AsyncMock(side_effect=probe)
    monkeypatch.setattr(config_flow, "validate_connection", validate)
    first = asyncio.create_task(config_flow.async_reconfigure_connection(hass, entry, original, candidate))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        second = asyncio.create_task(config_flow.async_reconfigure_connection(hass, entry, original, {**candidate, CONF_HOST: "192.168.1.201"}))
        reload_task = asyncio.create_task(hass.config_entries.async_reload(entry.entry_id))
        await asyncio.sleep(0)
        assert not second.done() and not reload_task.done()
    finally:
        release.set()
    assert await first is None
    assert await second == "reconfigure_changed"
    assert await reload_task
    await hass.async_block_till_done()
    assert entry.data == candidate and entry.state is ConfigEntryState.LOADED
    assert runtime_mocks["client_start"].await_count == 3
    assert runtime_mocks["client_stop"].await_count == 2
    validate.assert_awaited_once()


async def test_cancelled_probe_restores_runtime(hass, device_data, runtime_mocks, monkeypatch):
    entry = await setup_entry(hass, device_data)
    old = entry.runtime_data
    entered = asyncio.Event()

    async def probe(_data):
        entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(config_flow, "validate_connection", AsyncMock(side_effect=probe))
    original = dict(entry.data)
    task = asyncio.create_task(config_flow.async_reconfigure_connection(hass, entry, original, {**original, **new_connection()}))
    await asyncio.wait_for(entered.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert entry.data == original and entry.state is ConfigEntryState.LOADED
    assert not old.is_running and entry.runtime_data.is_running
    assert runtime_mocks["client_start"].await_count == 2
    runtime_mocks["client_stop"].assert_awaited_once()


def test_reconfigure_data_rejects_invalid_port_and_preserves_identity(device_data):
    for port in (0, 65536, True, "invalid", None):
        _, errors = config_flow.reconfiguration_data(device_data, new_connection(port=port))
        assert errors == {CONF_PORT: "invalid_port"}
    data, errors = config_flow.reconfiguration_data(device_data, new_connection(device_id="another-device", name="Other"))
    assert not errors
    assert data[CONF_DEVICE_ID] == device_data[CONF_DEVICE_ID]
    assert data[CONF_NAME] == device_data[CONF_NAME]
    assert CONF_SYSTEM_STATUS_INTERVAL not in data


async def test_reconfigure_never_probes_another_registered_endpoint(hass, device_data, runtime_mocks, monkeypatch):
    entry = await setup_entry(hass, device_data)
    other = await setup_entry(hass, {**device_data, CONF_DEVICE_ID: "heatmi-other", CONF_HOST: "192.168.1.200", CONF_PORT: 6670, CONF_NAME: "Other pump"})
    old = entry.runtime_data
    other_runtime = other.runtime_data
    validate = AsyncMock()
    monkeypatch.setattr(config_flow, "validate_connection", validate)
    result = await submit(hass, await open_flow(hass, entry), new_connection())
    assert result["errors"] == {"base": "reconfigure_endpoint_in_use"}
    assert entry.runtime_data is old and old.is_running
    assert other.runtime_data is other_runtime and other_runtime.is_running
    assert entry.data == device_data
    validate.assert_not_awaited()
    runtime_mocks["client_stop"].assert_not_awaited()


async def test_reconfigure_reports_failed_restore_without_losing_old_data(hass, device_data, runtime_mocks, monkeypatch):
    entry = await setup_entry(hass, device_data)
    monkeypatch.setattr(config_flow, "validate_connection", AsyncMock())
    runtime_mocks["client_start"].side_effect = [RuntimeError("candidate setup failure"), RuntimeError("restore failure")]
    result = await submit(hass, await open_flow(hass, entry), new_connection())
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "reconfigure_restore_failed"}
    assert entry.data == device_data
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert runtime_mocks["client_start"].await_count == 3
    # Cancel the scheduled setup retry before the test exits.
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_reconfigure_recovers_entry_in_setup_retry(hass, device_data, runtime_mocks, monkeypatch):
    entry = create_entry(hass, device_data)
    runtime_mocks["client_start"].side_effect = [RuntimeError("initial setup failure"), None]
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    validate = AsyncMock()
    monkeypatch.setattr(config_flow, "validate_connection", validate)
    result = await submit(hass, await open_flow(hass, entry), new_connection())
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED and entry.runtime_data.is_running
    assert entry.data == {**device_data, **new_connection()}
    assert runtime_mocks["client_start"].await_count == 2
    validate.assert_awaited_once()


async def test_two_entries_cannot_reconfigure_to_same_endpoint_concurrently(hass, device_data, runtime_mocks, monkeypatch):
    first_entry = await setup_entry(hass, device_data)
    second_entry = await setup_entry(hass, {**device_data, CONF_DEVICE_ID: "heatmi-other", CONF_HOST: "192.168.1.101", CONF_NAME: "Other pump"})
    other = second_entry.runtime_data
    entered = asyncio.Event()
    release = asyncio.Event()
    original_first = dict(first_entry.data)
    original_second = dict(second_entry.data)

    async def probe(_data):
        entered.set()
        await release.wait()
        assert other.is_running

    validate = AsyncMock(side_effect=probe)
    monkeypatch.setattr(config_flow, "validate_connection", validate)
    first = asyncio.create_task(config_flow.async_reconfigure_connection(hass, first_entry, original_first, {**original_first, **new_connection()}))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        second = asyncio.create_task(config_flow.async_reconfigure_connection(hass, second_entry, original_second, {**original_second, **new_connection()}))
        await asyncio.sleep(0)
        assert not second.done()
        assert other.is_running
    finally:
        release.set()
    assert await first is None
    assert await second == "reconfigure_endpoint_in_use"
    assert first_entry.state is ConfigEntryState.LOADED
    assert second_entry.runtime_data is other and other.is_running
    assert second_entry.data == original_second
    runtime_mocks["client_stop"].assert_awaited_once()
    validate.assert_awaited_once()
