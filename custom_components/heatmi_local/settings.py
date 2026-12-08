"""Admin-only API for the Heatmi settings panel."""

import logging

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.helpers import issue_registry

from .const import DOMAIN, CONF_SYSTEM_STATUS_INTERVAL, CONF_MODULE_STATUS_INTERVAL, CONF_MAIN_PARAMETERS_INTERVAL
from .heatmi.dictionary_overrides import HeatmiDictionaryOverrides
from .heatmi.dictionary_storage import HeatmiDictionaryStorageError
from .heatmi.dictionary import HeatmiDictionaryVersionError
from .heatmi.settings import apply_edits, dictionary_groups, import_overrides, override_diff

_LOGGER = logging.getLogger(__name__)
INTERVALS = (CONF_SYSTEM_STATUS_INTERVAL, CONF_MODULE_STATUS_INTERVAL, CONF_MAIN_PARAMETERS_INTERVAL)


def validate_intervals(values):
    if set(values) != set(INTERVALS):
        raise ValueError("Invalid polling intervals.")
    for value in values.values():
        if type(value) is not int or (value != 0 and not 5 <= value <= 86400):
            raise ValueError("Intervals must be 0 or 5–86400 seconds.")
    return dict(values)


def async_update_dictionary_issue(hass, entry):
    client = entry.runtime_data.client
    issue_id = f"dictionary_overrides_{entry.entry_id}"
    if client.overrides_error:
        issue_registry.async_create_issue(hass, DOMAIN, issue_id, is_fixable=False,
                                          is_persistent=True, severity=issue_registry.IssueSeverity.WARNING,
                                          translation_key="dictionary_overrides")
    else:
        issue_registry.async_delete_issue(hass, DOMAIN, issue_id)


def _get_entry(hass, entry_id):
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != DOMAIN:
        raise ValueError("Heatmi entry not found.")
    coordinator = getattr(entry, "runtime_data", None)
    if coordinator is None or not coordinator.is_running:
        raise ValueError("Heatmi entry is not running.")
    return entry, coordinator


def _snapshot(coordinator):
    client = coordinator.client
    return {"groups": dictionary_groups(client.resolver), "overrides": client.resolver.overrides.to_dict(),
            "recovery": client.overrides_error,
            "intervals": {key: getattr(coordinator.scheduler.config, key) for key in INTERVALS}}


@websocket_api.websocket_command({vol.Required("type"): "heatmi_local/settings/list"})
@websocket_api.async_response
async def websocket_list(hass, connection, msg):
    if not connection.user.is_admin:
        connection.send_error(msg["id"], "unauthorized", "Administrator required.")
        return
    entries = []
    for entry in hass.config_entries.async_entries(DOMAIN):
        coordinator = getattr(entry, "runtime_data", None)
        if coordinator is not None and coordinator.is_running:
            entries.append({"id": entry.entry_id, "title": entry.title})
    connection.send_result(msg["id"], entries)


@websocket_api.websocket_command({vol.Required("type"): "heatmi_local/settings/action", vol.Required("entry_id"): str,
                                 vol.Required("action"): vol.In(("get", "intervals", "edit", "preview", "import", "recover", "raw")),
                                 vol.Optional("expected"): str, vol.Optional("intervals"): dict,
                                 vol.Optional("edits"): [{vol.Required("section"): str, vol.Required("key"): str, vol.Required("name"): str}],
                                 vol.Optional("document"): dict, vol.Optional("mode"): vol.In(("fill", "merge", "replace")),
                                 vol.Optional("confirm"): bool})
@websocket_api.async_response
async def websocket_action(hass, connection, msg):
    if not connection.user.is_admin:
        connection.send_error(msg["id"], "unauthorized", "Administrator required.")
        return
    try:
        entry, coordinator = _get_entry(hass, msg["entry_id"])
        client = coordinator.client
        action = msg["action"]
        if action == "intervals":
            values = validate_intervals(msg["intervals"])
            # Existing update listener reloads the entry; preserve other options.
            hass.config_entries.async_update_entry(entry, options={**entry.options, **values})
            connection.send_result(msg["id"], values)
            return
        async with client._lock:
            if not coordinator.is_running:
                raise ValueError("Heatmi entry is not running.")
            if action == "get":
                result = _snapshot(coordinator)
            elif action == "raw":
                if not client.overrides_error:
                    raise ValueError("Recovery is not required.")
                result = await client.overrides_storage.read_preserved()
            else:
                current = client.resolver.overrides
                if msg.get("expected") != current.updated_at.isoformat():
                    raise ValueError("Dictionary changed; reopen the editor.")
                if action == "preview":
                    candidate = import_overrides(current, msg["document"], msg["mode"])
                    result = override_diff(current, candidate)
                else:
                    if action == "recover":
                        if not client.overrides_error or not msg.get("confirm"):
                            raise ValueError("Explicit recovery confirmation required.")
                        candidate = HeatmiDictionaryOverrides(device_id=current.device_id)
                        if "document" in msg:
                            candidate = import_overrides(candidate, msg["document"], "replace")
                        await client.overrides_storage.recover(candidate)
                    else:
                        if client.overrides_error:
                            raise ValueError("Dictionary requires recovery.")
                        candidate = (apply_edits(client.resolver, msg["edits"]) if action == "edit"
                                     else import_overrides(current, msg["document"], msg["mode"]))
                        try:
                            await client.overrides_storage.save(candidate)
                        except (HeatmiDictionaryStorageError, HeatmiDictionaryVersionError):
                            client.overrides_error = True
                            client.resolver.replace_overrides(HeatmiDictionaryOverrides(device_id=current.device_id))
                            client.state.notify_dictionary_changed()
                            async_update_dictionary_issue(hass, entry)
                            raise
                    client.overrides_error = False
                    client.resolver.replace_overrides(candidate)
                    client.state.notify_dictionary_changed()
                    async_update_dictionary_issue(hass, entry)
                    result = _snapshot(coordinator)
        connection.send_result(msg["id"], result)
    except (ValueError, KeyError, TypeError):
        connection.send_error(msg["id"], "invalid_settings", "Invalid or outdated settings, or recovery required.")
    except Exception:
        _LOGGER.warning("Heatmi settings operation failed.", exc_info=False)
        connection.send_error(msg["id"], "storage_error", "Unable to complete settings operation.")


def async_setup_settings(hass):
    websocket_api.async_register_command(hass, websocket_list)
    websocket_api.async_register_command(hass, websocket_action)
