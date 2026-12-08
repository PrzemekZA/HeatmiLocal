"""Decoder for Heatmi heating zones and domestic hot water."""

import base64
import binascii
import struct
from dataclasses import dataclass
from enum import IntEnum
from typing import Any, ClassVar


class HeatingEmitterType(IntEnum):
    """Heating emitter type."""

    RADIATOR = 0
    CONVECTOR = 1
    FLOOR_HEATING = 2


def get_allowed_heating_curves(
    emitter_type: HeatingEmitterType | None,
) -> tuple[int, ...]:
    """Return allowed raw heating curve values."""

    if emitter_type == HeatingEmitterType.RADIATOR:
        return (0, *range(9, 18))

    if emitter_type == HeatingEmitterType.FLOOR_HEATING:
        return (*range(0, 9), 17)

    return ()


def _resolve_defrost_active(
    defrost_flag: bool | None,
    enabled: bool | None,
    heating_active: bool | None,
) -> bool | None:
    """Attribute the reported defrost flag only to an actively heating section."""

    if defrost_flag is None:
        return None

    if not defrost_flag or enabled is False or heating_active is False:
        return False

    if enabled is True and heating_active is True:
        return True

    return None


@dataclass(frozen=True, slots=True)
class HeatPumpZoneState:
    """Heating zone state.

    Minimum and maximum temperatures define the currently
    available target temperature range.

    When the heating curve is active, both limits are equal
    to the automatically calculated target temperature.

    The exact meaning of measured temperature has not yet
    been confirmed.
    """

    dps_id: int
    zone_number: int

    enabled: bool | None
    target_temperature: int

    max_temperature: int
    min_temperature: int

    measured_temperature: float

    # Confirmed for zone 1, experimental for zone 2.
    heating_emitter_type: HeatingEmitterType | None

    # Experimental interpretation.
    heating_active: bool | None

    raw_data: bytes

    defrost_flag: bool | None = None

    @property
    def defrost_active(self) -> bool | None:
        """Return defrost activity attributed to this section."""

        return _resolve_defrost_active(
            self.defrost_flag, self.enabled, self.heating_active
        )


@dataclass(frozen=True, slots=True)
class HeatPumpDhwState:
    """Domestic hot water state."""

    dps_id: int

    enabled: bool | None
    target_temperature: int

    max_temperature: int
    min_temperature: int

    current_temperature: float

    # Experimental interpretation.
    heating_active: bool | None

    raw_data: bytes

    defrost_flag: bool | None = None

    @property
    def defrost_active(self) -> bool | None:
        """Return defrost activity attributed to this section."""

        return _resolve_defrost_active(
            self.defrost_flag, self.enabled, self.heating_active
        )


@dataclass(frozen=True, slots=True)
class HeatPumpBasicState:
    """Decoded basic DPS report.

    Missing fields indicate that the corresponding DPS was not
    included in the received report or could not be decoded.
    """

    zone1: HeatPumpZoneState | None = None
    zone2: HeatPumpZoneState | None = None
    dhw: HeatPumpDhwState | None = None


class HeatPumpBasicDecoder:
    """Decode basic Heatmi DPS messages."""

    DPS_ZONE1: ClassVar[int] = 106
    DPS_ZONE2: ClassVar[int] = 108
    DPS_DHW: ClassVar[int] = 110

    OFFSET_ENABLED: ClassVar[int] = 0x05
    OFFSET_TARGET_TEMPERATURE: ClassVar[int] = 0x0E
    OFFSET_MAX_TEMPERATURE: ClassVar[int] = 0x10
    OFFSET_MIN_TEMPERATURE: ClassVar[int] = 0x12
    OFFSET_CURRENT_TEMPERATURE: ClassVar[int] = 0x1C
    OFFSET_HEATING_EMITTER_TYPE: ClassVar[int] = 0x45
    OFFSET_HEATING_ACTIVE: ClassVar[int] = 0x51
    OFFSET_DEFROST: ClassVar[int] = 0x57

    EXPECTED_PAYLOAD_SIZE: ClassVar[int] = 244

    # Minimum length for existing mandatory fields; defrost is optional.
    MIN_PAYLOAD_SIZE: ClassVar[int] = 0x52

    @staticmethod
    def _read_boolean(data: bytes, offset: int) -> bool | None:
        value = data[offset]

        if value == 0:
            return False

        if value == 1:
            return True

        return None

    @classmethod
    def _read_defrost_flag(cls, data: bytes) -> bool | None:
        """Read the optional flag; DPS 110 uses the hypothesized same offset."""

        if len(data) <= cls.OFFSET_DEFROST:
            return None

        return cls._read_boolean(data, cls.OFFSET_DEFROST)

    @staticmethod
    def _read_uint16(data: bytes, offset: int) -> int:
        return struct.unpack_from(">H", data, offset)[0]

    @staticmethod
    def _read_int16(data: bytes, offset: int) -> int:
        return struct.unpack_from(">h", data, offset)[0]

    @staticmethod
    def decode_heating_emitter_type(raw: int) -> HeatingEmitterType | None:
        """Decode the raw heating emitter type."""

        try:
            return HeatingEmitterType(raw)
        except ValueError:
            return None

    @classmethod
    def _decode_base64(cls, value: Any) -> bytes | None:
        if not isinstance(value, str):
            return None

        try:
            data = base64.b64decode(value, validate=True)
        except (ValueError, binascii.Error):
            return None

        if len(data) < cls.MIN_PAYLOAD_SIZE:
            return None

        return data

    @classmethod
    def decode_zone(
        cls,
        dps_id: int,
        data: bytes,
    ) -> HeatPumpZoneState:

        if dps_id not in (cls.DPS_ZONE1, cls.DPS_ZONE2):
            raise ValueError(f"Invalid heating zone DPS: {dps_id}")

        if len(data) < cls.MIN_PAYLOAD_SIZE:
            raise ValueError("Heating zone payload is too short.")

        zone_number = 1 if dps_id == cls.DPS_ZONE1 else 2

        return HeatPumpZoneState(
            dps_id=dps_id,
            zone_number=zone_number,
            enabled=cls._read_boolean(data, cls.OFFSET_ENABLED),
            target_temperature=cls._read_int16(data, cls.OFFSET_TARGET_TEMPERATURE),
            max_temperature=cls._read_int16(data, cls.OFFSET_MAX_TEMPERATURE),
            min_temperature=cls._read_int16(data, cls.OFFSET_MIN_TEMPERATURE),
            measured_temperature=cls._read_int16(data, cls.OFFSET_CURRENT_TEMPERATURE) / 10.0,
            heating_emitter_type=cls.decode_heating_emitter_type(data[cls.OFFSET_HEATING_EMITTER_TYPE]),
            heating_active=cls._read_boolean(data, cls.OFFSET_HEATING_ACTIVE),
            raw_data=bytes(data),
            defrost_flag=cls._read_defrost_flag(data),
        )

    @classmethod
    def decode_dhw(cls, data: bytes) -> HeatPumpDhwState:
        if len(data) < cls.MIN_PAYLOAD_SIZE:
            raise ValueError("DHW payload is too short.")

        return HeatPumpDhwState(
            dps_id=cls.DPS_DHW,
            enabled=cls._read_boolean(data, cls.OFFSET_ENABLED),
            target_temperature=cls._read_uint16(data, cls.OFFSET_TARGET_TEMPERATURE),
            max_temperature=cls._read_uint16(data, cls.OFFSET_MAX_TEMPERATURE),
            min_temperature=cls._read_uint16(data, cls.OFFSET_MIN_TEMPERATURE),
            current_temperature=cls._read_int16(data, cls.OFFSET_CURRENT_TEMPERATURE) / 10.0,
            heating_active=cls._read_boolean(data, cls.OFFSET_HEATING_ACTIVE),
            raw_data=bytes(data),
            defrost_flag=cls._read_defrost_flag(data),
        )

    @classmethod
    def decode_dps(cls, response: dict[str, Any]) -> HeatPumpBasicState:
        """Decode supported DPS values from a Tuya response."""

        dps = response.get("dps")

        if not isinstance(dps, dict):
            return HeatPumpBasicState()

        zone1 = None
        zone2 = None
        dhw = None

        for key, value in dps.items():
            try:
                dps_id = int(key)
            except (TypeError, ValueError):
                continue

            if dps_id not in (cls.DPS_ZONE1, cls.DPS_ZONE2, cls.DPS_DHW):
                continue

            data = cls._decode_base64(value)

            if data is None:
                continue

            if dps_id == cls.DPS_ZONE1:
                zone1 = cls.decode_zone(dps_id, data)

            elif dps_id == cls.DPS_ZONE2:
                zone2 = cls.decode_zone(dps_id, data)

            elif dps_id == cls.DPS_DHW:
                dhw = cls.decode_dhw(data)

        return HeatPumpBasicState(
            zone1=zone1,
            zone2=zone2,
            dhw=dhw,
        )