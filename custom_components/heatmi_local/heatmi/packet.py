
"""Tuya 3.3 packet encoding and decoding."""

import asyncio
import struct
from .crypto import TuyaCrypto
from dataclasses import dataclass
from typing import ClassVar


class TuyaPacketError(ValueError):
    """Invalid Tuya packet."""


@dataclass(slots=True)
class TuyaPacket33:
    """Represents a Tuya 3.3 protocol packet."""

    PREFIX: ClassVar[int] = 0x000055AA
    SUFFIX: ClassVar[int] = 0x0000AA55

    HEADER_SIZE: ClassVar[int] = 16
    FOOTER_SIZE: ClassVar[int] = 8
    MAX_PACKET_SIZE: ClassVar[int] = 1024 * 1024

    sequence: int
    command: int
    payload: bytes

    @classmethod
    def build(cls, sequence: int, command: int, payload: bytes | None = None) -> bytes:
        """Build a Tuya 3.3 packet."""

        if payload is None:
            payload = b""

        length = len(payload) + cls.FOOTER_SIZE

        if length > cls.MAX_PACKET_SIZE:
            raise TuyaPacketError(f"Packet is too large: {length}")

        header = struct.pack(">IIII", cls.PREFIX, sequence, command, length)

        packet = header + payload

        crc = TuyaCrypto.crc32(packet)

        footer = struct.pack(">II", crc, cls.SUFFIX)

        return packet + footer

    @classmethod
    def parse(cls, packet: bytes) -> "TuyaPacket33":
        """Parse and validate a Tuya 3.3 packet."""

        if packet is None or len(packet) < cls.HEADER_SIZE + cls.FOOTER_SIZE:
            raise TuyaPacketError("Invalid Tuya 3.3 packet size.")

        prefix, sequence, command, length = struct.unpack_from(">IIII", packet, 0)

        if prefix != cls.PREFIX:
            raise TuyaPacketError(f"Invalid prefix: {prefix:08X}")

        if (
            length < cls.FOOTER_SIZE
            or length > cls.MAX_PACKET_SIZE
            or len(packet) != cls.HEADER_SIZE + length
        ):
            raise TuyaPacketError("Invalid packet length.")

        crc_offset = len(packet) - cls.FOOTER_SIZE

        received_crc, suffix = struct.unpack_from(">II", packet, crc_offset)

        if suffix != cls.SUFFIX:
            raise TuyaPacketError(f"Invalid suffix: {suffix:08X}")

        calculated_crc = TuyaCrypto.crc32(packet, 0, crc_offset)

        if received_crc != calculated_crc:
            raise TuyaPacketError(
                f"CRC32 mismatch. "
                f"Received: {received_crc:08X}, "
                f"Calculated: {calculated_crc:08X}"
            )

        payload = packet[cls.HEADER_SIZE:crc_offset]

        return cls(sequence=sequence, command=command, payload=payload)

    @classmethod
    async def read_async(cls, reader: asyncio.StreamReader) -> "TuyaPacket33":
        """Read a complete Tuya 3.3 packet from a TCP stream."""

        header = await reader.readexactly(cls.HEADER_SIZE)

        prefix, _, _, length = struct.unpack(">IIII", header)

        if prefix != cls.PREFIX:
            raise TuyaPacketError(f"Invalid prefix: {prefix:08X}")

        if length < cls.FOOTER_SIZE or length > cls.MAX_PACKET_SIZE:
            raise TuyaPacketError(f"Invalid packet length: {length}")

        body = await reader.readexactly(length)

        return cls.parse(header + body)

    @staticmethod
    def read_uint32(buffer: bytes, offset: int) -> int:
        """Read an unsigned 32-bit big-endian integer."""

        return struct.unpack_from(">I", buffer, offset)[0]

    @staticmethod
    def write_uint32(buffer: bytearray, offset: int, value: int) -> None:
        """Write an unsigned 32-bit big-endian integer."""

        struct.pack_into(">I", buffer, offset, value)
