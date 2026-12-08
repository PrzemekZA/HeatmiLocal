
"""Water heater entity for Heatmi domestic hot water."""

from homeassistant.components.water_heater import WaterHeaterEntity, WaterHeaterEntityFeature
from homeassistant.const import ATTR_TEMPERATURE, STATE_OFF, STATE_ON, UnitOfTemperature
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError

from .entity import HeatmiEntity


async def async_setup_entry(hass, entry, async_add_entities):
    """Set up the Heatmi domestic hot water entity."""

    coordinator = entry.runtime_data
    added = False

    @callback
    def discover_dhw():
        """Add the water heater when its data becomes available."""

        nonlocal added

        if added:
            return

        section = coordinator.state.dhw

        if not section.available or section.data is None:
            return

        added = True

        async_add_entities([
            HeatmiWaterHeaterEntity(coordinator, entry)
        ])

    entry.async_on_unload(coordinator.async_add_listener(discover_dhw))

    discover_dhw()


class HeatmiWaterHeaterEntity(HeatmiEntity, WaterHeaterEntity):
    """Control Heatmi domestic hot water."""

    if hasattr(WaterHeaterEntity, "native_target_temperature"):
        _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    else:
        _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_target_temperature_step = 1.0

    _attr_operation_list = [STATE_OFF, STATE_ON]

    def __init__(self, coordinator, entry):

        super().__init__(coordinator, entry, "dhw")

    @property
    def dhw_section(self):
        """Return the domestic hot water state section."""

        return self.coordinator.state.dhw

    @property
    def dhw(self):
        """Return the latest domestic hot water data."""

        return self.dhw_section.data

    @property
    def available(self) -> bool:
        """Return whether domestic hot water is available."""

        return (
            super().available
            and self.dhw_section.available
            and self.dhw is not None
            and self.dhw.enabled is not None
        )

    @property
    def current_operation(self) -> str | None:
        """Return the current operation mode."""

        dhw = self.dhw

        if dhw is None or dhw.enabled is None:
            return None

        return STATE_ON if dhw.enabled else STATE_OFF

    @property
    def _reported_current_temperature(self) -> float | None:
        """Return the current domestic hot water temperature."""

        dhw = self.dhw

        return dhw.current_temperature if dhw is not None else None

    @property
    def _reported_target_temperature(self) -> float | None:
        """Return the target domestic hot water temperature."""

        dhw = self.dhw

        return dhw.target_temperature if dhw is not None else None

    if hasattr(WaterHeaterEntity, "native_target_temperature"):
        native_current_temperature = _reported_current_temperature
        native_target_temperature = _reported_target_temperature
    else:
        current_temperature = _reported_current_temperature
        target_temperature = _reported_target_temperature

    @property
    def extra_state_attributes(self) -> dict:
        """Expose real DHW heating activity without changing operation modes."""
        dhw = self.dhw if self.available else None
        return {
            "heatmi_thermostat": True,
            "defrost_entity_id": self._defrost_entity_id(),
            "target_water_temperature": dhw.target_temperature if dhw is not None else None,
            "heatmi_min_temperature": dhw.min_temperature if dhw is not None else None,
            "heatmi_max_temperature": dhw.max_temperature if dhw is not None else None,
            "heating_active": dhw.heating_active if dhw is not None else None,
            "manual_temperature_available": dhw is not None and dhw.min_temperature < dhw.max_temperature,
        }

    @property
    def min_temp(self) -> float:
        """Return the minimum allowed target temperature."""

        dhw = self.dhw

        return dhw.min_temperature if dhw is not None else super().min_temp

    @property
    def max_temp(self) -> float:
        """Return the maximum allowed target temperature."""

        dhw = self.dhw

        return dhw.max_temperature if dhw is not None else super().max_temp

    @property
    def supported_features(self) -> WaterHeaterEntityFeature:
        """Return currently supported control features."""

        features = (
            WaterHeaterEntityFeature.OPERATION_MODE
            | WaterHeaterEntityFeature.ON_OFF
        )

        dhw = self.dhw

        if dhw is not None and dhw.min_temperature < dhw.max_temperature:
            features |= WaterHeaterEntityFeature.TARGET_TEMPERATURE

        return features

    def _ensure_available(self) -> None:
        """Prevent control operations when DHW is unavailable."""

        if not self.available:
            raise HomeAssistantError("Domestic hot water is unavailable.")

    async def async_set_operation_mode(self, operation_mode: str) -> None:
        """Enable or disable domestic hot water."""

        self._ensure_available()

        if operation_mode not in self.operation_list:
            raise HomeAssistantError("Unsupported domestic hot water mode.")

        try:
            await self.coordinator.client.set_dhw_enabled(operation_mode == STATE_ON)

        except Exception:
            raise HomeAssistantError("Unable to change domestic hot water mode.") from None

    async def async_turn_on(self, **kwargs) -> None:
        """Enable domestic hot water."""

        await self.async_set_operation_mode(STATE_ON)

    async def async_turn_off(self, **kwargs) -> None:
        """Disable domestic hot water."""

        await self.async_set_operation_mode(STATE_OFF)

    async def async_set_temperature(self, **kwargs) -> None:
        """Change the target domestic hot water temperature."""

        self._ensure_available()

        temperature = kwargs.get(ATTR_TEMPERATURE)
        operation_mode = kwargs.get("operation_mode")

        if operation_mode is not None and operation_mode not in self.operation_list:
            raise HomeAssistantError("Unsupported domestic hot water mode.")

        if temperature is None:

            if operation_mode is not None:
                await self.async_set_operation_mode(operation_mode)

            return

        dhw = self.dhw

        if dhw.min_temperature >= dhw.max_temperature:
            raise HomeAssistantError("Manual temperature adjustment is unavailable.")

        if isinstance(temperature, bool) or not isinstance(temperature, (int, float)):
            raise HomeAssistantError("Invalid target temperature.")

        if not dhw.min_temperature <= temperature <= dhw.max_temperature:
            raise HomeAssistantError("Target temperature is outside the allowed range.")

        if not float(temperature).is_integer():
            raise HomeAssistantError("Target temperature must be a whole number.")

        temperature = int(temperature)

        try:

            if operation_mode is None:
                await self.coordinator.client.set_dhw_temperature(temperature)

            else:
                await self.coordinator.client.set_dhw(operation_mode == STATE_ON, temperature)

        except Exception:
            raise HomeAssistantError("Unable to change domestic hot water temperature.") from None
