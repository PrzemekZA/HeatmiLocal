"""Verify repair issues against the actual Home Assistant issue registry."""

import json
from pathlib import Path

import pytest

from homeassistant.helpers import issue_registry as ir

from custom_components.heatmi_local.const import DOMAIN
from custom_components.heatmi_local.diagnostics import async_get_config_entry_diagnostics
from custom_components.heatmi_local.heatmi.state import HeatmiConnectionStatus
from test_ha_entities import create_dhw, create_zone, setup_entry, start_session


TERMINAL = (HeatmiConnectionStatus.AUTHENTICATION_FAILED, HeatmiConnectionStatus.UNSUPPORTED_DEVICE)


def get_issue(hass, entry, status):
    return ir.async_get(hass).async_get_issue(DOMAIN, f"{status.value}_{entry.entry_id}")


@pytest.mark.parametrize("status", TERMINAL)
async def test_terminal_failure_creates_issue_and_recovery_clears_it(hass, device_data, runtime_mocks, status):
    entry = await setup_entry(hass, device_data)
    coordinator = entry.runtime_data
    state = coordinator.state
    start_session(coordinator, zone1=create_zone(), dhw=create_dhw())
    state.set_connection_failure(state.session_id, status, "private credentials")
    await hass.async_block_till_done()
    issue = get_issue(hass, entry, status)
    assert issue is not None
    assert issue.severity == ir.IssueSeverity.ERROR
    assert issue.translation_key == status.value
    assert not issue.is_fixable
    assert not coordinator.available
    report = await async_get_config_entry_diagnostics(hass, entry)
    assert report["connection"]["status"] == status.value
    assert not report["connection"]["is_ready"]
    start_session(coordinator, zone1=create_zone(), dhw=create_dhw())
    await hass.async_block_till_done()
    assert get_issue(hass, entry, status) is None


async def test_transient_disconnect_does_not_create_issue(hass, device_data, runtime_mocks):
    entry = await setup_entry(hass, device_data)
    state = entry.runtime_data.state
    state.set_disconnected(state.start_session(), "Timeout", reconnecting=True)
    await hass.async_block_till_done()
    assert all(get_issue(hass, entry, status) is None for status in TERMINAL)


@pytest.mark.parametrize("status", TERMINAL)
async def test_unload_removes_issue_and_listener(hass, device_data, runtime_mocks, status):
    entry = await setup_entry(hass, device_data)
    state = entry.runtime_data.state
    state.set_connection_failure(state.start_session(), status, "private data")
    assert get_issue(hass, entry, status) is not None
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert get_issue(hass, entry, status) is None
    state.set_connection_failure(state.start_session(), status, "late report")
    assert get_issue(hass, entry, status) is None


async def test_issues_are_independent_for_multiple_entries(hass, device_data, runtime_mocks):
    first = await setup_entry(hass, device_data)
    second = await setup_entry(hass, {**device_data, "device_id": "other-device", "name": "Other heat pump"})
    status = TERMINAL[0]
    for entry in (first, second):
        state = entry.runtime_data.state
        state.set_connection_failure(state.start_session(), status, "private data")
        assert get_issue(hass, entry, status) is not None
    assert await hass.config_entries.async_unload(first.entry_id)
    await hass.async_block_till_done()
    assert get_issue(hass, first, status) is None
    assert get_issue(hass, second, status) is not None


@pytest.mark.parametrize("filename", ("strings.json", "translations/en.json", "translations/pl.json"))
def test_issue_translations(filename):
    base = Path(__file__).resolve().parents[1] / "custom_components" / DOMAIN
    issues = json.loads((base / filename).read_text(encoding="utf-8"))["issues"]
    for status in TERMINAL:
        assert issues[status.value]["title"]
        assert issues[status.value]["description"]
