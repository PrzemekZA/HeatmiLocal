"""Select entities for Heatmi configuration parameters."""

from homeassistant.components.select import SelectEntity
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError

from .configuration_entity import HeatmiConfigurationEntity
from .heatmi.error_messages import safe_error_message
from .configuration_enum import (
    HeatmiEnumOption,
    get_configuration_enum_name,
    get_configuration_enum_options,
    get_configuration_enum_raw_value,
)
from .heatmi.decoders.configuration import HeatPumpConfigurationParameter
from .heatmi.parameter_write_policy import HeatmiParameterWritePolicy


def matches_write_rule(parameter: HeatPumpConfigurationParameter) -> bool:
    """Check whether a parameter matches its supported write rule."""

    if not HeatmiParameterWritePolicy.is_supported(parameter.id):
        return False

    rule = HeatmiParameterWritePolicy.get_rule(parameter.id)

    return (
        parameter.group_index == rule.group_index
        and parameter.index == rule.parameter_index
        and parameter.is_enum
        and parameter.enum_dictionary_id == rule.enum_dictionary_id
    )


async def async_setup_entry(hass, entry, async_add_entities):
    """Set up Heatmi configuration select entities."""

    coordinator = entry.runtime_data
    added_parameters: set[int] = set()

    @callback
    def discover_selects():
        """Add supported selects when their data becomes available."""

        entities = []
        state = coordinator.state

        for parameter_id in HeatmiParameterWritePolicy.ALLOWED_PARAMETERS:

            if parameter_id in added_parameters:
                continue

            parameter = state.get_parameter_by_id(parameter_id)

            if parameter is None or not parameter.has_value:
                continue

            if not state.is_parameter_visible(parameter_id):
                continue

            if not matches_write_rule(parameter):
                continue

            options = get_configuration_enum_options(state, parameter)

            if not options:
                continue

            if get_configuration_enum_name(options, parameter.raw_value) is None:
                continue

            entities.append(HeatmiConfigurationSelect(coordinator, entry, parameter))
            added_parameters.add(parameter_id)

        if entities:
            async_add_entities(entities)

    entry.async_on_unload(coordinator.async_add_listener(discover_selects))

    discover_selects()


class HeatmiConfigurationSelect(HeatmiConfigurationEntity, SelectEntity):
    """Select entity for a supported Heatmi configuration parameter."""

    _attr_icon = "mdi:tune-variant"

    def __init__(self, coordinator, entry, parameter: HeatPumpConfigurationParameter) -> None:
        """Initialize a translated configuration select."""
        super().__init__(coordinator, entry, parameter)
        self._attr_translation_key = f"config_{parameter.id:04x}"
        del self._attr_name

    @property
    def parameter(self) -> HeatPumpConfigurationParameter | None:
        """Return the current parameter matching the write rule."""

        parameter = super().parameter

        if parameter is None:
            return None

        if not matches_write_rule(parameter):
            return None

        return parameter

    def _get_enum_options(
        self,
        *,
        writable_only: bool = False,
    ) -> tuple[HeatmiEnumOption, ...]:
        """Return current enumeration options."""

        parameter = self.parameter

        if parameter is None:
            return ()

        return get_configuration_enum_options(
            self.coordinator.state,
            parameter,
            writable_only=writable_only,
        )

    @property
    def available(self) -> bool:
        """Return whether the select can currently be used."""

        return (
            super().available
            and bool(self._get_enum_options(writable_only=True))
        )

    @property
    def options(self) -> list[str]:
        """Return currently permitted configuration options."""

        return [
            option.name
            for option in self._get_enum_options(writable_only=True)
        ]

    @property
    def current_option(self) -> str | None:
        """Return the confirmed current configuration option."""

        parameter = self.parameter

        if parameter is None:
            return None

        options = self._get_enum_options(writable_only=True)

        return get_configuration_enum_name(options, parameter.raw_value)

    async def async_select_option(self, option: str) -> None:
        """Request a configuration parameter change."""

        self.ensure_writable()

        options = self._get_enum_options(writable_only=True)

        raw_value = get_configuration_enum_raw_value(options, option)

        if raw_value is None:
            raise HomeAssistantError(
                "Requested option is not currently allowed for "
                f"parameter 0x{self.parameter_id:04X}."
            )

        try:
            await self.coordinator.client.set_parameter(self.parameter_id, raw_value)

        except Exception as error:
            raise HomeAssistantError(safe_error_message(error)) from None

    @property
    def extra_state_attributes(self) -> dict:
        """Return additional enumeration diagnostic information."""

        attributes = super().extra_state_attributes

        parameter = self.parameter

        if parameter is None:
            return attributes

        all_options = self._get_enum_options()
        allowed_options = self._get_enum_options(writable_only=True)

        attributes["reported_option"] = get_configuration_enum_name(
            all_options,
            parameter.raw_value,
        )

        attributes["allowed_raw_values"] = [
            option.raw_value
            for option in allowed_options
        ]

        attributes["current_value_allowed"] = any(
            option.raw_value == parameter.raw_value
            for option in allowed_options
        )

        return attributes