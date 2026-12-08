
"""Base entity for the Heatmi Local integration."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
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

    def _defrost_entity_id(self) -> str | None:
        """Resolve the matching defrost binary sensor by its stable registry key."""
        hass = getattr(self, "hass", None)
        if hass is None:
            return None
        registry = er.async_get(hass)
        entity_id = registry.async_get_entity_id("binary_sensor", DOMAIN, f"{self.unique_id}_defrost")
        entry = registry.async_get(entity_id) if entity_id is not None else None
        return entity_id if entry is not None and entry.disabled_by is None else None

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


class HeatmiDictionaryNamedEntity(HeatmiEntity):
    """An entity named by the pump dictionary, not HA translations."""

    def _resolve_dictionary_name(self) -> str:
        """Return the current dictionary name or a technical fallback."""
        raise NotImplementedError

    @callback
    def _refresh_dictionary_name(self) -> None:
        """Update the integration name without changing registry user settings."""
        name = self._resolve_dictionary_name()
        if getattr(self, "_attr_name", None) == name:
            return
        self._attr_translation_key = None
        self._attr_name = name
        # During construction HA has not assigned a registry entry yet.
        if getattr(self, "hass", None) is not None and self.entity_id is not None:
            registry = er.async_get(self.hass)
            entry = registry.async_get(self.entity_id)
            if entry is not None and entry.original_name != name:
                self.registry_entry = registry.async_update_entity(
                    self.entity_id, original_name=name, translation_key=None
                )

    @callback
    def _handle_state_update(self) -> None:
        """Refresh the dictionary name before publishing the latest state."""
        self._refresh_dictionary_name()
        super()._handle_state_update()
