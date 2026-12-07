
"""Home Assistant API and lifecycle tests for Heatmi Local."""

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from homeassistant.config_entries import ConfigEntryState, SOURCE_USER
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT
from homeassistant.data_entry_flow import FlowResultType

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.heatmi_local import config_flow
from custom_components.heatmi_local.const import (
    DOMAIN,
    CONF_DEVICE_ID,
    CONF_LOCAL_KEY,
    CONF_SYSTEM_STATUS_INTERVAL,
    CONF_MODULE_STATUS_INTERVAL,
    CONF_MAIN_PARAMETERS_INTERVAL,
    DEFAULT_SYSTEM_STATUS_INTERVAL,
    DEFAULT_MODULE_STATUS_INTERVAL,
    DEFAULT_MAIN_PARAMETERS_INTERVAL,
)
from custom_components.heatmi_local.coordinator import HeatmiCoordinator


def create_entry(hass, data, options=None):
    """Create and register a test configuration entry."""

    entry = MockConfigEntry(
        domain=DOMAIN,
        title=data[CONF_NAME],
        data=data,
        unique_id=data[CONF_DEVICE_ID],
        options=options or {},
    )

    entry.add_to_hass(hass)

    return entry


async def start_flow(hass):
    """Start a manual configuration flow."""

    return await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_USER},
    )


async def submit_flow(hass, data):
    """Start and submit a configuration flow."""

    result = await start_flow(hass)

    return await hass.config_entries.flow.async_configure(
        result["flow_id"],
        user_input=data,
    )


async def test_initial_config_flow(hass):
    result = await start_flow(hass)

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"

    fields = {
        str(field)
        for field in result["data_schema"].schema
    }

    assert fields == {
        CONF_NAME,
        CONF_HOST,
        CONF_DEVICE_ID,
        CONF_LOCAL_KEY,
        CONF_PORT,
    }


async def test_successful_config_flow(
    hass,
    device_data,
    runtime_mocks,
    monkeypatch,
):
    validate = AsyncMock()

    monkeypatch.setattr(config_flow, "validate_connection", validate)

    result = await submit_flow(hass, device_data)

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["title"] == device_data[CONF_NAME]
    assert result["data"] == device_data

    validate.assert_awaited_once_with(device_data)

    await hass.async_block_till_done()

    entries = hass.config_entries.async_entries(DOMAIN)

    assert len(entries) == 1
    assert entries[0].unique_id == device_data[CONF_DEVICE_ID]


@pytest.mark.parametrize(
    ("field", "value", "expected_error"),
    [
        (CONF_NAME, "", "invalid_name"),
        (CONF_NAME, "   ", "invalid_name"),
        (CONF_HOST, "", "invalid_host"),
        (CONF_HOST, "invalid-address", "invalid_host"),
        (CONF_HOST, "192.168.1.999", "invalid_host"),
        (CONF_DEVICE_ID, "", "invalid_device_id"),
        (CONF_DEVICE_ID, "..", "invalid_device_id"),
        (CONF_DEVICE_ID, "../heatmi", "invalid_device_id"),
        (CONF_DEVICE_ID, "CON.txt", "invalid_device_id"),
        (CONF_DEVICE_ID, "heatmi.", "invalid_device_id"),
        (CONF_LOCAL_KEY, "", "invalid_local_key"),
        (CONF_LOCAL_KEY, "short", "invalid_local_key"),
        (CONF_LOCAL_KEY, "a" * 17, "invalid_local_key"),
        (CONF_LOCAL_KEY, "ą" * 16, "invalid_local_key"),
    ],
)
async def test_invalid_configuration(
    hass,
    device_data,
    monkeypatch,
    field,
    value,
    expected_error,
):
    validate = AsyncMock()

    monkeypatch.setattr(config_flow, "validate_connection", validate)

    device_data[field] = value

    result = await submit_flow(hass, device_data)

    assert result["type"] == FlowResultType.FORM
    assert result["errors"][field] == expected_error

    validate.assert_not_awaited()


@pytest.mark.parametrize(
    ("exception", "expected_error"),
    [
        (config_flow.HeatmiCannotConnectError, "cannot_connect"),
        (config_flow.HeatmiInvalidResponseError, "invalid_response"),
        (config_flow.HeatmiAuthenticationError, "authentication_failed"),
        (config_flow.HeatmiUnsupportedDeviceError, "unsupported_device"),
        (RuntimeError, "unknown"),
    ],
)
async def test_connection_errors(
    hass,
    device_data,
    monkeypatch,
    exception,
    expected_error,
):
    validate = AsyncMock(side_effect=exception)

    monkeypatch.setattr(config_flow, "validate_connection", validate)

    result = await submit_flow(hass, device_data)

    assert result["type"] == FlowResultType.FORM
    assert result["errors"]["base"] == expected_error

    validate.assert_awaited_once()


async def test_duplicate_device(
    hass,
    device_data,
    monkeypatch,
):
    create_entry(hass, device_data)

    validate = AsyncMock()

    monkeypatch.setattr(config_flow, "validate_connection", validate)

    result = await submit_flow(hass, device_data)

    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "already_configured"

    validate.assert_not_awaited()


async def test_duplicate_device_different_ip(
    hass,
    device_data,
    monkeypatch,
):
    create_entry(hass, device_data)

    validate = AsyncMock()

    monkeypatch.setattr(config_flow, "validate_connection", validate)

    updated_data = dict(device_data)
    updated_data[CONF_HOST] = "192.168.1.200"

    result = await submit_flow(hass, updated_data)

    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "already_configured"

    validate.assert_not_awaited()


async def test_local_key_preserved_after_error(
    hass,
    device_data,
    monkeypatch,
):
    validate = AsyncMock(side_effect=config_flow.HeatmiCannotConnectError)

    monkeypatch.setattr(config_flow, "validate_connection", validate)

    result = await submit_flow(hass, device_data)

    assert result["type"] == FlowResultType.FORM

    defaults = result["data_schema"]({})

    assert defaults[CONF_LOCAL_KEY] == device_data[CONF_LOCAL_KEY]


async def test_device_id_preserved(
    hass,
    device_data,
    runtime_mocks,
    monkeypatch,
):
    validate = AsyncMock()

    monkeypatch.setattr(config_flow, "validate_connection", validate)

    device_data[CONF_DEVICE_ID] = "Heatmi 01_@+ą"

    result = await submit_flow(hass, device_data)

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_DEVICE_ID] == "Heatmi 01_@+ą"

    await hass.async_block_till_done()


async def test_setup_entry(
    hass,
    device_data,
    runtime_mocks,
):
    entry = create_entry(hass, device_data)

    assert await hass.config_entries.async_setup(entry.entry_id)

    await hass.async_block_till_done()

    assert entry.state == ConfigEntryState.LOADED

    coordinator = entry.runtime_data

    assert isinstance(coordinator, HeatmiCoordinator)
    assert coordinator.is_running

    runtime_mocks["client_start"].assert_awaited_once()
    runtime_mocks["scheduler_start"].assert_awaited_once()


async def test_unload_entry(
    hass,
    device_data,
    runtime_mocks,
):
    entry = create_entry(hass, device_data)

    assert await hass.config_entries.async_setup(entry.entry_id)

    coordinator = entry.runtime_data

    assert await hass.config_entries.async_unload(entry.entry_id)

    await hass.async_block_till_done()

    assert entry.state == ConfigEntryState.NOT_LOADED
    assert not coordinator.is_running

    runtime_mocks["client_stop"].assert_awaited_once()
    runtime_mocks["scheduler_stop"].assert_awaited_once()


async def test_reload_entry(
    hass,
    device_data,
    runtime_mocks,
):
    entry = create_entry(hass, device_data)

    assert await hass.config_entries.async_setup(entry.entry_id)

    old_coordinator = entry.runtime_data

    assert await hass.config_entries.async_reload(entry.entry_id)

    await hass.async_block_till_done()

    new_coordinator = entry.runtime_data

    assert entry.state == ConfigEntryState.LOADED

    assert new_coordinator is not old_coordinator
    assert not old_coordinator.is_running
    assert new_coordinator.is_running

    assert runtime_mocks["client_start"].await_count == 2
    assert runtime_mocks["scheduler_start"].await_count == 2

    runtime_mocks["client_stop"].assert_awaited_once()
    runtime_mocks["scheduler_stop"].assert_awaited_once()


async def test_default_scheduler_intervals(
    hass,
    device_data,
    runtime_mocks,
):
    entry = create_entry(hass, device_data)

    assert await hass.config_entries.async_setup(entry.entry_id)

    config = entry.runtime_data.scheduler.config

    assert config.system_status_interval == DEFAULT_SYSTEM_STATUS_INTERVAL
    assert config.module_status_interval == DEFAULT_MODULE_STATUS_INTERVAL
    assert config.main_parameters_interval == DEFAULT_MAIN_PARAMETERS_INTERVAL


async def test_custom_scheduler_intervals(
    hass,
    device_data,
    runtime_mocks,
):
    options = {
        CONF_SYSTEM_STATUS_INTERVAL: 30,
        CONF_MODULE_STATUS_INTERVAL: 120,
        CONF_MAIN_PARAMETERS_INTERVAL: 0,
    }

    entry = create_entry(hass, device_data, options)

    assert await hass.config_entries.async_setup(entry.entry_id)

    config = entry.runtime_data.scheduler.config

    assert config.system_status_interval == 30
    assert config.module_status_interval == 120
    assert config.main_parameters_interval == 0


async def test_storage_paths(
    hass,
    device_data,
    runtime_mocks,
):
    entry = create_entry(hass, device_data)

    assert await hass.config_entries.async_setup(entry.entry_id)

    client = entry.runtime_data.client

    expected_path = Path(
        hass.config.path(
            ".storage",
            DOMAIN,
            device_data[CONF_DEVICE_ID],
        )
    )

    assert client.dictionary_storage.file_path == expected_path / "dictionary.json"
    assert client.overrides_storage.file_path == expected_path / "overrides.json"


async def test_multiple_devices(
    hass,
    device_data,
    runtime_mocks,
):
    first_data = dict(device_data)

    second_data = dict(device_data)
    second_data[CONF_DEVICE_ID] = "heatmi-test-002"
    second_data[CONF_HOST] = "192.168.1.101"
    second_data[CONF_NAME] = "Heatmi Second"

    first_entry = create_entry(hass, first_data)
    second_entry = create_entry(hass, second_data)

    assert await hass.config_entries.async_setup(first_entry.entry_id)

    await hass.async_block_till_done()

    if second_entry.state == ConfigEntryState.NOT_LOADED:
        assert await hass.config_entries.async_setup(second_entry.entry_id)

    await hass.async_block_till_done()

    assert first_entry.state == ConfigEntryState.LOADED
    assert second_entry.state == ConfigEntryState.LOADED

    first = first_entry.runtime_data
    second = second_entry.runtime_data

    assert first.is_running
    assert second.is_running

    assert first is not second
    assert first.client is not second.client
    assert first.scheduler is not second.scheduler
    assert first.client.queue is not second.client.queue
    assert first.state is not second.state

    first_path = Path(
        hass.config.path(".storage", DOMAIN, first_data[CONF_DEVICE_ID])
    )

    second_path = Path(
        hass.config.path(".storage", DOMAIN, second_data[CONF_DEVICE_ID])
    )

    assert first.client.dictionary_storage.file_path == first_path / "dictionary.json"
    assert second.client.dictionary_storage.file_path == second_path / "dictionary.json"

    assert first.client.overrides_storage.file_path == first_path / "overrides.json"
    assert second.client.overrides_storage.file_path == second_path / "overrides.json"

    assert runtime_mocks["client_start"].await_count == 2
    assert runtime_mocks["scheduler_start"].await_count == 2

    assert await hass.config_entries.async_unload(first_entry.entry_id)

    await hass.async_block_till_done()

    assert first_entry.state == ConfigEntryState.NOT_LOADED
    assert second_entry.state == ConfigEntryState.LOADED

    assert not first.is_running
    assert second.is_running

    runtime_mocks["client_stop"].assert_awaited_once()
    runtime_mocks["scheduler_stop"].assert_awaited_once()


async def test_storage_path_preserved_after_readding_device(
    hass,
    device_data,
    runtime_mocks,
):
    first_entry = create_entry(hass, device_data)

    assert await hass.config_entries.async_setup(first_entry.entry_id)

    first_client = first_entry.runtime_data.client

    first_path = first_client.dictionary_storage.file_path
    first_overrides_path = first_client.overrides_storage.file_path

    first_entry_id = first_entry.entry_id

    await hass.config_entries.async_remove(first_entry_id)
    await hass.async_block_till_done()

    second_entry = create_entry(hass, device_data)

    assert second_entry.entry_id != first_entry_id

    assert await hass.config_entries.async_setup(second_entry.entry_id)

    second_client = second_entry.runtime_data.client

    second_path = second_client.dictionary_storage.file_path
    second_overrides_path = second_client.overrides_storage.file_path

    assert first_path == second_path
    assert first_overrides_path == second_overrides_path


async def test_setup_failure(
    hass,
    device_data,
    runtime_mocks,
):
    runtime_mocks["client_start"].side_effect = RuntimeError(
        "Client initialization failed"
    )

    entry = create_entry(hass, device_data)

    assert not await hass.config_entries.async_setup(entry.entry_id)

    assert entry.state == ConfigEntryState.SETUP_RETRY

    runtime_mocks["client_stop"].assert_awaited_once()
    runtime_mocks["scheduler_stop"].assert_awaited_once()


async def test_connection_validation_success(
    device_data,
    monkeypatch,
):
    device = MagicMock()

    device.connect = AsyncMock()
    device.start_communication = AsyncMock()
    device.disconnect = AsyncMock()

    basic = MagicMock()
    basic.zone1 = object()
    basic.dhw = object()

    monkeypatch.setattr(
        config_flow.HeatPumpBasicDecoder,
        "decode_dps",
        MagicMock(return_value=basic),
    )

    async def get_dps():
        callback = device.add_dps_callback.call_args.args[0]
        callback({"dps": {}})
        return 1

    device.get_dps = AsyncMock(side_effect=get_dps)

    monkeypatch.setattr(config_flow, "TuyaDevice33", MagicMock(return_value=device))

    await config_flow.validate_connection(device_data)

    device.connect.assert_awaited_once()
    device.start_communication.assert_awaited_once()
    device.get_dps.assert_awaited_once()
    device.disconnect.assert_awaited_once()

    device.remove_dps_callback.assert_called_once()
    device.remove_error_callback.assert_called_once()

    device.set_dps.assert_not_called()


async def test_connection_validation_timeout(
    device_data,
    monkeypatch,
):
    device = MagicMock()

    device.connect = AsyncMock()
    device.start_communication = AsyncMock()
    device.get_dps = AsyncMock()
    device.disconnect = AsyncMock()

    monkeypatch.setattr(config_flow, "TuyaDevice33", MagicMock(return_value=device))
    monkeypatch.setattr(config_flow, "VALIDATION_TIMEOUT", 0.01)

    with pytest.raises(config_flow.HeatmiInvalidResponseError):
        await config_flow.validate_connection(device_data)

    device.disconnect.assert_awaited_once()

    device.remove_dps_callback.assert_called_once()
    device.remove_error_callback.assert_called_once()


async def test_connection_validation_tcp_failure(
    device_data,
    monkeypatch,
):
    device = MagicMock()

    device.connect = AsyncMock(side_effect=OSError("Connection refused"))
    device.start_communication = AsyncMock()
    device.get_dps = AsyncMock()
    device.disconnect = AsyncMock()

    monkeypatch.setattr(config_flow, "TuyaDevice33", MagicMock(return_value=device))

    with pytest.raises(config_flow.HeatmiCannotConnectError):
        await config_flow.validate_connection(device_data)

    device.start_communication.assert_not_awaited()
    device.get_dps.assert_not_awaited()

    device.disconnect.assert_awaited_once()


@pytest.mark.parametrize("rejection", [config_flow.HeatmiAuthenticationError, config_flow.HeatmiUnsupportedDeviceError])
async def test_connection_validation_positive_rejection(device_data, monkeypatch, rejection):
    device = MagicMock()
    device.connect = AsyncMock()
    device.start_communication = AsyncMock()
    device.disconnect = AsyncMock()
    device.query_rejection = rejection("Private credentials")
    basic = MagicMock(zone1=None, dhw=None)
    monkeypatch.setattr(config_flow.HeatPumpBasicDecoder, "decode_dps", MagicMock(return_value=basic))
    monkeypatch.setattr(config_flow, "TuyaDevice33", MagicMock(return_value=device))
    monkeypatch.setattr(config_flow, "VALIDATION_TIMEOUT", 0.01)

    async def get_dps():
        device.add_dps_callback.call_args.args[0]({"dps": {}})
        return 1

    device.get_dps = AsyncMock(side_effect=get_dps)
    with pytest.raises(rejection) as error:
        await config_flow.validate_connection(device_data)
    assert "Private credentials" not in str(error.value)
    device.disconnect.assert_awaited_once()
    device.set_dps.assert_not_called()


async def test_connection_validation_accepts_separate_valid_basic_reports(device_data, monkeypatch):
    device = MagicMock()
    device.connect = AsyncMock()
    device.start_communication = AsyncMock()
    device.disconnect = AsyncMock()
    device.query_rejection = None
    decode = MagicMock(side_effect=[MagicMock(zone1=object(), dhw=None), MagicMock(zone1=None, dhw=object())])
    monkeypatch.setattr(config_flow.HeatPumpBasicDecoder, "decode_dps", decode)
    monkeypatch.setattr(config_flow, "TuyaDevice33", MagicMock(return_value=device))

    async def get_dps():
        callback = device.add_dps_callback.call_args.args[0]
        callback({"dps": {}})
        callback({"dps": {}})
        return 1

    device.get_dps = AsyncMock(side_effect=get_dps)
    await config_flow.validate_connection(device_data)
    device.disconnect.assert_awaited_once()
    device.set_dps.assert_not_called()
