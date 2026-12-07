
"""Safety policy for Heatmi configuration parameter writes."""

from dataclasses import dataclass
from types import MappingProxyType

from .exceptions import (
    HeatmiNotReadyError,
    HeatmiControlValidationError,
)
from .state import HeatmiState


@dataclass(frozen=True, slots=True)
class HeatmiParameterWriteRule:
    """Definition of an explicitly supported writable parameter."""

    parameter_id: int
    group_index: int
    parameter_index: int
    enum_dictionary_id: int
    name: str


class HeatmiParameterWritePolicy:
    """Restrict configuration writes to explicitly supported parameters."""

    ALLOWED_PARAMETERS = MappingProxyType({
        0x01B5: HeatmiParameterWriteRule(
            parameter_id=0x01B5,
            group_index=0,
            parameter_index=26,
            enum_dictionary_id=0x23,
            name="Zone 1 heating curve",
        ),
        0x01B7: HeatmiParameterWriteRule(
            parameter_id=0x01B7,
            group_index=0,
            parameter_index=28,
            enum_dictionary_id=0x23,
            name="Zone 2 heating curve",
        ),
    })

    HEATING_CURVE_ZONES = MappingProxyType({
        0x01B5: 1,
        0x01B7: 2,
    })

    @classmethod
    def is_supported(cls, parameter_id: int) -> bool:
        """Check whether the parameter is explicitly supported."""

        if not isinstance(parameter_id, int) or isinstance(parameter_id, bool):
            return False

        return parameter_id in cls.ALLOWED_PARAMETERS

    @classmethod
    def get_rule(cls, parameter_id: int) -> HeatmiParameterWriteRule:
        """Return the write rule or reject an unsupported parameter."""

        if not cls.is_supported(parameter_id):

            raise HeatmiControlValidationError(
                f"Parameter {parameter_id!r} is not supported for writing."
            )

        return cls.ALLOWED_PARAMETERS[parameter_id]

    @classmethod
    def validate(
        cls,
        state: HeatmiState,
        parameter_id: int,
        raw_value: int,
    ) -> HeatmiParameterWriteRule:
        """Validate a requested configuration parameter write."""

        rule = cls.get_rule(parameter_id)

        if not isinstance(raw_value, int) or isinstance(raw_value, bool):

            raise HeatmiControlValidationError(
                "Parameter raw value must be an integer."
            )

        if not 0 <= raw_value <= 0xFFFF:

            raise HeatmiControlValidationError(
                "Parameter raw value must be between 0 and 65535."
            )

        if not state.is_ready:

            raise HeatmiNotReadyError(
                "Heatmi client is not ready for parameter writes."
            )

        section = state.get_parameter_group(rule.group_index)

        if not section.available or section.session_id != state.session_id:

            raise HeatmiNotReadyError(
                "Parameter group is not available in the current session."
            )

        parameter = state.get_parameter(rule.group_index, rule.parameter_index)

        if parameter is None:

            raise HeatmiControlValidationError(
                "Requested parameter is not available."
            )

        # Verify the parameter identity before writing to its index.

        if (
            parameter.id != rule.parameter_id
            or parameter.group_index != rule.group_index
            or parameter.index != rule.parameter_index
        ):

            raise HeatmiControlValidationError(
                "Parameter identity does not match the write rule."
            )

        if not state.is_parameter_group_visible(rule.group_index):

            raise HeatmiControlValidationError(
                "Writing parameters in hidden groups is not allowed."
            )

        if not parameter.is_visible:

            raise HeatmiControlValidationError(
                "Writing hidden parameters is not allowed."
            )

        if parameter.is_read_only:

            raise HeatmiControlValidationError(
                "Parameter is read-only."
            )

        if not parameter.has_value:

            raise HeatmiControlValidationError(
                "Parameter does not contain a valid value."
            )

        # The currently supported parameters are enumeration values.

        if not parameter.is_enum:

            raise HeatmiControlValidationError(
                "Unexpected parameter data type."
            )

        if parameter.enum_dictionary_id != rule.enum_dictionary_id:

            raise HeatmiControlValidationError(
                "Unexpected parameter enumeration dictionary."
            )

        if not 0 <= parameter.raw_min_value <= parameter.raw_max_value <= 0xFFFF:

            raise HeatmiControlValidationError(
                "Invalid parameter limits reported by the heat pump."
            )

        if not parameter.raw_min_value <= raw_value <= parameter.raw_max_value:

            raise HeatmiControlValidationError(
                f"Parameter value {raw_value} is outside the allowed range."
            )

        # Verify that the requested enumeration value exists.

        resolver = state.dictionary_resolver

        if resolver is None:

            raise HeatmiNotReadyError(
                "Configuration dictionary is not available."
            )

        configuration = resolver.dictionary.configuration.configuration

        items = configuration.enum_dictionaries.get(rule.enum_dictionary_id, ())

        if not any(item.index == raw_value for item in items):

            raise HeatmiControlValidationError(
                f"Unknown enumeration value: {raw_value}."
            )

        # Additional parameter-specific safety rules.

        zone_number = cls.HEATING_CURVE_ZONES.get(parameter_id)

        if zone_number is not None:

            cls._validate_heating_curve(state, zone_number, raw_value)

        else:

            raise HeatmiControlValidationError(
                "No parameter-specific safety validation is implemented."
            )

        return rule

    @staticmethod
    def _validate_heating_curve(
        state: HeatmiState,
        zone_number: int,
        raw_value: int,
    ) -> None:
        """Validate the heating curve against the current emitter type."""

        section = state.get_zone(zone_number)

        if (
            not section.available
            or section.data is None
            or section.session_id != state.session_id
        ):

            raise HeatmiNotReadyError(
                f"Heating zone {zone_number} state is not available."
            )

        allowed_values = state.get_allowed_heating_curves(zone_number)

        if not allowed_values:

            raise HeatmiControlValidationError(
                "Heating curve changes are not allowed for the current emitter."
            )

        if raw_value not in allowed_values:

            raise HeatmiControlValidationError(
                f"Heating curve {raw_value} is not allowed "
                f"for the current emitter. "
                f"Allowed values: {allowed_values}."
            )
