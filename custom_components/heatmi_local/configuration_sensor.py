
"""Read-only sensor entities for Heatmi configuration parameters."""

from homeassistant.components.sensor import SensorEntity
from homeassistant.helpers.entity import EntityCategory

from .configuration_entity import HeatmiConfigurationEntity
from .configuration_enum import (
    get_configuration_enum_name,
    get_configuration_enum_options,
)
from .configuration_sensor_units import get_configuration_sensor_unit
from .heatmi.decoders.configuration import HeatPumpConfigurationParameter


class HeatmiConfigurationSensor(HeatmiConfigurationEntity, SensorEntity):
    """Read-only Heatmi configuration parameter."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = None

    def __init__(self, coordinator, entry, parameter: HeatPumpConfigurationParameter) -> None:

        super().__init__(coordinator, entry, parameter)

        metadata = get_configuration_sensor_unit(parameter)

        self._attr_device_class = metadata.device_class
        self._attr_native_unit_of_measurement = metadata.unit
        self._attr_suggested_display_precision = metadata.precision

        self._attr_name = self._resolve_parameter_name(parameter)

    def _resolve_parameter_name(self, parameter: HeatPumpConfigurationParameter) -> str:
        """Resolve the preferred configuration parameter name."""

        resolver = self.coordinator.state.dictionary_resolver

        if resolver is not None:

            name = resolver.get_parameter_name(parameter.id, parameter.name)

            if name and name.strip():
                return name.strip()

        if parameter.name and parameter.name.strip():
            return parameter.name.strip()

        return f"Configuration parameter {parameter.id:04X}"

    @property
    def parameter(self) -> HeatPumpConfigurationParameter | None:
        """Return the current read-only configuration parameter."""

        if self.write_supported:
            return None

        return super().parameter

    @property
    def available(self) -> bool:
        """Return whether the configuration sensor is available."""

        if not super().available:
            return False

        return self.native_value is not None

    @property
    def options(self) -> list[str] | None:
        """Return all known enumeration options."""

        parameter = self.parameter

        if parameter is None or not parameter.is_enum:
            return None

        options = get_configuration_enum_options(self.coordinator.state, parameter)

        return [option.name for option in options]

    @property
    def native_value(self) -> int | float | str | None:
        """Return the current decoded configuration value."""

        parameter = self.parameter

        if parameter is None:
            return None

        if parameter.is_enum:

            options = get_configuration_enum_options(self.coordinator.state, parameter)

            return get_configuration_enum_name(options, parameter.raw_value)

        return parameter.value

    @property
    def suggested_display_precision(self) -> int | None:
        """Return the current parameter display precision."""

        parameter = self.parameter

        if parameter is None:
            return self._attr_suggested_display_precision

        return get_configuration_sensor_unit(parameter).precision

    @property
    def extra_state_attributes(self) -> dict:
        """Return additional configuration parameter information."""

        attributes = super().extra_state_attributes

        parameter = self.parameter

        if parameter is None:
            return attributes

        attributes.update({
            "min_value": parameter.min_value,
            "max_value": parameter.max_value,
            "resolved_name": self._resolve_parameter_name(parameter),
        })

        if parameter.is_enum:

            options = get_configuration_enum_options(self.coordinator.state, parameter)

            attributes["reported_option"] = get_configuration_enum_name(options, parameter.raw_value)
            attributes["known_raw_values"] = [option.raw_value for option in options]

        return attributes
