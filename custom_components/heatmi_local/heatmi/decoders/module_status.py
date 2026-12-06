
"""Decoder for Heatmi heat pump module status."""

import struct
from collections.abc import Iterable
from dataclasses import dataclass
from typing import ClassVar

from ..collector import HeatPumpResponseCollector


class HeatPumpModuleStatusError(ValueError):
    """Invalid or incomplete module status response."""


@dataclass(frozen=True, slots=True)
class HeatPumpModuleStatusParameter:
    """Decoded module status parameter."""

    id: int
    name: str
    flags: int
    precision: int
    unit_code: int
    raw_value: int
    numeric_value: int | float
    unit: str

    @property
    def value(self) -> int | float:
        return self.numeric_value

    @property
    def formatted_value(self) -> str:
        return f"{self.numeric_value:.{self.precision}f}"

    @property
    def id_hex(self) -> str:
        return f"{self.id:04X}"

    @property
    def flags_hex(self) -> str:
        return f"{self.flags:04X}"

    @property
    def unit_code_hex(self) -> str:
        return f"{self.unit_code:02X}"

    @property
    def raw_value_hex(self) -> str:
        return f"{self.raw_value:04X}"


@dataclass(slots=True)
class HeatmiModuleStatusDictionary:
    """Cached module status definitions."""

    definitions: dict[int, str]

    def __post_init__(self) -> None:
        self.definitions = dict(self.definitions)

    @property
    def is_complete(self) -> bool:
        return bool(self.definitions)


class HeatPumpModuleStatusDecoder:
    """Decode Heatmi module status responses."""

    RESPONSE_DEFINITIONS: ClassVar[int] = 0x06
    RESPONSE_VALUES: ClassVar[int] = 0x07

    DATA_OFFSET: ClassVar[int] = 9
    VALUE_RECORD_SIZE: ClassVar[int] = 8
    MAX_PRECISION: ClassVar[int] = 6

    UNIT_TEMPERATURE: ClassVar[int] = 0x01

    UNITS: ClassVar[dict[int, str]] = {
        0x00: "",
        0x01: "°C",
        0x03: "A",
        0x05: "bar",
        0x06: "%",
        0x08: "rps",
        0x09: "rpm",
        0x10: "step",
        0x11: "V",
        0x16: "l/h",
    }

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

    @classmethod
    def get_unit(cls, unit_code: int) -> str:
        """Return the unit associated with a protocol unit code."""

        return cls.UNITS.get(unit_code, f"0x{unit_code:02X}")

    @classmethod
    def decode_numeric_value(
        cls,
        raw_value: int,
        precision: int,
        unit_code: int,
    ) -> int | float:
        """Decode a numeric module status value."""

        if not 0 <= precision <= cls.MAX_PRECISION:
            raise HeatPumpModuleStatusError(
                f"Invalid precision: {precision}."
            )

        if not 0 <= raw_value <= 0xFFFF:
            raise HeatPumpModuleStatusError(
                f"Invalid RAW value: {raw_value}."
            )

        if unit_code == cls.UNIT_TEMPERATURE:
            value = cls._to_signed_int16(raw_value)
        else:
            value = raw_value

        if precision == 0:
            return value

        return value / (10 ** precision)

    @classmethod
    def decode_definitions(
        cls,
        pages: Iterable[bytes],
    ) -> dict[int, str]:
        """Decode module status parameter definitions."""

        result: dict[int, str] = {}

        for data in cls._prepare_pages(pages, cls.RESPONSE_DEFINITIONS):

            offset = cls.DATA_OFFSET

            while offset + 2 <= len(data):

                parameter_id = cls._read_uint16(data, offset)

                if parameter_id in (0x0000, 0xFFFF):
                    break

                if offset + 4 > len(data):
                    raise HeatPumpModuleStatusError(
                        f"Incomplete module parameter definition: "
                        f"0x{parameter_id:04X}."
                    )

                name_length = cls._read_uint16(data, offset + 2)

                offset += 4

                if (
                    name_length == 0
                    or name_length % 2 != 0
                    or offset + name_length > len(data)
                ):
                    raise HeatPumpModuleStatusError(
                        f"Invalid module parameter definition: "
                        f"0x{parameter_id:04X}."
                    )

                try:
                    name = data[offset:offset + name_length].decode(
                        "utf-16-be"
                    )

                except UnicodeDecodeError as error:
                    raise HeatPumpModuleStatusError(
                        f"Invalid UTF-16 name for parameter "
                        f"0x{parameter_id:04X}."
                    ) from error

                if parameter_id in result and result[parameter_id] != name:
                    raise HeatPumpModuleStatusError(
                        f"Conflicting module definition: 0x{parameter_id:04X}."
                    )

                result[parameter_id] = name

                offset += name_length

        return result

    @classmethod
    def decode_values(
        cls,
        pages: Iterable[bytes],
        definitions: dict[int, str],
        strict_definitions: bool = False,
    ) -> list[HeatPumpModuleStatusParameter]:
        """Decode current module status values."""

        result: dict[int, HeatPumpModuleStatusParameter] = {}

        for data in cls._prepare_pages(pages, cls.RESPONSE_VALUES):

            offset = cls.DATA_OFFSET

            while offset + 2 <= len(data):

                parameter_id = cls._read_uint16(data, offset)

                if parameter_id in (0x0000, 0xFFFF):
                    break

                if offset + cls.VALUE_RECORD_SIZE > len(data):
                    raise HeatPumpModuleStatusError(
                        f"Incomplete module parameter value: "
                        f"0x{parameter_id:04X}."
                    )

                flags = cls._read_uint16(data, offset + 2)
                precision = data[offset + 4]
                unit_code = data[offset + 5]
                raw_value = cls._read_uint16(data, offset + 6)

                if precision > cls.MAX_PRECISION:
                    raise HeatPumpModuleStatusError(
                        f"Invalid precision for module parameter "
                        f"0x{parameter_id:04X}: {precision}."
                    )

                if strict_definitions and parameter_id not in definitions:
                    raise HeatPumpModuleStatusError(
                        f"Missing definition for module parameter "
                        f"0x{parameter_id:04X}."
                    )

                name = definitions.get(
                    parameter_id,
                    f"Unknown parameter 0x{parameter_id:04X}",
                )

                numeric_value = cls.decode_numeric_value(
                    raw_value,
                    precision,
                    unit_code,
                )

                parameter = HeatPumpModuleStatusParameter(
                    id=parameter_id,
                    name=name,
                    flags=flags,
                    precision=precision,
                    unit_code=unit_code,
                    raw_value=raw_value,
                    numeric_value=numeric_value,
                    unit=cls.get_unit(unit_code),
                )

                if parameter_id in result and result[parameter_id] != parameter:
                    raise HeatPumpModuleStatusError(
                        f"Conflicting module value: 0x{parameter_id:04X}."
                    )

                result[parameter_id] = parameter
                offset += cls.VALUE_RECORD_SIZE

        return list(result.values())

    @classmethod
    def decode_module_status_definitions(
        cls,
        collector: HeatPumpResponseCollector,
        transaction_id: int,
    ) -> dict[int, str]:
        """Decode module definitions from a collected transaction."""

        if not collector.is_response_complete(
            transaction_id, cls.RESPONSE_DEFINITIONS
        ):
            raise HeatPumpModuleStatusError(
                "Incomplete module status definitions."
            )

        pages = collector.get_pages(
            transaction_id, cls.RESPONSE_DEFINITIONS
        )

        return cls.decode_definitions(
            page.data for page in pages
        )

    @classmethod
    def decode(
        cls,
        collector: HeatPumpResponseCollector,
        transaction_id: int,
    ) -> list[HeatPumpModuleStatusParameter]:
        """Decode a complete module status transaction."""

        response_types = (
            cls.RESPONSE_DEFINITIONS,
            cls.RESPONSE_VALUES,
        )

        if not collector.are_responses_complete(
            transaction_id, response_types
        ):
            raise HeatPumpModuleStatusError(
                f"Incomplete module status response: "
                f"0x{transaction_id:08X}."
            )

        definitions = cls.decode_module_status_definitions(
            collector, transaction_id
        )

        if not definitions:
            raise HeatPumpModuleStatusError(
                "Module status definitions are empty."
            )

        pages = collector.get_pages(
            transaction_id, cls.RESPONSE_VALUES
        )

        return cls.decode_values(
            (page.data for page in pages),
            definitions,
        )

    @classmethod
    def decode_values_only(
        cls,
        collector: HeatPumpResponseCollector,
        transaction_id: int,
        dictionary: HeatmiModuleStatusDictionary,
    ) -> list[HeatPumpModuleStatusParameter]:
        """Decode module values using cached definitions."""

        if not dictionary.is_complete:
            raise HeatPumpModuleStatusError(
                "Cached module status definitions are incomplete."
            )

        if not collector.is_response_complete(
            transaction_id, cls.RESPONSE_VALUES
        ):
            raise HeatPumpModuleStatusError(
                "Incomplete module status values."
            )

        pages = collector.get_pages(
            transaction_id, cls.RESPONSE_VALUES
        )

        return cls.decode_values(
            (page.data for page in pages),
            dictionary.definitions,
            strict_definitions=True,
        )
