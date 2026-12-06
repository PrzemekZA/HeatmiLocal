
"""Base entity for the Heatmi Local integration."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import CONF_DEVICE_ID, DOMAIN
from .coordinator import HeatmiCoordinator


class HeatmiEntity(Entity):
    """Common base class for Heatmi entities."""

    _attr_should_poll = False
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: HeatmiCoordinator,
        entry: ConfigEntry,
        entity_key: str,
    ) -> None:

        self.coordinator = coordinator

        device_id = entry.data[CONF_DEVICE_ID]

        self._attr_unique_id = f"{device_id}_{entity_key}"
        self._attr_translation_key = entity_key

        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device_id)},
            name=entry.data[CONF_NAME],
            manufacturer="Heatmi",
            model="Heat pump",
        )

    @property
    def available(self) -> bool:
        """Return whether the heat pump is available."""

        return self.coordinator.available

    async def async_added_to_hass(self) -> None:
        """Subscribe to Heatmi state updates."""

        await super().async_added_to_hass()

        self.async_on_remove(
            self.coordinator.async_add_listener(
                self._handle_state_update
            )
        )

    @callback
    def _handle_state_update(self) -> None:
        """Update the Home Assistant entity state."""

        self.async_write_ha_state()
