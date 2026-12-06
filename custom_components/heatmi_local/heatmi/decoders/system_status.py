
"""Decoder for Heatmi heat pump system status."""

import struct
from collections.abc import Iterable
from dataclasses import dataclass
from typing import ClassVar

from ..collector import HeatPumpResponseCollector


class HeatPumpSystemStatusError(ValueError):
    """Invalid or incomplete system status response."""


@dataclass(frozen=True, slots=True)
class HeatmiSystemStatusDefinition:
    """System status parameter definition."""

    index: int
    name: str
    format: int


@dataclass(frozen=True, slots=True)
class HeatPumpStatusParameter:
    """Decoded system status parameter."""

    index: int
    name: str
    format: int
    raw_value: int
    value: int | float | str
    unit: str = ""

    @property
    def format_hex(self) -> str:
        return f"{self.format:04X}"

    @property
    def raw_value_hex(self) -> str:
        return f"{self.raw_value:04X}"


@dataclass(slots=True)
class HeatmiSystemStatusDictionary:
    """Cached system status definitions and ENUM dictionary."""

    definitions: tuple[HeatmiSystemStatusDefinition, ...]
    enums: dict[int, str]

    def __post_init__(self) -> None:
        self.definitions = tuple(
            sorted(self.definitions, key=lambda item: item.index)
        )

        self.enums = dict(self.enums)

    @property
    def is_complete(self) -> bool:
        if not self.definitions:
            return False

        return all(
            definition.index == index
            for index, definition in enumerate(self.definitions, start=1)
        )

    @classmethod
    def from_parameters(
        cls,
        parameters: Iterable[HeatPumpStatusParameter],
        enums: dict[int, str],
    ) -> "HeatmiSystemStatusDictionary":

        definitions = tuple(
            HeatmiSystemStatusDefinition(
                index=parameter.index,
                name=parameter.name,
                format=parameter.format,
            )
            for parameter in parameters
        )

        return cls(
            definitions=definitions,
            enums=enums,
        )


class HeatPumpSystemStatusDecoder:
    """Decode Heatmi system status responses."""

    RESPONSE_DEFINITIONS: ClassVar[int] = 0x0B
    RESPONSE_VALUES: ClassVar[int] = 0x0C
    RESPONSE_DICTIONARY: ClassVar[int] = 0x0D

    FORMAT_TEMPERATURE: ClassVar[int] = 0x0101
    FORMAT_ENUM: ClassVar[int] = 0xFFFE

    DATA_OFFSET: ClassVar[int] = 9

    @staticmethod
    def _read_uint16(data: bytes, offset: int) -> int:
        return struct.unpack_from(">H", data, offset)[0]

    @staticmethod
    def _to_signed_int16(value: int) -> int:
        return value - 0x10000 if value >= 0x8000 else value

    @classmethod
    def _prepare_pages(
        cls,
        pages: Iterable[bytes],
        response_type: int,
    ) -> list[bytes]:
        """Filter invalid pages and sort by page index."""

        return sorted(
            (
                data
                for data in pages
                if data is not None
                and len(data) >= cls.DATA_OFFSET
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

        if length == 0 or length % 2 != 0:
            raise HeatPumpSystemStatusError(
                "Invalid UTF-16 text length."
            )

        if offset + length > len(data):
            raise HeatPumpSystemStatusError(
                "Incomplete UTF-16 text."
            )

        try:
            return data[offset:offset + length].decode("utf-16-be")

        except UnicodeDecodeError as error:
            raise HeatPumpSystemStatusError(
                "Invalid UTF-16 text."
            ) from error

    @classmethod
    def decode_dictionary(
        cls,
        pages: Iterable[bytes],
    ) -> dict[int, str]:
        """Decode system status ENUM dictionary."""

        result: dict[int, str] = {}

        for data in cls._prepare_pages(pages, cls.RESPONSE_DICTIONARY):

            offset = cls.DATA_OFFSET

            while offset + 4 <= len(data):

                item_id = cls._read_uint16(data, offset)
                length = cls._read_uint16(data, offset + 2)

                if item_id in (0, 0xFFFF) or length == 0:
                    break

                offset += 4

                name = cls._decode_text(data, offset, length)

                if item_id in result and result[item_id] != name:
                    raise HeatPumpSystemStatusError(
                        f"Conflicting system ENUM definition: 0x{item_id:04X}."
                    )

                result[item_id] = name

                offset += length

        return result

    @classmethod
    def decode_definitions(
        cls,
        pages: Iterable[bytes],
    ) -> list[HeatmiSystemStatusDefinition]:
        """Decode system status parameter definitions."""

        result: list[HeatmiSystemStatusDefinition] = []

        for data in cls._prepare_pages(pages, cls.RESPONSE_DEFINITIONS):

            offset = cls.DATA_OFFSET

            while offset + 2 <= len(data):

                parameter_format = cls._read_uint16(data, offset)

                if parameter_format in (0, 0xFFFF):
                    break

                if offset + 6 > len(data):
                    raise HeatPumpSystemStatusError(
                        "Incomplete system status definition."
                    )

                # Offset + 2 contains the initial RAW value.
                # The current value will be obtained from response 0x0C.

                name_length = cls._read_uint16(data, offset + 4)

                offset += 6

                name = cls._decode_text(data, offset, name_length)

                result.append(
                    HeatmiSystemStatusDefinition(
                        index=len(result) + 1,
                        name=name,
                        format=parameter_format,
                    )
                )

                offset += name_length

        return result

    @classmethod
    def _format_parameter(
        cls,
        definition: HeatmiSystemStatusDefinition,
        raw_value: int,
        dictionary: dict[int, str],
        strict_enums: bool = False,
    ) -> HeatPumpStatusParameter:

        unit = ""

        if definition.format == cls.FORMAT_TEMPERATURE:

            value = cls._to_signed_int16(raw_value) / 10.0
            unit = "°C"

        elif definition.format == cls.FORMAT_ENUM:

            if strict_enums and raw_value not in dictionary:
                raise HeatPumpSystemStatusError(
                    f"Missing ENUM definition 0x{raw_value:04X}."
                )

            value = dictionary.get(raw_value, f"0x{raw_value:04X}")

        else:

            value = raw_value

        return HeatPumpStatusParameter(
            index=definition.index,
            name=definition.name,
            format=definition.format,
            raw_value=raw_value,
            value=value,
            unit=unit,
        )

    @classmethod
    def decode_values(
        cls,
        pages: Iterable[bytes],
        definitions: Iterable[HeatmiSystemStatusDefinition],
        dictionary: dict[int, str],
        strict_enums: bool = False,
    ) -> list[HeatPumpStatusParameter]:
        """Decode current values using parameter definitions."""

        definitions = tuple(definitions)

        result: list[HeatPumpStatusParameter] = []

        parameter_index = 0

        for data in cls._prepare_pages(pages, cls.RESPONSE_VALUES):

            offset = cls.DATA_OFFSET

            while offset + 2 <= len(data):

                parameter_format = cls._read_uint16(data, offset)

                if parameter_format in (0, 0xFFFF):
                    break

                if offset + 4 > len(data):
                    raise HeatPumpSystemStatusError(
                        "Incomplete system status value."
                    )

                if parameter_index >= len(definitions):
                    raise HeatPumpSystemStatusError(
                        "Number of values exceeds number of definitions."
                    )

                raw_value = cls._read_uint16(data, offset + 2)

                definition = definitions[parameter_index]

                if definition.format != parameter_format:
                    raise HeatPumpSystemStatusError(
                        f"Invalid format for parameter {definition.name}: "
                        f"expected 0x{definition.format:04X}, "
                        f"received 0x{parameter_format:04X}."
                    )

                parameter = cls._format_parameter(
                    definition,
                    raw_value,
                    dictionary,
                    strict_enums,
                )

                result.append(parameter)

                parameter_index += 1
                offset += 4

        if parameter_index != len(definitions):
            raise HeatPumpSystemStatusError(
                f"Received {parameter_index} values for "
                f"{len(definitions)} definitions."
            )

        return result

    @classmethod
    def decode_system_status_enums(
        cls,
        collector: HeatPumpResponseCollector,
        transaction_id: int,
    ) -> dict[int, str]:

        if not collector.is_response_complete(
            transaction_id, cls.RESPONSE_DICTIONARY
        ):
            raise HeatPumpSystemStatusError(
                "Incomplete system status ENUM dictionary."
            )

        pages = collector.get_pages(
            transaction_id, cls.RESPONSE_DICTIONARY
        )

        return cls.decode_dictionary(page.data for page in pages)

    @classmethod
    def decode(
        cls,
        collector: HeatPumpResponseCollector,
        transaction_id: int,
    ) -> list[HeatPumpStatusParameter]:
        """Decode a complete system status transaction."""

        response_types = (
            cls.RESPONSE_DEFINITIONS,
            cls.RESPONSE_VALUES,
            cls.RESPONSE_DICTIONARY,
        )

        if not collector.are_responses_complete(
            transaction_id, response_types
        ):
            raise HeatPumpSystemStatusError(
                "Incomplete system status response."
            )

        dictionary = cls.decode_system_status_enums(
            collector, transaction_id
        )

        definition_pages = collector.get_pages(
            transaction_id, cls.RESPONSE_DEFINITIONS
        )

        value_pages = collector.get_pages(
            transaction_id, cls.RESPONSE_VALUES
        )

        definitions = cls.decode_definitions(
            page.data for page in definition_pages
        )

        if not definitions:
            raise HeatPumpSystemStatusError(
                "System status definitions are empty."
            )

        return cls.decode_values(
            (page.data for page in value_pages),
            definitions,
            dictionary,
        )

    @classmethod
    def decode_values_only(
        cls,
        collector: HeatPumpResponseCollector,
        transaction_id: int,
        dictionary: HeatmiSystemStatusDictionary,
    ) -> list[HeatPumpStatusParameter]:
        """Decode values using cached definitions."""

        if not dictionary.is_complete:
            raise HeatPumpSystemStatusError(
                "Cached system status definitions are incomplete."
            )

        if not collector.is_response_complete(
            transaction_id, cls.RESPONSE_VALUES
        ):
            raise HeatPumpSystemStatusError(
                "Incomplete system status values."
            )

        pages = collector.get_pages(
            transaction_id, cls.RESPONSE_VALUES
        )

        return cls.decode_values(
            (page.data for page in pages),
            dictionary.definitions,
            dictionary.enums,
            strict_enums=True,
        )
