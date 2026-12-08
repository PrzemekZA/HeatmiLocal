
"""Climate entities for Heatmi heating zones."""

from homeassistant.components.climate import ClimateEntity
from homeassistant.components.climate.const import ClimateEntityFeature, HVACAction, HVACMode
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError

from .configuration_enum import (
    get_configuration_enum_name,
    get_configuration_enum_options,
    get_configuration_enum_raw_value,
)
from .entity import HeatmiEntity
from .heatmi.error_messages import safe_error_message
from .heatmi.parameter_write_policy import HeatmiParameterWritePolicy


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

    # Define only the temperature API supported by the installed HA version.
    if hasattr(ClimateEntity, "native_target_temperature"):
        _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
        _attr_native_current_temperature = None
    else:
        _attr_temperature_unit = UnitOfTemperature.CELSIUS
        _attr_current_temperature = None
    _attr_target_temperature_step = 1.0
    _attr_precision = 1.0

    _attr_hvac_modes = [HVACMode.OFF, HVACMode.HEAT]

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
    def _reported_target_temperature(self) -> float | None:
        """Return the target water temperature."""

        zone = self.zone

        return zone.target_temperature if zone is not None else None

    if hasattr(ClimateEntity, "native_target_temperature"):
        native_target_temperature = _reported_target_temperature
    else:
        target_temperature = _reported_target_temperature

    @property
    def hvac_action(self) -> HVACAction | None:
        """Report actual activity, independently of the selected HVAC mode."""
        if not self.available:
            return None
        if self.zone.heating_active is None:
            return None
        if self.zone.heating_active:
            return HVACAction.HEATING
        return HVACAction.IDLE if self.zone.enabled else HVACAction.OFF

    @property
    def _curve_parameter(self):
        """Resolve a fresh, correctly identified curve parameter."""
        state = self.coordinator.state
        parameter_id = 0x01B5 if self.zone_number == 1 else 0x01B7
        rule = HeatmiParameterWritePolicy.get_rule(parameter_id)
        section = state.get_parameter_group(rule.group_index)
        if not section.available or section.session_id != state.session_id:
            return None
        parameter = state.get_parameter(rule.group_index, rule.parameter_index)
        if (
            parameter is None
            or parameter.id != rule.parameter_id
            or parameter.group_index != rule.group_index
            or parameter.index != rule.parameter_index
            or not parameter.has_value
            or not parameter.is_enum
            or parameter.enum_dictionary_id != rule.enum_dictionary_id
        ):
            return None
        return parameter

    def _curve_options(self, *, writable_only=False):
        """Use exactly the same enumeration resolver and policy as Select."""
        parameter = self._curve_parameter
        if parameter is None or not self.available:
            return ()
        return get_configuration_enum_options(self.coordinator.state, parameter, writable_only=writable_only)

    @property
    def preset_modes(self) -> list[str]:
        """Expose the currently permitted heating curves as HA presets."""
        return [option.name for option in self._curve_options(writable_only=True)]

    @property
    def preset_mode(self) -> str | None:
        """Return the confirmed curve if it is selectable."""
        parameter = self._curve_parameter
        if parameter is None:
            return None
        return get_configuration_enum_name(self._curve_options(writable_only=True), parameter.raw_value)

    @property
    def manual_temperature_available(self) -> bool:
        """Allow manual adjustment only when fresh limits and curve agree."""
        if not self.available or not self.coordinator.state.is_zone_temperature_writable(self.zone_number):
            return False
        parameter = self._curve_parameter
        return parameter is None or parameter.raw_value == 0

    @property
    def extra_state_attributes(self) -> dict:
        """Keep the reported water setpoint visible even without a writable feature."""
        zone = self.zone if self.available else None
        parameter = self._curve_parameter if zone is not None else None
        return {
            "heatmi_thermostat": True,
            "defrost_entity_id": self._defrost_entity_id(),
            "target_water_temperature": zone.target_temperature if zone is not None else None,
            "heatmi_min_temperature": zone.min_temperature if zone is not None else None,
            "heatmi_max_temperature": zone.max_temperature if zone is not None else None,
            "heating_active": zone.heating_active if zone is not None else None,
            "heating_emitter_type": (
                zone.heating_emitter_type.name.lower()
                if zone is not None and zone.heating_emitter_type is not None else None
            ),
            "manual_temperature_available": self.manual_temperature_available,
            "heating_curve_active": parameter.raw_value != 0 if parameter is not None else None,
            "heating_curve": get_configuration_enum_name(self._curve_options(), parameter.raw_value) if parameter is not None else None,
        }

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """Set a heating curve through the existing guarded Core write path."""
        self._ensure_available()
        raw_value = get_configuration_enum_raw_value(self._curve_options(writable_only=True), preset_mode)
        if raw_value is None:
            raise HomeAssistantError("Requested heating curve is not currently allowed.")
        try:
            await self.coordinator.client.set_heating_curve(self.zone_number, raw_value)
        except Exception as error:
            raise HomeAssistantError(safe_error_message(error)) from None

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

        if self.manual_temperature_available:
            features |= ClimateEntityFeature.TARGET_TEMPERATURE

        if self.preset_modes:
            features |= ClimateEntityFeature.PRESET_MODE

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

        except Exception:
            raise HomeAssistantError("Unable to change heating mode.") from None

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

        if not self.manual_temperature_available:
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

        except Exception:
            raise HomeAssistantError("Unable to change heating temperature.") from None
