"""Home Assistant integration for Heatmi heat pumps."""

from __future__ import annotations

import logging

from pathlib import Path
from typing import TYPE_CHECKING

from .const import DOMAIN

# The protocol library is also tested without Home Assistant installed.
try:
    from homeassistant.helpers import config_validation as cv
except ModuleNotFoundError as err:
    if err.name != "homeassistant":
        raise
    cv = None

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN) if cv is not None else None

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

PLATFORMS = ("climate", "water_heater", "sensor", "binary_sensor", "select", "button")


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Register the thermostat panel and optional dashboard card once per HA process."""

    if "frontend" not in hass.config.components:
        return True

    url = "/heatmi_local/heatmi-thermostat-card.js"
    path = Path(__file__).parent / "frontend" / "heatmi-thermostat-card.js"
    try:
        from homeassistant.components.frontend import add_extra_js_url
        from homeassistant.components.http import StaticPathConfig
        from homeassistant.components.panel_custom import async_register_panel

        from .temperature_shortcuts import async_setup_shortcuts

        from .settings import async_setup_settings

        async_setup_shortcuts(hass)
        async_setup_settings(hass)
        # Serve only the explicit public frontend assets.
        static_paths = [StaticPathConfig(url, str(path), False)]
        static_paths.extend(
            StaticPathConfig(f"/heatmi_local/icons/{name}.svg", str(path.parent / "icons" / f"{name}.svg"), False)
            for name in ("floor_heating", "radiator", "dhw", "defrost", "unknown")
        )
        static_paths.append(StaticPathConfig("/heatmi_local/icons/defrost.png", str(path.parent / "icons" / "defrost.png"), False))
        await hass.http.async_register_static_paths(static_paths)
        add_extra_js_url(hass, url)
        await async_register_panel(
            hass,
            frontend_url_path="heatmi-local",
            webcomponent_name="heatmi-thermostat-panel",
            sidebar_title="Heatmi Local",
            sidebar_icon="mdi:heat-pump",
            module_url=url,
            embed_iframe=False,
            trust_external=False,
            require_admin=False,
        )
    except Exception:
        _LOGGER.warning("Unable to register Heatmi thermostat frontend.")

    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up a Heatmi configuration entry."""

    from homeassistant.const import CONF_HOST, CONF_PORT, EVENT_HOMEASSISTANT_STOP
    from homeassistant.exceptions import ConfigEntryError, ConfigEntryNotReady

    from .const import (
        CONF_DEVICE_ID,
        CONF_LOCAL_KEY,
        CONF_SYSTEM_STATUS_INTERVAL,
        CONF_MODULE_STATUS_INTERVAL,
        CONF_MAIN_PARAMETERS_INTERVAL,
        DEFAULT_PORT,
        DEFAULT_SYSTEM_STATUS_INTERVAL,
        DEFAULT_MODULE_STATUS_INTERVAL,
        DEFAULT_MAIN_PARAMETERS_INTERVAL,
        STORAGE_DIRECTORY,
    )

    from .connection_repairs import async_setup_connection_repairs
    from .coordinator import HeatmiCoordinator
    from .heatmi.client import HeatmiClient
    from .heatmi.device import TuyaDevice33
    from .heatmi.dictionary_storage import HeatmiJsonDictionaryStorage
    from .heatmi.dictionary_overrides_storage import HeatmiJsonDictionaryOverridesStorage
    from .heatmi.scheduler import HeatmiScheduler, HeatmiSchedulerConfig
    from .validation import is_valid_device_id

    data = entry.data
    options = entry.options

    device_id = data[CONF_DEVICE_ID]

    if not is_valid_device_id(device_id):
        raise ConfigEntryError("Invalid Heatmi device ID.")

    storage_path = Path(
        hass.config.path(
            ".storage",
            STORAGE_DIRECTORY,
            device_id,
        )
    )

    dictionary_storage = HeatmiJsonDictionaryStorage(
        storage_path / "dictionary.json",
        device_id,
    )

    overrides_storage = HeatmiJsonDictionaryOverridesStorage(
        storage_path / "overrides.json",
        device_id,
    )

    device = TuyaDevice33(
        ip_address=data[CONF_HOST],
        device_id=device_id,
        local_key=data[CONF_LOCAL_KEY],
        port=data.get(CONF_PORT, DEFAULT_PORT),
    )

    client = HeatmiClient(
        device,
        dictionary_storage,
        overrides_storage,
    )

    scheduler_config = HeatmiSchedulerConfig(
        system_status_interval=options.get(
            CONF_SYSTEM_STATUS_INTERVAL,
            DEFAULT_SYSTEM_STATUS_INTERVAL,
        ),
        module_status_interval=options.get(
            CONF_MODULE_STATUS_INTERVAL,
            DEFAULT_MODULE_STATUS_INTERVAL,
        ),
        main_parameters_interval=options.get(
            CONF_MAIN_PARAMETERS_INTERVAL,
            DEFAULT_MAIN_PARAMETERS_INTERVAL,
        ),
    )

    scheduler = HeatmiScheduler(client, scheduler_config)
    coordinator = HeatmiCoordinator(client, scheduler)

    try:
        await coordinator.async_start()

    except Exception:
        raise ConfigEntryNotReady(
            "Cannot initialize Heatmi runtime."
        ) from None

    entry.runtime_data = coordinator

    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        async_setup_connection_repairs(hass, entry, coordinator.state)
        from .settings import async_update_dictionary_issue

        async_update_dictionary_issue(hass, entry)

        async def async_stop_runtime(_event):
            """Stop owned TCP and scheduler tasks before Home Assistant exits."""
            await coordinator.async_stop()

        # HA shutdown does not necessarily unload config entries. Keep the
        # listener entry-scoped so a reload cannot retain the previous runtime.
        entry.async_on_unload(hass.bus.async_listen(EVENT_HOMEASSISTANT_STOP, async_stop_runtime))

    except BaseException:

        try:
            await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

        except Exception:
            _LOGGER.error("Unable to unload Heatmi platforms after setup failure.")

        finally:
            await coordinator.async_stop()

        raise

    entry.async_on_unload(
        entry.add_update_listener(async_update_listener)
    )

    _LOGGER.debug("Heatmi runtime and platforms initialized")

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a Heatmi configuration entry."""

    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

    if not unload_ok:
        return False

    coordinator = entry.runtime_data

    await coordinator.async_stop()

    _LOGGER.debug("Heatmi runtime and platforms stopped")

    return True


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Clear the persistent dictionary repair when the entry is deleted."""
    from homeassistant.helpers import issue_registry

    from .const import DOMAIN

    # Keep both dictionary files for reuse by the same physical device.
    # Unlike a reload, permanent removal must not leave an orphan repair.
    issue_registry.async_delete_issue(hass, DOMAIN, f"dictionary_overrides_{entry.entry_id}")


async def async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload the integration after configuration changes."""

    await hass.config_entries.async_reload(entry.entry_id)
