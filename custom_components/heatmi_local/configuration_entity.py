
"""Base entity for Heatmi configuration parameters."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import EntityCategory

from .coordinator import HeatmiCoordinator
from .entity import HeatmiDictionaryNamedEntity
from .heatmi.decoders.configuration import (
    HeatPumpConfigurationParameter,
)
from .heatmi.parameter_write_policy import HeatmiParameterWritePolicy


class HeatmiConfigurationEntity(HeatmiDictionaryNamedEntity):
    """Common base class for Heatmi configuration entities."""

    _attr_entity_registry_enabled_default = True
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: HeatmiCoordinator,
        entry: ConfigEntry,
        parameter: HeatPumpConfigurationParameter,
    ) -> None:

        super().__init__(
            coordinator,
            entry,
            f"config_{parameter.id:04X}",
        )

        self.parameter_id = parameter.id
        self.parameter_name = parameter.name
        self.parameter_data_type = parameter.data_type

        self._refresh_dictionary_name()

    def _resolve_dictionary_name(self) -> str:
        resolver = self.coordinator.state.dictionary_resolver
        name = resolver.get_parameter_name(self.parameter_id, self.parameter_name) if resolver else self.parameter_name
        if isinstance(name, str) and name.strip():
            return name
        if self.parameter_name and self.parameter_name.strip():
            return self.parameter_name
        return f"Configuration parameter {self.parameter_id:04X}"

    @property
    def parameter(self) -> HeatPumpConfigurationParameter | None:
        """Return the currently available configuration parameter."""

        state = self.coordinator.state

        parameter = state.get_parameter_by_id(
            self.parameter_id
        )

        if parameter is None:
            return None

        if not parameter.has_value:
            return None

        if not state.is_parameter_visible(self.parameter_id):
            return None

        if parameter.data_type != self.parameter_data_type:
            return None

        return parameter

    @property
    def available(self) -> bool:
        """Return whether the configuration parameter is available."""

        return (
            super().available
            and self.parameter is not None
        )

    @property
    def write_supported(self) -> bool:
        """Return whether writing is supported by the integration."""

        return HeatmiParameterWritePolicy.is_supported(self.parameter_id)

    @property
    def writable(self) -> bool:
        """Return whether the parameter can currently be changed."""

        if not self.available:
            return False

        if not self.write_supported:
            return False

        return self.coordinator.state.is_parameter_writable(
            self.parameter_id
        )

    def ensure_writable(self) -> None:
        """Validate availability and permission before writing."""

        if not self.available:
            raise HomeAssistantError(
                "Heatmi configuration parameter is unavailable."
            )

        if not self.write_supported:
            raise HomeAssistantError(
                f"Writing parameter 0x{self.parameter_id:04X} "
                "is not supported by the integration."
            )

        if not self.writable:
            raise HomeAssistantError(
                f"Parameter 0x{self.parameter_id:04X} "
                "cannot currently be changed."
            )

    @property
    def extra_state_attributes(self) -> dict:
        """Return configuration parameter diagnostic attributes."""

        attributes = {
            "parameter_id": f"0x{self.parameter_id:04X}",
            "original_name": self.parameter_name,
            "data_type": f"0x{self.parameter_data_type:02X}",
            "write_supported": self.write_supported,
            "writable": self.writable,
        }

        parameter = self.parameter

        if parameter is None:
            return attributes

        attributes.update({
            "original_name": parameter.name,
            "group_index": parameter.group_index,
            "parameter_index": parameter.index,
            "format": f"0x{parameter.format:04X}",
            "flags": f"0x{parameter.flags:04X}",
            "raw_value": f"0x{parameter.raw_value:04X}",
            "raw_min_value": f"0x{parameter.raw_min_value:04X}",
            "raw_max_value": f"0x{parameter.raw_max_value:04X}",
            "precision": parameter.precision,
            "read_only": parameter.is_read_only,
            "visible": parameter.is_visible,
        })

        if parameter.is_enum:
            attributes["enum_dictionary_id"] = (
                parameter.enum_dictionary_id
            )

        return attributes
