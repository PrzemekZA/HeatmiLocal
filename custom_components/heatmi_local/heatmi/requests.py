"""Heatmi heat pump protocol request builder."""

import base64

from dataclasses import dataclass

from .crypto import TuyaCrypto


@dataclass(frozen=True, slots=True)
class HeatmiRequest:
    """Single Heatmi protocol request."""

    dps_id: int
    data: bytes
    transaction_id: int | None = None
    response_types: tuple[int, ...] = ()

    def __post_init__(self) -> None:

        if not isinstance(self.data, bytes):
            raise TypeError("Request data must be bytes.")

        if len(self.data) != 244:
            raise ValueError("Request data must contain exactly 244 bytes.")

        if self.transaction_id is not None:

            if self.transaction_id != int.from_bytes(self.data[:4], "big"):
                raise ValueError("Transaction ID does not match request data.")

    @property
    def payload(self) -> str:
        """Return Base64 encoded request data."""

        return base64.b64encode(self.data).decode("ascii")

    @property
    def transaction_id_hex(self) -> str | None:

        if self.transaction_id is None:
            return None

        return f"0x{self.transaction_id:08X}"


class HeatmiRequestBuilder:
    """Build Heatmi protocol requests without network communication."""

    PAYLOAD_SIZE = 244

    DPS_ZONE1_COMMAND = 107
    DPS_ZONE2_COMMAND = 109
    DPS_DHW_COMMAND = 111
    DPS_MODULE_STATUS = 117
    DPS_SYSTEM_STATUS = 137
    DPS_PARAMETER_COMMAND = 140

    TRANSACTION_CONFIGURATION = 0x01
    TRANSACTION_STATUS = 0x02

    COMMAND_CONFIGURATION_GROUPS = 0x01
    COMMAND_CONFIGURATION_ENUMS = 0x02
    COMMAND_READ_PARAMETER_GROUP = 0x03
    COMMAND_WRITE_PARAMETER = 0x04
    COMMAND_MODULE_STATUS = 0x05
    COMMAND_SYSTEM_STATUS = 0x08

    RESPONSE_GROUP_NAMES = 0x01
    RESPONSE_GROUP_FLAGS = 0x02
    RESPONSE_CONFIGURATION_ENUMS = 0x03
    RESPONSE_PARAMETER_NAMES = 0x04
    RESPONSE_PARAMETER_VALUES = 0x05

    RESPONSE_MODULE_DEFINITIONS = 0x06
    RESPONSE_MODULE_VALUES = 0x07
    RESPONSE_MODULE_ADDITIONAL = 0x0E  # Optional response, meaning not established.

    RESPONSE_SYSTEM_DEFINITIONS = 0x0B
    RESPONSE_SYSTEM_VALUES = 0x0C
    RESPONSE_SYSTEM_ENUMS = 0x0D

    @staticmethod
    def _validate_integer(
        name: str,
        value: int,
        minimum: int,
        maximum: int,
    ) -> None:

        if not isinstance(value, int) or isinstance(value, bool):
            raise TypeError(f"{name} must be an integer.")

        if not minimum <= value <= maximum:
            raise ValueError(
                f"{name} must be between {minimum} and {maximum}."
            )

    @staticmethod
    def _validate_boolean(name: str, value: bool) -> None:

        if not isinstance(value, bool):
            raise TypeError(f"{name} must be a boolean.")

    @classmethod
    def create_transaction_id(cls, transaction_type: int) -> int:
        """Generate a transaction ID with a protocol-specific prefix."""

        if transaction_type not in (
            cls.TRANSACTION_CONFIGURATION,
            cls.TRANSACTION_STATUS,
        ):
            raise ValueError("Unsupported transaction type.")

        data = bytes([transaction_type]) + TuyaCrypto.random_bytes(3)

        return int.from_bytes(data, "big")

    @classmethod
    def _resolve_transaction_id(
        cls,
        transaction_type: int,
        transaction_id: int | None,
    ) -> int:

        if transaction_id is None:
            return cls.create_transaction_id(transaction_type)

        cls._validate_integer(
            "Transaction ID", transaction_id, 0, 0xFFFFFFFF
        )

        if transaction_id >> 24 != transaction_type:
            raise ValueError("Invalid transaction ID prefix.")

        return transaction_id

    @classmethod
    def _create_transaction_data(
        cls,
        transaction_id: int,
        command: int,
    ) -> bytearray:

        data = bytearray(cls.PAYLOAD_SIZE)

        data[0:4] = transaction_id.to_bytes(4, "big")
        data[4] = command

        return data

    @classmethod
    def configuration_definitions(
        cls,
        transaction_id: int | None = None,
    ) -> tuple[HeatmiRequest, HeatmiRequest]:
        """Build both global configuration definition requests."""

        transaction_id = cls._resolve_transaction_id(
            cls.TRANSACTION_CONFIGURATION, transaction_id
        )

        groups_data = cls._create_transaction_data(
            transaction_id, cls.COMMAND_CONFIGURATION_GROUPS
        )

        enums_data = cls._create_transaction_data(
            transaction_id, cls.COMMAND_CONFIGURATION_ENUMS
        )

        groups_request = HeatmiRequest(
            dps_id=cls.DPS_PARAMETER_COMMAND,
            data=bytes(groups_data),
            transaction_id=transaction_id,
            response_types=(
                cls.RESPONSE_GROUP_NAMES,
                cls.RESPONSE_GROUP_FLAGS,
            ),
        )

        enums_request = HeatmiRequest(
            dps_id=cls.DPS_PARAMETER_COMMAND,
            data=bytes(enums_data),
            transaction_id=transaction_id,
            response_types=(
                cls.RESPONSE_CONFIGURATION_ENUMS,
            ),
        )

        return groups_request, enums_request

    @classmethod
    def parameter_group(
        cls,
        group_index: int,
        values_only: bool = False,
        transaction_id: int | None = None,
    ) -> HeatmiRequest:
        """Build a full or values-only parameter group request."""

        cls._validate_integer("Group index", group_index, 0, 255)
        cls._validate_boolean("Values only", values_only)

        transaction_id = cls._resolve_transaction_id(
            cls.TRANSACTION_CONFIGURATION, transaction_id
        )

        data = cls._create_transaction_data(
            transaction_id, cls.COMMAND_READ_PARAMETER_GROUP
        )

        data[5] = 0x04 if values_only else 0x00
        data[7] = group_index

        response_types = (
            (cls.RESPONSE_PARAMETER_VALUES,)
            if values_only
            else (
                cls.RESPONSE_PARAMETER_NAMES,
                cls.RESPONSE_PARAMETER_VALUES,
            )
        )

        return HeatmiRequest(
            dps_id=cls.DPS_PARAMETER_COMMAND,
            data=bytes(data),
            transaction_id=transaction_id,
            response_types=response_types,
        )

    @classmethod
    def system_status(
        cls,
        transaction_id: int | None = None,
    ) -> HeatmiRequest:
        """Build a system status request."""

        transaction_id = cls._resolve_transaction_id(
            cls.TRANSACTION_STATUS, transaction_id
        )

        data = cls._create_transaction_data(
            transaction_id, cls.COMMAND_SYSTEM_STATUS
        )

        return HeatmiRequest(
            dps_id=cls.DPS_SYSTEM_STATUS,
            data=bytes(data),
            transaction_id=transaction_id,
            response_types=(
                cls.RESPONSE_SYSTEM_DEFINITIONS,
                cls.RESPONSE_SYSTEM_VALUES,
                cls.RESPONSE_SYSTEM_ENUMS,
            ),
        )

    @classmethod
    def module_status(
        cls,
        transaction_id: int | None = None,
        *,
        values_only: bool = False,
    ) -> HeatmiRequest:
        """Build a full or values-only module status request."""

        cls._validate_boolean("Values only", values_only)
        transaction_id = cls._resolve_transaction_id(
            cls.TRANSACTION_STATUS, transaction_id
        )

        data = cls._create_transaction_data(
            transaction_id, cls.COMMAND_MODULE_STATUS
        )
        data[5] = 0x04 if values_only else 0x00

        return HeatmiRequest(
            dps_id=cls.DPS_MODULE_STATUS,
            data=bytes(data),
            transaction_id=transaction_id,
            response_types=(cls.RESPONSE_MODULE_VALUES,) if values_only else (
                cls.RESPONSE_MODULE_DEFINITIONS,
                cls.RESPONSE_MODULE_VALUES,
            ),
        )

    @classmethod
    def set_zone(
        cls,
        zone_number: int,
        enabled: bool,
        temperature: int,
    ) -> HeatmiRequest:
        """Build a heating zone enable and target temperature command."""

        cls._validate_integer("Zone number", zone_number, 1, 2)
        cls._validate_boolean("Zone enabled", enabled)
        cls._validate_integer("Zone temperature", temperature, -32768, 32767)

        data = bytearray(cls.PAYLOAD_SIZE)
        data[1] = 0x01 if enabled else 0x00
        data[2:4] = temperature.to_bytes(2, "big", signed=True)

        return HeatmiRequest(
            dps_id=cls.DPS_ZONE1_COMMAND if zone_number == 1 else cls.DPS_ZONE2_COMMAND,
            data=bytes(data),
        )

    @classmethod
    def set_dhw(
        cls,
        enabled: bool,
        temperature: int,
    ) -> HeatmiRequest:
        """Build a DHW enable and target temperature command."""

        cls._validate_boolean("DHW enabled", enabled)
        cls._validate_integer("DHW temperature", temperature, 0, 0xFFFF)

        data = bytearray(cls.PAYLOAD_SIZE)

        data[0] = 0x00
        data[1] = 0x01 if enabled else 0x00
        data[2:4] = temperature.to_bytes(2, "big")

        return HeatmiRequest(
            dps_id=cls.DPS_DHW_COMMAND,
            data=bytes(data),
        )

    @classmethod
    def set_parameter(
        cls,
        group_index: int,
        parameter_index: int,
        raw_value: int,
        transaction_id: int | None = None,
    ) -> HeatmiRequest:
        """Build a single configuration parameter write command."""

        cls._validate_integer("Group index", group_index, 0, 255)
        cls._validate_integer("Parameter index", parameter_index, 0, 255)
        cls._validate_integer("Raw value", raw_value, 0, 0xFFFF)

        transaction_id = cls._resolve_transaction_id(
            cls.TRANSACTION_CONFIGURATION, transaction_id
        )

        data = cls._create_transaction_data(
            transaction_id, cls.COMMAND_WRITE_PARAMETER
        )

        data[7] = group_index
        data[8] = parameter_index
        data[9:11] = raw_value.to_bytes(2, "big")

        return HeatmiRequest(
            dps_id=cls.DPS_PARAMETER_COMMAND,
            data=bytes(data),
            transaction_id=transaction_id,
        )

    @classmethod
    def encode_signed_value(cls, value: int) -> int:
        """Convert a signed 16-bit value to its unsigned wire representation."""

        cls._validate_integer("Signed value", value, -32768, 32767)

        return value & 0xFFFF