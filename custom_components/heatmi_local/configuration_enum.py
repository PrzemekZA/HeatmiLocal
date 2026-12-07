"""Map Heatmi configuration ENUM values to Home Assistant options."""

from collections import Counter
from dataclasses import dataclass

from .heatmi.decoders.configuration import HeatPumpConfigurationParameter
from .heatmi.exceptions import (
    HeatmiControlValidationError,
    HeatmiNotReadyError,
)
from .heatmi.parameter_write_policy import HeatmiParameterWritePolicy
from .heatmi.state import HeatmiState


@dataclass(frozen=True, slots=True)
class HeatmiEnumOption:
    """A configuration enumeration option."""

    raw_value: int
    name: str


def get_configuration_enum_options(
    state: HeatmiState,
    parameter: HeatPumpConfigurationParameter,
    *,
    writable_only: bool = False,
) -> tuple[HeatmiEnumOption, ...]:
    """Return uniquely named configuration enumeration options."""

    if not parameter.is_enum or not parameter.has_value:
        return ()

    resolver = state.dictionary_resolver

    if resolver is None:
        return ()

    configuration = resolver.dictionary.configuration.configuration
    dictionary_id = parameter.enum_dictionary_id

    items = configuration.get_enum_items(dictionary_id)

    if not items:
        return ()

    options = []
    used_indexes = set()

    for item in sorted(items, key=lambda item: item.index):
        raw_value = item.index

        if raw_value in used_indexes:
            return ()

        used_indexes.add(raw_value)

        name = resolver.get_configuration_enum_name(dictionary_id, raw_value, item.name)

        if not name or not name.strip():
            name = f"0x{raw_value:04X}"

        options.append(
            HeatmiEnumOption(
                raw_value=raw_value,
                name=name.strip(),
            )
        )

    name_counts = Counter(option.name for option in options)

    # Keep option names stable even when the allowed values change.
    reserved_names = {option.name for option in options}
    used_names = set()
    unique_options = []

    for option in options:
        name = option.name

        if name_counts[name] > 1:
            name = f"{name} [0x{option.raw_value:04X}]"

            while name in reserved_names or name in used_names:
                name += f" [0x{option.raw_value:04X}]"

        used_names.add(name)

        unique_options.append(
            HeatmiEnumOption(
                raw_value=option.raw_value,
                name=name,
            )
        )

    if not writable_only:
        return tuple(unique_options)

    allowed_options = []

    for option in unique_options:
        try:
            HeatmiParameterWritePolicy.validate(state, parameter.id, option.raw_value)

        except (HeatmiControlValidationError, HeatmiNotReadyError):
            continue

        allowed_options.append(option)

    return tuple(allowed_options)


def get_configuration_enum_name(
    options: tuple[HeatmiEnumOption, ...],
    raw_value: int,
) -> str | None:
    """Resolve a raw value to its option name."""

    for option in options:
        if option.raw_value == raw_value:
            return option.name

    return None


def get_configuration_enum_raw_value(
    options: tuple[HeatmiEnumOption, ...],
    name: str,
) -> int | None:
    """Resolve an option name to its raw value."""

    for option in options:
        if option.name == name:
            return option.raw_value

    return None