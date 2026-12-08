
"""Module status sensor entities for Heatmi heat pumps."""

from homeassistant.components.sensor import (
    SensorEntity,
    SensorStateClass,
)

from .entity import HeatmiDictionaryNamedEntity
from .heatmi.decoders.module_status import HeatPumpModuleStatusParameter
from .sensor_descriptions import MODULE_STATUS_DESCRIPTIONS
from .sensor_units import get_module_sensor_unit


class HeatmiModuleStatusSensor(HeatmiDictionaryNamedEntity, SensorEntity):
    """Read-only Heatmi module status parameter."""

    _attr_entity_registry_enabled_default = True

    def __init__(self, coordinator, entry, parameter: HeatPumpModuleStatusParameter):

        super().__init__(coordinator, entry, f"module_{parameter.id:04X}")

        self.parameter_id = parameter.id
        self.parameter_name = parameter.name
        self.parameter_unit_code = parameter.unit_code

        description = MODULE_STATUS_DESCRIPTIONS.get(parameter.id)

        if description is not None:

            self._attr_icon = description.icon
            self._attr_entity_category = description.entity_category

        self._refresh_dictionary_name()

        unit = get_module_sensor_unit(parameter.unit_code)

        self._attr_native_unit_of_measurement = unit.unit
        self._attr_device_class = unit.device_class
        self._attr_state_class = unit.state_class

        if description is not None:

            if description.is_measurement is False:
                self._attr_state_class = None

            elif description.is_measurement is True:
                self._attr_state_class = SensorStateClass.MEASUREMENT

        self._attr_suggested_display_precision = parameter.precision

    def _resolve_dictionary_name(self) -> str:
        resolver = self.coordinator.state.dictionary_resolver
        # The decoded parameter name also comes from the pump dictionary.
        name = resolver.get_module_status_name(self.parameter_id, self.parameter_name) if resolver else self.parameter_name
        return name if name and name.strip() else f"Module status 0x{self.parameter_id:04X}"

    @property
    def parameter(self) -> HeatPumpModuleStatusParameter | None:
        """Return the latest module status parameter."""

        parameter = self.coordinator.state.get_module_parameter(self.parameter_id)

        if parameter is None:
            return None

        if parameter.unit_code != self.parameter_unit_code:
            return None

        return parameter

    @property
    def available(self) -> bool:
        """Return whether the module status parameter is available."""

        return super().available and self.parameter is not None

    @property
    def native_value(self) -> int | float | None:
        """Return the current decoded numeric value."""

        parameter = self.parameter

        return parameter.numeric_value if parameter is not None else None

    @property
    def extra_state_attributes(self) -> dict:
        """Return protocol information for this parameter."""

        attributes = {
            "parameter_id": f"0x{self.parameter_id:04X}",
            "original_name": self.parameter_name,
            "unit_code": f"0x{self.parameter_unit_code:02X}",
        }

        parameter = self.parameter

        if parameter is not None:

            attributes.update({
                "original_name": parameter.name,
                "flags": f"0x{parameter.flags:04X}",
                "precision": parameter.precision,
                "raw_value": f"0x{parameter.raw_value:04X}",
            })

        return attributes
