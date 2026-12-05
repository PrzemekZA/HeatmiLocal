
"""Decoder for Heatmi heat pump configuration parameters."""

import struct
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import ClassVar

from ..collector import HeatPumpResponseCollector


class HeatPumpConfigurationError(ValueError):
    """Invalid or incomplete heat pump configuration."""


def to_signed_int16(value: int) -> int:
    """Convert an unsigned 16-bit value to a signed value."""

    return value - 0x10000 if value >= 0x8000 else value


@dataclass(frozen=True, slots=True)
class HeatPumpParameterGroup:
    """Heat pump configuration parameter group."""

    index: int
    id: int
    name: str
    flags: int = 0

    @property
    def number(self) -> int:
        return self.index + 1

    @property
    def id_hex(self) -> str:
        return f"{self.id:04X}"

    @property
    def flags_hex(self) -> str:
        return f"{self.flags:04X}"

    @property
    def is_visible(self) -> bool:
        """Return whether the configuration group is visible."""
        return not bool(self.flags & 0x1000)


@dataclass(frozen=True, slots=True)
class HeatPumpEnumItem:
    """Item in a configuration ENUM dictionary."""

    id: int
    dictionary_id: int
    index: int
    name: str

    @property
    def id_hex(self) -> str:
        return f"{self.id:04X}"

    @property
    def dictionary_id_hex(self) -> str:
        return f"{self.dictionary_id:02X}"


@dataclass(frozen=True, slots=True)
class HeatPumpConfigurationParameter:
    """Decoded configuration parameter."""

    group_index: int
    index: int
    id: int
    name: str

    format: int = 0

    raw_value: int = 0
    raw_min_value: int = 0
    raw_max_value: int = 0

    value: int | float | str | None = None
    min_value: int | float | str | None = None
    max_value: int | float | str | None = None

    unit: str = ""

    @property
    def data_type(self) -> int:
        return self.format & 0xFF

    @property
    def flags(self) -> int:
        return self.format & 0xFF00

    @property
    def number(self) -> int:
        return self.index + 1

    @property
    def group_number(self) -> int:
        return self.group_index + 1

    @property
    def id_hex(self) -> str:
        return f"{self.id:04X}"

    @property
    def format_hex(self) -> str:
        return f"{self.format:04X}"

    @property
    def flags_hex(self) -> str:
        return f"{self.flags:04X}"

    @property
    def data_type_hex(self) -> str:
        return f"{self.data_type:02X}"

    @property
    def raw_value_hex(self) -> str:
        return f"{self.raw_value:04X}"

    @property
    def raw_min_value_hex(self) -> str:
        return f"{self.raw_min_value:04X}"

    @property
    def raw_max_value_hex(self) -> str:
        return f"{self.raw_max_value:04X}"

    @property
    def is_enum(self) -> bool:
        return self.data_type >= 0x20

    @property
    def enum_dictionary_id(self) -> int:
        return self.data_type - 0x20 if self.is_enum else -1

    @property
    def signed_value(self) -> int:
        return to_signed_int16(self.raw_value)

    @property
    def signed_min_value(self) -> int:
        return to_signed_int16(self.raw_min_value)

    @property
    def signed_max_value(self) -> int:
        return to_signed_int16(self.raw_max_value)

    @property
    def precision(self) -> int:
        return 1 if self.flags & 0x0100 else 0

    @property
    def scale(self) -> int:
        return 10 if self.precision == 1 else 1

    @property
    def scaled_value(self) -> int | float:
        if self.precision == 0:
            return self.signed_value

        return self.signed_value / self.scale

    @property
    def scaled_min_value(self) -> int | float:
        if self.precision == 0:
            return self.signed_min_value

        return self.signed_min_value / self.scale

    @property
    def scaled_max_value(self) -> int | float:
        if self.precision == 0:
            return self.signed_max_value

        return self.signed_max_value / self.scale

    @property
    def is_read_only(self) -> bool:
        """Read-only flag interpretation inherited from MojaTuya."""

        return bool(self.flags & 0x0800)

    @property
    def is_visible(self) -> bool:
        """Visibility flag interpretation inherited from MojaTuya."""

        return not bool(self.flags & 0x0400)

    @property
    def has_value(self) -> bool:
        return self.value is not None

    @property
    def formatted_value(self) -> str:
        return self._format_display_value(self.value)

    @property
    def formatted_min_value(self) -> str:
        return self._format_display_value(self.min_value)

    @property
    def formatted_max_value(self) -> str:
        return self._format_display_value(self.max_value)

    def _format_display_value(
        self,
        value: int | float | str | None,
    ) -> str:

        if value is None:
            return ""

        if isinstance(value, float):
            return f"{value:.{self.precision}f}"

        return str(value)


@dataclass(slots=True)
class HeatPumpConfiguration:
    """Heat pump configuration definitions."""

    groups: list[HeatPumpParameterGroup] = field(default_factory=list)

    enum_dictionaries: dict[int, list[HeatPumpEnumItem]] = field(
        default_factory=dict
    )

    read_time: datetime = field(
        default_factory=lambda: datetime.now(timezone.utc)
    )

    @property
    def is_loaded(self) -> bool:
        return bool(self.groups) and bool(self.enum_dictionaries)

    @property
    def enum_item_count(self) -> int:
        return sum(
            len(items)
            for items in self.enum_dictionaries.values()
        )

    def get_enum_name(
        self,
        dictionary_id: int,
        index: int,
    ) -> str | None:

        items = self.enum_dictionaries.get(dictionary_id)

        if items is None:
            return None

        if not 0 <= index < len(items):
            return None

        return items[index].name

    def get_enum_items(
        self,
        dictionary_id: int,
    ) -> tuple[HeatPumpEnumItem, ...]:

        return tuple(
            self.enum_dictionaries.get(dictionary_id, ())
        )


@dataclass(slots=True)
class HeatmiConfigurationDictionary:
    """Cached configuration definitions and parameter names."""

    configuration: HeatPumpConfiguration = field(
        default_factory=HeatPumpConfiguration
    )

    parameter_groups: dict[
        int, tuple[HeatPumpConfigurationParameter, ...]
    ] = field(default_factory=dict)

    @property
    def is_complete(self) -> bool:
        """Return whether global configuration definitions exist."""

        return self.configuration.is_loaded

    def has_parameter_group(self, group_index: int) -> bool:

        return group_index in self.parameter_groups

    def store_parameter_group(
        self,
        group_index: int,
        parameters: Iterable[HeatPumpConfigurationParameter],
    ) -> None:
        """Store parameter definitions without current values."""

        definitions = sorted(
            parameters,
            key=lambda parameter: parameter.index,
        )

        if any(
            parameter.group_index != group_index
            for parameter in definitions
        ):
            raise HeatPumpConfigurationError(
                "Invalid parameter group index."
            )

        if [item.index for item in definitions] != list(
            range(len(definitions))
        ):
            raise HeatPumpConfigurationError(
                "Invalid parameter definition indexes."
            )

        ids = {item.id for item in definitions}

        if len(ids) != len(definitions):
            raise HeatPumpConfigurationError(
                "Duplicate parameter definitions."
            )

        self.parameter_groups[group_index] = tuple(
            HeatPumpConfigurationParameter(
                group_index=parameter.group_index,
                index=parameter.index,
                id=parameter.id,
                name=parameter.name,
            )
            for parameter in definitions
        )

    def create_parameter_group(
        self,
        group_index: int,
    ) -> list[HeatPumpConfigurationParameter]:

        if not self.has_parameter_group(group_index):
            raise HeatPumpConfigurationError(
                f"Missing cached parameter group: {group_index}."
            )

        return list(self.parameter_groups[group_index])

    def remove_parameter_group(
        self,
        group_index: int,
    ) -> None:

        self.parameter_groups.pop(group_index, None)

    def clear_parameter_groups(self) -> None:

        self.parameter_groups.clear()


class HeatPumpConfigurationDecoder:
    """Decode Heatmi configuration definitions and values."""

    RESPONSE_GROUP_NAMES: ClassVar[int] = 0x01
    RESPONSE_GROUP_FLAGS: ClassVar[int] = 0x02
    RESPONSE_ENUM_DICTIONARY: ClassVar[int] = 0x03
    RESPONSE_PARAMETER_NAMES: ClassVar[int] = 0x04
    RESPONSE_PARAMETER_VALUES: ClassVar[int] = 0x05

    GROUP_DATA_OFFSET: ClassVar[int] = 8
    PARAMETER_DATA_OFFSET: ClassVar[int] = 9

    VALUE_RECORD_SIZE: ClassVar[int] = 10

    TYPE_TEMPERATURE: ClassVar[int] = 0x01
    TYPE_HOURS: ClassVar[int] = 0x0D
    TYPE_MINUTES: ClassVar[int] = 0x0E
    TYPE_SIGNED_INTEGER: ClassVar[int] = 0x0F

    @staticmethod
    def _read_uint16(data: bytes, offset: int) -> int:

        return struct.unpack_from(">H", data, offset)[0]

    @staticmethod
    def _prepare_pages(
        pages: Iterable[bytes],
        response_type: int,
        minimum_length: int,
    ) -> list[bytes]:

        return sorted(
            (
                data
                for data in pages
                if data is not None
                and len(data) >= minimum_length
                and data[6] == response_type
            ),
            key=lambda data: data[5],
        )

    @staticmethod
    def _decode_text(
        data: bytes,
        offset: int,
        length: int,
    ) -> str:

        if (
            length == 0
            or length % 2 != 0
            or offset + length > len(data)
        ):
            raise HeatPumpConfigurationError(
                f"Invalid UTF-16 text length: {length}."
            )

        try:
            return data[offset:offset + length].decode("utf-16-be")

        except UnicodeDecodeError as error:
            raise HeatPumpConfigurationError(
                "Invalid UTF-16 text."
            ) from error

    @classmethod
    def _decode_named_records(
        cls,
        data: bytes,
        offset: int,
    ) -> Iterable[tuple[int, str]]:
        """Decode records containing ID, name length and name."""

        while offset + 2 <= len(data):

            item_id = cls._read_uint16(data, offset)

            if item_id in (0x0000, 0xFFFF):
                break

            if offset + 4 > len(data):
                raise HeatPumpConfigurationError(
                    f"Incomplete name record: 0x{item_id:04X}."
                )

            name_length = cls._read_uint16(data, offset + 2)

            offset += 4

            name = cls._decode_text(
                data, offset, name_length
            )

            yield item_id, name

            offset += name_length

    @classmethod
    def decode_group_names(
        cls,
        pages: Iterable[bytes],
    ) -> list[HeatPumpParameterGroup]:

        result: list[HeatPumpParameterGroup] = []
        received_ids: set[int] = set()

        for data in cls._prepare_pages(
            pages,
            cls.RESPONSE_GROUP_NAMES,
            cls.GROUP_DATA_OFFSET,
        ):

            for group_id, name in cls._decode_named_records(
                data, cls.GROUP_DATA_OFFSET
            ):

                if group_id in received_ids:
                    raise HeatPumpConfigurationError(
                        f"Duplicate group ID: 0x{group_id:04X}."
                    )

                received_ids.add(group_id)

                result.append(
                    HeatPumpParameterGroup(
                        index=len(result),
                        id=group_id,
                        name=name,
                    )
                )

        return result

    @classmethod
    def decode_group_flags(
        cls,
        pages: Iterable[bytes],
        groups: Iterable[HeatPumpParameterGroup],
    ) -> list[HeatPumpParameterGroup]:

        result = list(groups)

        groups_by_id = {
            group.id: group
            for group in result
        }

        flags_by_id: dict[int, int] = {}

        for data in cls._prepare_pages(
            pages,
            cls.RESPONSE_GROUP_FLAGS,
            cls.GROUP_DATA_OFFSET,
        ):

            offset = cls.GROUP_DATA_OFFSET

            while offset + 2 <= len(data):

                group_id = cls._read_uint16(data, offset)

                if group_id in (0x0000, 0xFFFF):
                    break

                if offset + 4 > len(data):
                    raise HeatPumpConfigurationError(
                        f"Incomplete group flags: 0x{group_id:04X}."
                    )

                flags = cls._read_uint16(data, offset + 2)

                if group_id not in groups_by_id:
                    raise HeatPumpConfigurationError(
                        f"Unknown group ID: 0x{group_id:04X}."
                    )

                if group_id in flags_by_id:
                    raise HeatPumpConfigurationError(
                        f"Duplicate group flags: 0x{group_id:04X}."
                    )

                flags_by_id[group_id] = flags

                offset += 4

        if len(flags_by_id) != len(groups_by_id):
            raise HeatPumpConfigurationError(
                "Incomplete group flags."
            )

        return [
            replace(group, flags=flags_by_id[group.id])
            for group in result
        ]

    @classmethod
    def decode_groups(
        cls,
        collector: HeatPumpResponseCollector,
        transaction_id: int,
    ) -> list[HeatPumpParameterGroup]:

        response_types = (
            cls.RESPONSE_GROUP_NAMES,
            cls.RESPONSE_GROUP_FLAGS,
        )

        if not collector.are_responses_complete(
            transaction_id, response_types
        ):
            raise HeatPumpConfigurationError(
                "Incomplete parameter group definitions."
            )

        name_pages = collector.get_pages(
            transaction_id, cls.RESPONSE_GROUP_NAMES
        )

        flag_pages = collector.get_pages(
            transaction_id, cls.RESPONSE_GROUP_FLAGS
        )

        groups = cls.decode_group_names(
            page.data for page in name_pages
        )

        if not groups:
            raise HeatPumpConfigurationError(
                "Parameter group definitions are empty."
            )

        return cls.decode_group_flags(
            (page.data for page in flag_pages),
            groups,
        )

    @classmethod
    def decode_enum_dictionary(
        cls,
        pages: Iterable[bytes],
    ) -> dict[int, list[HeatPumpEnumItem]]:

        result: dict[int, list[HeatPumpEnumItem]] = {}

        for data in cls._prepare_pages(
            pages,
            cls.RESPONSE_ENUM_DICTIONARY,
            cls.PARAMETER_DATA_OFFSET,
        ):

            offset = cls.PARAMETER_DATA_OFFSET

            while offset + 2 <= len(data):

                item_id = cls._read_uint16(data, offset)

                if item_id in (0x0000, 0xFFFF):
                    break

                if offset + 4 > len(data):
                    raise HeatPumpConfigurationError(
                        f"Incomplete ENUM record: 0x{item_id:04X}."
                    )

                name_length = data[offset + 2]
                dictionary_id = data[offset + 3]

                offset += 4

                name = cls._decode_text(
                    data, offset, name_length
                )

                items = result.setdefault(dictionary_id, [])

                items.append(
                    HeatPumpEnumItem(
                        id=item_id,
                        dictionary_id=dictionary_id,
                        index=len(items),
                        name=name,
                    )
                )

                offset += name_length

        return result

    @classmethod
    def decode(
        cls,
        collector: HeatPumpResponseCollector,
        transaction_id: int,
    ) -> HeatPumpConfiguration:

        response_types = (
            cls.RESPONSE_GROUP_NAMES,
            cls.RESPONSE_GROUP_FLAGS,
            cls.RESPONSE_ENUM_DICTIONARY,
        )

        if not collector.are_responses_complete(
            transaction_id, response_types
        ):
            raise HeatPumpConfigurationError(
                "Incomplete configuration definitions."
            )

        groups = cls.decode_groups(
            collector, transaction_id
        )

        enum_pages = collector.get_pages(
            transaction_id, cls.RESPONSE_ENUM_DICTIONARY
        )

        enum_dictionaries = cls.decode_enum_dictionary(
            page.data for page in enum_pages
        )

        if not enum_dictionaries:
            raise HeatPumpConfigurationError(
                "ENUM dictionaries are empty."
            )

        return HeatPumpConfiguration(
            groups=groups,
            enum_dictionaries=enum_dictionaries,
        )

    @classmethod
    def decode_parameter_names(
        cls,
        pages: Iterable[bytes],
        group_index: int,
    ) -> list[HeatPumpConfigurationParameter]:

        result: list[HeatPumpConfigurationParameter] = []
        received_ids: set[int] = set()

        for data in cls._prepare_pages(
            pages,
            cls.RESPONSE_PARAMETER_NAMES,
            cls.PARAMETER_DATA_OFFSET,
        ):

            if data[7] != group_index:
                raise HeatPumpConfigurationError(
                    "Invalid parameter group index."
                )

            for parameter_id, name in cls._decode_named_records(
                data, cls.PARAMETER_DATA_OFFSET
            ):

                if parameter_id in received_ids:
                    raise HeatPumpConfigurationError(
                        f"Duplicate parameter ID: 0x{parameter_id:04X}."
                    )

                received_ids.add(parameter_id)

                result.append(
                    HeatPumpConfigurationParameter(
                        group_index=group_index,
                        index=len(result),
                        id=parameter_id,
                        name=name,
                    )
                )

        return result

    @classmethod
    def decode_parameter_values(
        cls,
        pages: Iterable[bytes],
        group_index: int,
        parameters: Iterable[HeatPumpConfigurationParameter],
    ) -> list[HeatPumpConfigurationParameter]:

        definitions = list(parameters)

        parameters_by_id = {
            parameter.id: parameter
            for parameter in definitions
        }

        if len(parameters_by_id) != len(definitions):
            raise HeatPumpConfigurationError(
                "Duplicate parameter definitions."
            )

        if any(
            parameter.group_index != group_index
            for parameter in definitions
        ):
            raise HeatPumpConfigurationError(
                "Invalid parameter definition group index."
            )

        received: dict[int, HeatPumpConfigurationParameter] = {}

        for data in cls._prepare_pages(
            pages,
            cls.RESPONSE_PARAMETER_VALUES,
            cls.PARAMETER_DATA_OFFSET,
        ):

            if data[7] != group_index:
                raise HeatPumpConfigurationError(
                    "Invalid parameter group index."
                )

            offset = cls.PARAMETER_DATA_OFFSET

            while offset + 2 <= len(data):

                parameter_id = cls._read_uint16(data, offset)

                if parameter_id in (0x0000, 0xFFFF):
                    break

                if offset + cls.VALUE_RECORD_SIZE > len(data):
                    raise HeatPumpConfigurationError(
                        f"Incomplete parameter value: 0x{parameter_id:04X}."
                    )

                if parameter_id not in parameters_by_id:
                    raise HeatPumpConfigurationError(
                        f"Unknown parameter: 0x{parameter_id:04X}."
                    )

                if parameter_id in received:
                    raise HeatPumpConfigurationError(
                        f"Duplicate parameter value: 0x{parameter_id:04X}."
                    )

                (
                    _,
                    parameter_format,
                    raw_value,
                    raw_max_value,
                    raw_min_value,
                ) = struct.unpack_from(">HHHHH", data, offset)

                received[parameter_id] = replace(
                    parameters_by_id[parameter_id],
                    format=parameter_format,
                    raw_value=raw_value,
                    raw_max_value=raw_max_value,
                    raw_min_value=raw_min_value,
                    value=None,
                    min_value=None,
                    max_value=None,
                    unit="",
                )

                offset += cls.VALUE_RECORD_SIZE

        if len(received) != len(definitions):
            raise HeatPumpConfigurationError(
                f"Incomplete parameter values. "
                f"Received {len(received)} of {len(definitions)}."
            )

        return [
            received[parameter.id]
            for parameter in definitions
        ]

    @classmethod
    def decode_parameter_group(
        cls,
        collector: HeatPumpResponseCollector,
        transaction_id: int,
        group_index: int,
        configuration: HeatPumpConfiguration | None = None,
    ) -> list[HeatPumpConfigurationParameter]:

        response_types = (
            cls.RESPONSE_PARAMETER_NAMES,
            cls.RESPONSE_PARAMETER_VALUES,
        )

        if not collector.are_responses_complete(
            transaction_id, response_types
        ):
            raise HeatPumpConfigurationError(
                "Incomplete parameter group response."
            )

        name_pages = collector.get_pages(
            transaction_id, cls.RESPONSE_PARAMETER_NAMES
        )

        value_pages = collector.get_pages(
            transaction_id, cls.RESPONSE_PARAMETER_VALUES
        )

        parameters = cls.decode_parameter_names(
            (page.data for page in name_pages),
            group_index,
        )

        expected_count = name_pages[0].data[8]

        if len(parameters) != expected_count:
            raise HeatPumpConfigurationError(
                f"Invalid parameter count. Expected {expected_count}, "
                f"received {len(parameters)}."
            )

        if value_pages[0].data[8] != expected_count:
            raise HeatPumpConfigurationError(
                "Parameter name and value counts do not match."
            )

        parameters = cls.decode_parameter_values(
            (page.data for page in value_pages),
            group_index,
            parameters,
        )

        return cls.format_parameters(
            parameters, configuration
        )

    @classmethod
    def format_numeric_parameter(
        cls,
        parameter: HeatPumpConfigurationParameter,
    ) -> HeatPumpConfigurationParameter:

        unit = ""

        match parameter.data_type:

            case cls.TYPE_TEMPERATURE:

                unit = "°C"

                value = parameter.scaled_value
                min_value = parameter.scaled_min_value
                max_value = parameter.scaled_max_value

            case cls.TYPE_HOURS:

                unit = "h"

                value = parameter.raw_value
                min_value = parameter.raw_min_value
                max_value = parameter.raw_max_value

            case cls.TYPE_MINUTES:

                unit = "min"

                value = parameter.raw_value
                min_value = parameter.raw_min_value
                max_value = parameter.raw_max_value

            case cls.TYPE_SIGNED_INTEGER:

                value = parameter.signed_value
                min_value = parameter.signed_min_value
                max_value = parameter.signed_max_value

            case _:

                value = parameter.raw_value
                min_value = parameter.raw_min_value
                max_value = parameter.raw_max_value

        return replace(
            parameter,
            value=value,
            min_value=min_value,
            max_value=max_value,
            unit=unit,
        )

    @classmethod
    def format_enum_parameter(
        cls,
        parameter: HeatPumpConfigurationParameter,
        configuration: HeatPumpConfiguration,
    ) -> HeatPumpConfigurationParameter:

        dictionary_id = parameter.enum_dictionary_id

        def resolve(raw_value: int) -> str:

            name = configuration.get_enum_name(
                dictionary_id, raw_value
            )

            return name if name is not None else str(raw_value)

        return replace(
            parameter,
            value=resolve(parameter.raw_value),
            min_value=resolve(parameter.raw_min_value),
            max_value=resolve(parameter.raw_max_value),
            unit="",
        )

    @classmethod
    def format_parameter(
        cls,
        parameter: HeatPumpConfigurationParameter,
        configuration: HeatPumpConfiguration | None = None,
    ) -> HeatPumpConfigurationParameter:

        if parameter.is_enum and configuration is not None:

            return cls.format_enum_parameter(
                parameter, configuration
            )

        return cls.format_numeric_parameter(parameter)

    @classmethod
    def format_parameters(
        cls,
        parameters: Iterable[HeatPumpConfigurationParameter],
        configuration: HeatPumpConfiguration | None = None,
    ) -> list[HeatPumpConfigurationParameter]:

        return [
            cls.format_parameter(parameter, configuration)
            for parameter in parameters
        ]

    @classmethod
    def decode_parameter_group_values(
        cls,
        collector: HeatPumpResponseCollector,
        transaction_id: int,
        group_index: int,
        dictionary: HeatmiConfigurationDictionary,
    ) -> list[HeatPumpConfigurationParameter]:
        """Decode parameter values using cached names."""

        if not collector.is_response_complete(
            transaction_id, cls.RESPONSE_PARAMETER_VALUES
        ):
            raise HeatPumpConfigurationError(
                "Incomplete parameter values response."
            )

        parameters = dictionary.create_parameter_group(
            group_index
        )

        value_pages = collector.get_pages(
            transaction_id, cls.RESPONSE_PARAMETER_VALUES
        )

        expected_count = value_pages[0].data[8]

        if len(parameters) != expected_count:
            raise HeatPumpConfigurationError(
                f"Parameter count mismatch. "
                f"Dictionary: {len(parameters)}, "
                f"heat pump: {expected_count}."
            )

        parameters = cls.decode_parameter_values(
            (page.data for page in value_pages),
            group_index,
            parameters,
        )

        return cls.format_parameters(
            parameters,
            dictionary.configuration,
        )
