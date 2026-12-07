
"""Diagnostics support for Heatmi Local."""

from homeassistant.const import CONF_HOST, CONF_NAME
from homeassistant.loader import async_get_integration

from .const import CONF_DEVICE_ID, CONF_LOCAL_KEY, DOMAIN
from .heatmi.diagnostics import collect_diagnostics


async def async_get_config_entry_diagnostics(hass, entry):
    """Return safe diagnostics for a Heatmi configuration entry."""

    integration = await async_get_integration(hass, DOMAIN)
    coordinator = getattr(entry, "runtime_data", None)

    integration_info = {
        "domain": DOMAIN,
        "version": integration.version,
        "runtime_available": coordinator is not None,
    }

    if coordinator is None:
        return {
            "integration": integration_info,
        }

    integration_info.update({
        "is_running": coordinator.is_running,
        "available": coordinator.available,
    })

    return {
        "integration": integration_info,
        **collect_diagnostics(
            coordinator.client,
            coordinator.scheduler,
            sensitive_values=tuple(entry.data.get(key) for key in (CONF_HOST, CONF_NAME, CONF_DEVICE_ID, CONF_LOCAL_KEY)),
        ),
    }
