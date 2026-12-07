"""Test the repair monitor without importing Home Assistant."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.heatmi_local.connection_repairs import _register_connection_repairs
from custom_components.heatmi_local.const import DOMAIN
from custom_components.heatmi_local.heatmi.state import HeatmiConnectionStatus, HeatmiState


TERMINAL = (HeatmiConnectionStatus.AUTHENTICATION_FAILED, HeatmiConnectionStatus.UNSUPPORTED_DEVICE)


@pytest.fixture
def runtime():
    hass = object()
    entry = SimpleNamespace(entry_id="entry-one", async_on_unload=MagicMock(), title="Private name")
    state = HeatmiState()
    registry = MagicMock()
    _register_connection_repairs(hass, entry, state, registry)
    yield hass, entry, state, registry
    entry.async_on_unload.call_args.args[0]()


def test_initial_transient_states_do_not_create_issues(runtime):
    _, _, state, registry = runtime
    state.set_connecting()
    session = state.start_session()
    state.set_disconnected(session, "private address", reconnecting=True)
    registry.async_create_issue.assert_not_called()


@pytest.mark.parametrize("status", TERMINAL)
def test_create_once_and_recover(runtime, status):
    hass, entry, state, registry = runtime
    session = state.start_session()
    state.set_connection_failure(session, status, "private local key")
    state.set_connection_failure(session, status, "private local key")
    registry.async_create_issue.assert_called_once_with(
        hass, DOMAIN, f"{status.value}_{entry.entry_id}",
        is_fixable=False, is_persistent=False,
        severity=registry.IssueSeverity.ERROR, translation_key=status.value,
    )
    registry.async_delete_issue.reset_mock()
    state.set_connecting(reconnecting=True)
    registry.async_delete_issue.assert_not_called()
    state.set_ready(state.start_session())
    registry.async_delete_issue.assert_called_once_with(hass, DOMAIN, f"{status.value}_{entry.entry_id}")


def test_replacement_and_unload(runtime):
    hass, entry, state, registry = runtime
    session = state.start_session()
    state.set_connection_failure(session, TERMINAL[0], "private address")
    registry.reset_mock()
    state.set_connection_failure(session, TERMINAL[1], "private address")
    registry.async_create_issue.assert_called_once()
    registry.async_delete_issue.assert_called_once_with(hass, DOMAIN, "authentication_failed_entry-one")
    close = entry.async_on_unload.call_args.args[0]
    close()
    registry.reset_mock()
    close()
    state.set_connection_failure(session, TERMINAL[0], "private address")
    registry.async_create_issue.assert_not_called()
    registry.async_delete_issue.assert_not_called()


@pytest.mark.parametrize("status", TERMINAL)
def test_failure_before_monitor_registration(status):
    hass = object()
    state = HeatmiState()
    entry = SimpleNamespace(entry_id="entry-two", async_on_unload=MagicMock())
    registry = MagicMock()
    state.set_connection_failure(state.start_session(), status, "private address")
    _register_connection_repairs(hass, entry, state, registry)
    try:
        registry.async_create_issue.assert_called_once()
        assert registry.async_create_issue.call_args.args[2] == f"{status.value}_entry-two"
    finally:
        entry.async_on_unload.call_args.args[0]()


def test_registration_failure_removes_listener():
    state = HeatmiState()
    registry = MagicMock()
    entry = SimpleNamespace(entry_id="entry-three", async_on_unload=MagicMock(side_effect=RuntimeError))
    with pytest.raises(RuntimeError):
        _register_connection_repairs(object(), entry, state, registry)
    registry.reset_mock()
    state.set_connection_failure(state.start_session(), TERMINAL[0], "private data")
    registry.async_create_issue.assert_not_called()
