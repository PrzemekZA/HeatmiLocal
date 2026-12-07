"""Button entities for the Heatmi Local integration."""

from homeassistant.components.button import ButtonEntity
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import EntityCategory

from .entity import HeatmiEntity
from .heatmi.error_messages import safe_error_message


async def async_setup_entry(hass, entry, async_add_entities):
    """Set up Heatmi button entities."""

    coordinator = entry.runtime_data

    async_add_entities([
        HeatmiRefreshParametersButton(coordinator, entry),
    ])


class HeatmiRefreshParametersButton(HeatmiEntity, ButtonEntity):
    """Refresh all configuration parameter groups."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = True
    _attr_icon = "mdi:refresh"

    def __init__(self, coordinator, entry) -> None:

        super().__init__(coordinator, entry, "refresh_parameters")

    async def async_press(self) -> None:
        """Refresh all configuration parameter groups."""

        if not self.available:
            raise HomeAssistantError("Heatmi is not available.")

        try:

            await self.coordinator.client.refresh_all_parameter_groups()

        except Exception as error:

            raise HomeAssistantError(
                f"Unable to refresh configuration parameters: {safe_error_message(error)}"
            ) from None