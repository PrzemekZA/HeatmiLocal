
"""Binary sensor entities for Heatmi heat pumps."""

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import callback

from .entity import HeatmiEntity


HEATING_SECTIONS = ("zone1", "zone2", "dhw")


async def async_setup_entry(hass, entry, async_add_entities):
    """Set up Heatmi binary sensor entities."""

    coordinator = entry.runtime_data
    added_sensors: set[str] = set()

    @callback
    def discover_sensors():
        """Add binary sensors when their data becomes available."""

        entities = []

        for section_key in HEATING_SECTIONS:

            section = getattr(coordinator.state, section_key)

            if not section.available or section.data is None:
                continue

            heating_key = f"{section_key}_heating_active"
            if heating_key not in added_sensors and section.data.heating_active is not None:
                entities.append(HeatmiHeatingActiveSensor(coordinator, entry, section_key))
                added_sensors.add(heating_key)

            defrost_key = f"{section_key}_defrost"
            if defrost_key not in added_sensors and section.data.defrost_flag is not None:
                entities.append(HeatmiDefrostSensor(coordinator, entry, section_key))
                added_sensors.add(defrost_key)

        if entities:
            async_add_entities(entities)

    entry.async_on_unload(coordinator.async_add_listener(discover_sensors))

    discover_sensors()


class HeatmiHeatingActiveSensor(HeatmiEntity, BinarySensorEntity):
    """Heating activity for a Heatmi heating zone or DHW."""

    _attr_device_class = BinarySensorDeviceClass.HEAT
    _attr_entity_registry_enabled_default = True

    def __init__(self, coordinator, entry, section_key: str):

        super().__init__(coordinator, entry, f"{section_key}_heating_active")

        self.section_key = section_key

    @property
    def section(self):
        """Return the corresponding Heatmi state section."""

        return getattr(self.coordinator.state, self.section_key)

    @property
    def available(self) -> bool:
        """Return whether the heating activity is available."""

        section = self.section

        return (
            super().available
            and section.available
            and section.data is not None
            and section.data.heating_active is not None
        )

    @property
    def is_on(self) -> bool | None:
        """Return the current heating activity."""

        data = self.section.data

        return data.heating_active if data is not None else None


class HeatmiDefrostSensor(HeatmiEntity, BinarySensorEntity):
    """Defrost activity attributed to one actively heating section."""

    _attr_device_class = BinarySensorDeviceClass.RUNNING
    _attr_icon = "mdi:snowflake-melt"
    _attr_entity_registry_enabled_default = True

    def __init__(self, coordinator, entry, section_key: str):

        super().__init__(coordinator, entry, f"{section_key}_defrost")

        self.section_key = section_key

    @property
    def section(self):
        """Return the corresponding Heatmi state section."""

        return getattr(self.coordinator.state, self.section_key)

    @property
    def available(self) -> bool:
        """Return whether the defrost activity is known and current."""

        section = self.section

        return (
            super().available
            and section.available
            and section.data is not None
            and section.data.defrost_active is not None
        )

    @property
    def is_on(self) -> bool | None:
        """Return the current defrost activity for this section."""

        data = self.section.data

        return data.defrost_active if data is not None else None
