
"""Climate entities for Heatmi heating zones."""

from homeassistant.components.climate import ClimateEntity
from homeassistant.components.climate.const import ClimateEntityFeature, HVACMode
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError

from .entity import HeatmiEntity


async def async_setup_entry(hass, entry, async_add_entities):
    """Set up Heatmi heating zone entities."""

    coordinator = entry.runtime_data
    added_zones: set[int] = set()

    @callback
    def discover_zones():
        """Add heating zones when their data becomes available."""

        entities = []

        for zone_number in (1, 2):

            if zone_number in added_zones:
                continue

            section = coordinator.state.zone1 if zone_number == 1 else coordinator.state.zone2

            if not section.available or section.data is None:
                continue

            entities.append(HeatmiClimateEntity(coordinator, entry, zone_number))
            added_zones.add(zone_number)

        if entities:
            async_add_entities(entities)

    entry.async_on_unload(coordinator.async_add_listener(discover_zones))

    discover_zones()


class HeatmiClimateEntity(HeatmiEntity, ClimateEntity):
    """Control a Heatmi heating zone."""

    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_target_temperature_step = 1.0
    _attr_precision = 1.0

    _attr_hvac_modes = [HVACMode.OFF, HVACMode.HEAT]

    _attr_current_temperature = None
    _attr_hvac_action = None

    _enable_turn_on_off_backwards_compatibility = False

    def __init__(self, coordinator, entry, zone_number: int):

        super().__init__(coordinator, entry, f"zone{zone_number}")

        self.zone_number = zone_number

    @property
    def zone_section(self):
        """Return the state section for this heating zone."""

        if self.zone_number == 1:
            return self.coordinator.state.zone1

        return self.coordinator.state.zone2

    @property
    def zone(self):
        """Return the latest heating zone data."""

        return self.zone_section.data

    @property
    def available(self) -> bool:
        """Return whether the heating zone is available."""

        return (
            super().available
            and self.zone_section.available
            and self.zone is not None
            and self.zone.enabled is not None
        )

    @property
    def hvac_mode(self) -> HVACMode | None:
        """Return the current heating mode."""

        zone = self.zone

        if zone is None or zone.enabled is None:
            return None

        return HVACMode.HEAT if zone.enabled else HVACMode.OFF

    @property
    def target_temperature(self) -> float | None:
        """Return the target water temperature."""

        zone = self.zone

        return zone.target_temperature if zone is not None else None

    @property
    def min_temp(self) -> float:
        """Return the minimum allowed target temperature."""

        zone = self.zone

        return zone.min_temperature if zone is not None else super().min_temp

    @property
    def max_temp(self) -> float:
        """Return the maximum allowed target temperature."""

        zone = self.zone

        return zone.max_temperature if zone is not None else super().max_temp

    @property
    def supported_features(self) -> ClimateEntityFeature:
        """Return currently supported control features."""

        features = ClimateEntityFeature.TURN_ON | ClimateEntityFeature.TURN_OFF

        zone = self.zone

        if zone is not None and zone.min_temperature < zone.max_temperature:
            features |= ClimateEntityFeature.TARGET_TEMPERATURE

        return features

    def _ensure_available(self) -> None:
        """Prevent control operations when the zone is unavailable."""

        if not self.available:
            raise HomeAssistantError("Heating zone is unavailable.")

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Enable or disable the heating zone."""

        self._ensure_available()

        if hvac_mode not in self.hvac_modes:
            raise HomeAssistantError("Unsupported heating mode.")

        try:
            await self.coordinator.client.set_zone_enabled(self.zone_number, hvac_mode == HVACMode.HEAT)

        except Exception as error:
            raise HomeAssistantError("Unable to change heating mode.") from error

    async def async_turn_on(self) -> None:
        """Enable the heating zone."""

        await self.async_set_hvac_mode(HVACMode.HEAT)

    async def async_turn_off(self) -> None:
        """Disable the heating zone."""

        await self.async_set_hvac_mode(HVACMode.OFF)

    async def async_set_temperature(self, **kwargs) -> None:
        """Change the target water temperature."""

        self._ensure_available()

        temperature = kwargs.get(ATTR_TEMPERATURE)
        hvac_mode = kwargs.get("hvac_mode")

        if hvac_mode is not None and hvac_mode not in self.hvac_modes:
            raise HomeAssistantError("Unsupported heating mode.")

        if temperature is None:

            if hvac_mode is not None:
                await self.async_set_hvac_mode(hvac_mode)

            return

        zone = self.zone

        if zone.min_temperature >= zone.max_temperature:
            raise HomeAssistantError("Manual temperature adjustment is unavailable.")

        if isinstance(temperature, bool) or not isinstance(temperature, (int, float)):
            raise HomeAssistantError("Invalid target temperature.")

        if not zone.min_temperature <= temperature <= zone.max_temperature:
            raise HomeAssistantError("Target temperature is outside the allowed range.")

        if not float(temperature).is_integer():
            raise HomeAssistantError("Target temperature must be a whole number.")

        temperature = int(temperature)

        try:

            if hvac_mode is None:
                await self.coordinator.client.set_zone_temperature(self.zone_number, temperature)

            else:
                await self.coordinator.client.set_zone(self.zone_number, hvac_mode == HVACMode.HEAT, temperature)

        except Exception as error:
            raise HomeAssistantError("Unable to change heating temperature.") from error
