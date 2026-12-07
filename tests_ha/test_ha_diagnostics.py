
"""Tests for Home Assistant Heatmi diagnostics."""

import json

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from homeassistant.const import CONF_HOST, CONF_NAME

from custom_components.heatmi_local.const import (
    DOMAIN,
    CONF_DEVICE_ID,
    CONF_LOCAL_KEY,
)
from custom_components.heatmi_local.diagnostics import async_get_config_entry_diagnostics

from test_ha_entities import (
    create_zone,
    create_dhw,
    setup_entry,
    start_session,
)


@pytest.fixture
async def diagnostics_entry(hass, device_data, runtime_mocks):
    entry = await setup_entry(hass, device_data)

    start_session(
        entry.runtime_data,
        zone1=create_zone(),
        dhw=create_dhw(),
    )

    await hass.async_block_till_done()

    return entry


async def test_diagnostics_registration(hass, diagnostics_entry):
    report = await async_get_config_entry_diagnostics(hass, diagnostics_entry)

    assert report["integration"]["domain"] == DOMAIN
    assert report["integration"]["version"]
    assert report["integration"]["runtime_available"]
    assert report["integration"]["is_running"]
    assert report["integration"]["available"]
    assert report["schema_version"] == 1


async def test_json_serialization(hass, diagnostics_entry):
    report = await async_get_config_entry_diagnostics(hass, diagnostics_entry)

    serialized = json.dumps(report, allow_nan=False)

    assert json.loads(serialized) == report


async def test_connection_state(hass, diagnostics_entry):
    report = await async_get_config_entry_diagnostics(hass, diagnostics_entry)

    assert report["connection"]["status"] == "connected"
    assert report["connection"]["is_ready"]
    assert report["basic_state"]["zone1"]["available"]
    assert report["basic_state"]["dhw"]["available"]


async def test_before_connection(hass, device_data, runtime_mocks):
    entry = await setup_entry(hass, device_data)

    report = await async_get_config_entry_diagnostics(hass, entry)

    assert report["integration"]["runtime_available"]
    assert not report["integration"]["available"]
    assert not report["connection"]["is_ready"]
    assert report["basic_state"]["zone1"]["data"] is None


async def test_missing_runtime(hass):
    entry = SimpleNamespace()

    report = await async_get_config_entry_diagnostics(hass, entry)

    assert not report["integration"]["runtime_available"]
    assert "connection" not in report


async def test_disconnected_diagnostics(hass, diagnostics_entry):
    state = diagnostics_entry.runtime_data.state

    state.set_disconnected(state.session_id, "Connection lost")

    report = await async_get_config_entry_diagnostics(hass, diagnostics_entry)

    assert report["integration"]["runtime_available"]
    assert not report["integration"]["available"]
    assert not report["connection"]["is_ready"]
    assert report["basic_state"]["zone1"]["is_stale"]
    assert report["basic_state"]["zone1"]["data"] is not None


async def test_reconnected_diagnostics(hass, diagnostics_entry):
    coordinator = diagnostics_entry.runtime_data
    state = coordinator.state
    old_session = state.session_id

    state.set_disconnected(old_session)

    start_session(
        coordinator,
        zone1=create_zone(target_temperature=35),
        dhw=create_dhw(),
    )

    report = await async_get_config_entry_diagnostics(hass, diagnostics_entry)

    assert report["connection"]["session_id"] > old_session
    assert report["connection"]["is_ready"]
    assert not report["basic_state"]["zone1"]["is_stale"]
    assert report["basic_state"]["zone1"]["data"]["target_temperature"] == 35


async def test_credentials_not_exported(hass, diagnostics_entry):
    entry = diagnostics_entry
    state = entry.runtime_data.state

    secrets = [
        entry.data[CONF_HOST],
        entry.data[CONF_NAME],
        entry.data[CONF_DEVICE_ID],
        entry.data[CONF_LOCAL_KEY],
    ]

    state.set_disconnected(
        state.session_id,
        "Connection lost " + " ".join(secrets),
    )

    report = await async_get_config_entry_diagnostics(hass, entry)
    serialized = json.dumps(report)

    for secret in secrets:
        assert secret not in serialized

    assert '"local_key"' not in serialized
    assert '"device_id"' not in serialized
    assert '"raw_data"' not in serialized


async def test_no_additional_reads(hass, diagnostics_entry, monkeypatch):
    client = diagnostics_entry.runtime_data.client

    methods = (
        "read_system_status",
        "read_module_status",
        "read_parameter_group",
        "refresh_all_parameter_groups",
    )

    mocks = []

    for name in methods:
        mock = AsyncMock()
        monkeypatch.setattr(client, name, mock)
        mocks.append(mock)

    await async_get_config_entry_diagnostics(hass, diagnostics_entry)

    for mock in mocks:
        mock.assert_not_called()


async def test_scheduler_scope(hass, diagnostics_entry):
    report = await async_get_config_entry_diagnostics(hass, diagnostics_entry)

    refreshes = report["scheduler"]["refreshes"]

    assert len(refreshes) == 3

    assert {item["section"] for item in refreshes} == {
        "system_status",
        "module_status",
        "parameter_group:0",
    }


async def test_multiple_devices(hass, device_data, runtime_mocks):
    first_entry = await setup_entry(hass, device_data)

    second_data = {
        **device_data,
        CONF_DEVICE_ID: "heatmi-test-002",
        CONF_NAME: "Heatmi Second",
        CONF_HOST: "192.168.1.101",
    }

    second_entry = await setup_entry(hass, second_data)

    start_session(
        first_entry.runtime_data,
        zone1=create_zone(target_temperature=30),
    )

    start_session(
        second_entry.runtime_data,
        zone1=create_zone(target_temperature=40),
    )

    first_report = await async_get_config_entry_diagnostics(hass, first_entry)
    second_report = await async_get_config_entry_diagnostics(hass, second_entry)

    assert first_report["basic_state"]["zone1"]["data"]["target_temperature"] == 30
    assert second_report["basic_state"]["zone1"]["data"]["target_temperature"] == 40
