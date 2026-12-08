
"""Sensor entities for Heatmi heat pumps."""

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import UnitOfTemperature
from homeassistant.core import callback
from homeassistant.helpers.entity import EntityCategory

from .configuration_enum import (
    get_configuration_enum_name,
    get_configuration_enum_options,
)
from .configuration_sensor import HeatmiConfigurationSensor
from .entity import HeatmiDictionaryNamedEntity, HeatmiEntity
from .heatmi.decoders.basic import HeatingEmitterType
from .heatmi.decoders.system_status import (
    HeatPumpStatusParameter,
    HeatPumpSystemStatusDecoder,
)
from .heatmi.parameter_write_policy import HeatmiParameterWritePolicy
from .heatmi.state import HeatmiConnectionStatus
from .module_status_sensor import HeatmiModuleStatusSensor
from .sensor_descriptions import SYSTEM_STATUS_DESCRIPTIONS


HEATING_EMITTER_OPTIONS = {
    HeatingEmitterType.RADIATOR: "radiator",
    HeatingEmitterType.CONVECTOR: "convector",
    HeatingEmitterType.FLOOR_HEATING: "floor_heating",
}


async def async_setup_entry(hass, entry, async_add_entities):
    """Set up Heatmi sensor entities."""

    coordinator = entry.runtime_data
    added_sensors: set[str] = set()
    async_add_entities([HeatmiConnectionStatusSensor(coordinator, entry)])

    @callback
    def discover_sensors():
        """Add sensors when their data becomes available."""

        entities = []

        dhw = coordinator.state.dhw

        if (
            "dhw_temperature" not in added_sensors
            and dhw.available
            and dhw.data is not None
        ):
            entities.append(HeatmiDhwTemperatureSensor(coordinator, entry))
            added_sensors.add("dhw_temperature")

        for zone_number in (1, 2):

            entity_key = f"zone{zone_number}_heating_emitter_type"

            if entity_key in added_sensors:
                continue

            section = coordinator.state.zone1 if zone_number == 1 else coordinator.state.zone2

            if not section.available or section.data is None:
                continue

            if section.data.heating_emitter_type not in HEATING_EMITTER_OPTIONS:
                continue

            entities.append(HeatmiHeatingEmitterSensor(coordinator, entry, zone_number))
            added_sensors.add(entity_key)

        system_status = coordinator.state.system_status

        if system_status.available:

            for parameter in system_status.data or ():

                entity_key = f"sys_{parameter.index:03d}"

                if entity_key in added_sensors:
                    continue

                entities.append(HeatmiSystemStatusSensor(coordinator, entry, parameter))
                added_sensors.add(entity_key)

        module_status = coordinator.state.module_status

        if module_status.available:

            for parameter in module_status.data or ():

                entity_key = f"module_{parameter.id:04X}"

                if entity_key in added_sensors:
                    continue

                entities.append(HeatmiModuleStatusSensor(coordinator, entry, parameter))
                added_sensors.add(entity_key)

        state = coordinator.state

        for group in state.get_visible_parameter_groups():

            for parameter in state.get_visible_parameters(group.index):

                entity_key = f"config_{parameter.id:04X}"

                if entity_key in added_sensors:
                    continue

                if HeatmiParameterWritePolicy.is_supported(parameter.id):
                    continue

                if not parameter.has_value:
                    continue

                if parameter.is_enum:

                    options = get_configuration_enum_options(state, parameter)

                    if get_configuration_enum_name(options, parameter.raw_value) is None:
                        continue

                entities.append(HeatmiConfigurationSensor(coordinator, entry, parameter))
                added_sensors.add(entity_key)

        if entities:
            async_add_entities(entities)

    entry.async_on_unload(coordinator.async_add_listener(discover_sensors))

    discover_sensors()


class HeatmiConnectionStatusSensor(HeatmiEntity, SensorEntity):
    """Connection lifecycle status, available even when pump data is unavailable."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [status.value for status in HeatmiConnectionStatus]
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = True
    _attr_icon = "mdi:connection"

    def __init__(self, coordinator, entry):
        super().__init__(coordinator, entry, "connection_status")

    @property
    def available(self) -> bool:
        return True

    @property
    def native_value(self) -> str:
        return self.coordinator.state.connection_status.value

    @property
    def extra_state_attributes(self):
        state = self.coordinator.state
        stale = [section for section in ("zone1", "zone2", "dhw") if state.is_ready and getattr(state, section).is_stale]
        return {"heatmi_connection_status": True, "stale_sections": stale}


class HeatmiDhwTemperatureSensor(HeatmiEntity, SensorEntity):
    """Current domestic hot water temperature."""

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_suggested_display_precision = 1
    _attr_entity_registry_enabled_default = True

    def __init__(self, coordinator, entry):

        super().__init__(coordinator, entry, "dhw_temperature")

    @property
    def available(self) -> bool:
        """Return whether the DHW temperature is available."""

        section = self.coordinator.state.dhw

        return (
            super().available
            and section.available
            and section.data is not None
        )

    @property
    def native_value(self) -> float | None:
        """Return the current DHW temperature."""

        data = self.coordinator.state.dhw.data

        return data.current_temperature if data is not None else None


class HeatmiHeatingEmitterSensor(HeatmiEntity, SensorEntity):
    """Heating emitter type for a Heatmi heating zone."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = list(HEATING_EMITTER_OPTIONS.values())
    _attr_entity_registry_enabled_default = True

    def __init__(self, coordinator, entry, zone_number: int):

        super().__init__(coordinator, entry, f"zone{zone_number}_heating_emitter_type")

        self.zone_number = zone_number

    @property
    def zone_section(self):
        """Return the state section for this heating zone."""

        if self.zone_number == 1:
            return self.coordinator.state.zone1

        return self.coordinator.state.zone2

    @property
    def available(self) -> bool:
        """Return whether the heating emitter type is available."""

        section = self.zone_section

        return (
            super().available
            and section.available
            and section.data is not None
            and section.data.heating_emitter_type in HEATING_EMITTER_OPTIONS
        )

    @property
    def native_value(self) -> str | None:
        """Return the heating emitter type."""

        data = self.zone_section.data

        if data is None:
            return None

        return HEATING_EMITTER_OPTIONS.get(data.heating_emitter_type)


class HeatmiSystemStatusSensor(HeatmiDictionaryNamedEntity, SensorEntity):
    """Read-only Heatmi system status parameter."""

    _attr_entity_registry_enabled_default = True

    def __init__(self, coordinator, entry, parameter: HeatPumpStatusParameter):

        super().__init__(coordinator, entry, f"sys_{parameter.index:03d}")

        self.parameter_index = parameter.index
        self.parameter_name = parameter.name
        self.parameter_format = parameter.format

        description = SYSTEM_STATUS_DESCRIPTIONS.get(parameter.index)

        if (
            description is not None
            and description.original_name == parameter.name
            and description.parameter_format == parameter.format
        ):
            self._attr_icon = description.icon
            self._attr_entity_category = description.entity_category

            if description.enum_options:
                self._attr_device_class = SensorDeviceClass.ENUM

        self._refresh_dictionary_name()

        if parameter.format == HeatPumpSystemStatusDecoder.FORMAT_TEMPERATURE:
            self._attr_device_class = SensorDeviceClass.TEMPERATURE
            self._attr_state_class = SensorStateClass.MEASUREMENT
            self._attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
            self._attr_suggested_display_precision = 1

    def _resolve_dictionary_name(self) -> str:
        resolver = self.coordinator.state.dictionary_resolver
        name = (resolver.get_system_status_name(self.parameter_index, self.parameter_format, self.parameter_name)
                if resolver else self.parameter_name)
        return name if name and name.strip() else f"System status {self.parameter_index}"

    def _resolve_enum_value(self, parameter: HeatPumpStatusParameter) -> str:
        resolver = self.coordinator.state.dictionary_resolver
        name = (resolver.get_system_enum_name(parameter.raw_value, parameter.value)
                if resolver else parameter.value)
        return name if isinstance(name, str) and name.strip() else f"0x{parameter.raw_value:04X}"

    @property
    def options(self) -> list[str] | None:
        """Use the dictionary for ENUM capabilities, including live overrides."""
        if self.device_class != SensorDeviceClass.ENUM:
            return None
        resolver = self.coordinator.state.dictionary_resolver
        names = []
        if resolver is not None:
            for raw in sorted(resolver.dictionary.system_status.enums):
                name = resolver.get_system_enum_name(raw)
                names.append(name if name and name.strip() else f"0x{raw:04X}")
        # Before the resolver is installed, decoded values still originate from
        # the device dictionary. Do not substitute integration-defined labels.
        for parameter in self.coordinator.state.system_status.data or ():
            if parameter.format == HeatPumpSystemStatusDecoder.FORMAT_ENUM:
                names.append(self._resolve_enum_value(parameter))
        return list(dict.fromkeys(names))

    @property
    def parameter(self) -> HeatPumpStatusParameter | None:
        """Return the latest matching system status parameter."""

        parameter = self.coordinator.state.get_system_parameter(self.parameter_index)

        if parameter is None:
            return None

        if (
            parameter.name != self.parameter_name
            or parameter.format != self.parameter_format
        ):
            return None

        return parameter

    @property
    def available(self) -> bool:
        """Return whether the system status parameter is available."""

        return super().available and self.parameter is not None

    @property
    def native_value(self) -> int | float | str | None:
        """Return the current system status value."""

        parameter = self.parameter

        if parameter is None:
            return None

        if parameter.format == HeatPumpSystemStatusDecoder.FORMAT_ENUM:
            return self._resolve_enum_value(parameter)

        return parameter.value

    @property
    def extra_state_attributes(self) -> dict:
        """Return protocol information for this parameter."""

        attributes = {
            "parameter_index": self.parameter_index,
            "original_name": self.parameter_name,
            "format": f"0x{self.parameter_format:04X}",
        }

        parameter = self.parameter

        if parameter is not None:
            attributes["raw_value"] = f"0x{parameter.raw_value:04X}"
            if parameter.format == HeatPumpSystemStatusDecoder.FORMAT_ENUM:
                attributes["resolved_value"] = self._resolve_enum_value(parameter)

        return attributes
