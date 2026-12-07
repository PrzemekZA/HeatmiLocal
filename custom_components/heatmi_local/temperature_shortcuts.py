"""Persist per-thermostat shortcuts without sending commands to the heat pump."""

from __future__ import annotations

import asyncio
import math

from homeassistant.auth.permissions.const import POLICY_CONTROL, POLICY_READ
from homeassistant.components import websocket_api
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
import voluptuous as vol

from .const import DOMAIN

MAX_SHORTCUTS = 12
DATA_KEY = f"{DOMAIN}_temperature_shortcuts"


def validate_shortcuts(values, previous, minimum, maximum):
    """Keep old presets after limits change, but validate any newly added value."""
    if not isinstance(values, list) or len(values) > MAX_SHORTCUTS:
        raise ValueError("Invalid shortcut list.")
    if any(type(value) is not int or not -100 <= value <= 200 for value in values):
        raise ValueError("Invalid shortcut temperature.")
    if len(set(values)) != len(values):
        raise ValueError("Duplicate shortcut temperature.")
    if any(value not in previous for value in values):
        if not all(type(v) in (float, int) and math.isfinite(v) for v in (minimum, maximum)) or minimum >= maximum:
            raise ValueError("Temperature limits are not available.")
        if any(value not in previous and not minimum <= value <= maximum for value in values):
            raise ValueError("Shortcut is outside temperature limits.")
    return list(values)


class TemperatureShortcuts:
    """Serialize reads and writes to one HA storage document."""

    def __init__(self, hass):
        self.store = Store(hass, 1, f"{DOMAIN}.temperature_shortcuts", atomic_writes=True)
        self.lock = asyncio.Lock()
        self.data = None

    async def _load(self):
        if self.data is None:
            self.data = await self.store.async_load() or {}

    async def get(self, key):
        async with self.lock:
            await self._load()
            return list(self.data.get(key, []))

    async def save(self, key, values, expected, minimum, maximum):
        async with self.lock:
            await self._load()
            previous = self.data.get(key, [])
            if expected != previous:
                raise ValueError("Shortcuts changed. Reopen the editor.")
            values = validate_shortcuts(values, previous, minimum, maximum)
            updated = {**self.data, key: values}
            await self.store.async_save(updated)
            # HA Store can log an I/O failure without raising it. Verify the write.
            if await self.store.async_load() != updated:
                raise OSError("Unable to verify saved shortcuts.")
            self.data = updated
            return values


def _get_key(hass, entity_id):
    entry = er.async_get(hass).async_get(entity_id)
    if entry is None or entry.platform != DOMAIN or not entry.config_entry_id:
        return None
    role = entry.unique_id.rsplit("_", 1)[-1]
    if (entity_id.startswith("climate.") and role in ("zone1", "zone2")) or (entity_id.startswith("water_heater.") and role == "dhw"):
        return f"{entry.config_entry_id}:{role}"
    return None


@websocket_api.websocket_command({vol.Required("type"): "heatmi_local/shortcuts/get", vol.Required("entity_id"): str})
@websocket_api.async_response
async def websocket_get(hass, connection, msg):
    entity_id = msg["entity_id"]
    if not connection.user.permissions.check_entity(entity_id, POLICY_READ):
        connection.send_error(msg["id"], "unauthorized", "Permission denied.")
        return
    key = _get_key(hass, entity_id)
    if key is None:
        connection.send_error(msg["id"], "not_found", "Heatmi thermostat not found.")
        return
    try:
        values = await hass.data[DATA_KEY].get(key)
    except Exception:
        connection.send_error(msg["id"], "storage_error", "Unable to read shortcuts.")
        return
    connection.send_result(msg["id"], values)


@websocket_api.websocket_command({vol.Required("type"): "heatmi_local/shortcuts/save", vol.Required("entity_id"): str, vol.Required("values"): list, vol.Required("expected"): list})
@websocket_api.async_response
async def websocket_save(hass, connection, msg):
    entity_id = msg["entity_id"]
    if not connection.user.permissions.check_entity(entity_id, POLICY_CONTROL):
        connection.send_error(msg["id"], "unauthorized", "Permission denied.")
        return
    key = _get_key(hass, entity_id)
    if key is None:
        connection.send_error(msg["id"], "not_found", "Heatmi thermostat not found.")
        return
    state = hass.states.get(entity_id)
    attributes = state.attributes if state is not None and state.state not in ("unavailable", "unknown") else {}
    minimum = attributes.get("heatmi_min_temperature")
    maximum = attributes.get("heatmi_max_temperature")
    try:
        values = await hass.data[DATA_KEY].save(key, msg["values"], msg["expected"], minimum, maximum)
    except ValueError:
        connection.send_error(msg["id"], "invalid_shortcuts", "Invalid or outdated shortcuts. Reopen the editor.")
        return
    except Exception:
        connection.send_error(msg["id"], "storage_error", "Unable to save shortcuts.")
        return
    connection.send_result(msg["id"], values)


def async_setup_shortcuts(hass):
    """Register the permission-checked WebSocket API once per HA process."""
    if DATA_KEY in hass.data:
        return
    hass.data[DATA_KEY] = TemperatureShortcuts(hass)
    websocket_api.async_register_command(hass, websocket_get)
    websocket_api.async_register_command(hass, websocket_save)
