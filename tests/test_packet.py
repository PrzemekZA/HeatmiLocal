
"""Tests for Tuya 3.3 packets."""

import asyncio

import pytest

from custom_components.heatmi_local.heatmi.packet import (
    TuyaPacket33,
    TuyaPacketError,
)


def test_build_and_parse():
    payload = b"\x01\x02\x03\x04"

    raw = TuyaPacket33.build(1, 0x0A, payload)

    packet = TuyaPacket33.parse(raw)

    assert packet.sequence == 1
    assert packet.command == 0x0A
    assert packet.payload == payload
    assert len(raw) == 28


def test_empty_payload():
    raw = TuyaPacket33.build(1, 0x09)

    packet = TuyaPacket33.parse(raw)

    assert packet.sequence == 1
    assert packet.command == 0x09
    assert packet.payload == b""
    assert len(raw) == 24


def test_packet_header():
    raw = TuyaPacket33.build(1, 0x0A, b"\x01\x02\x03\x04")

    expected_header = bytes.fromhex(
        "000055AA"
        "00000001"
        "0000000A"
        "0000000C"
    )

    assert raw[:16] == expected_header


def test_invalid_prefix():
    raw = bytearray(TuyaPacket33.build(1, 0x0A, b"test"))
    raw[0] = 0xFF

    with pytest.raises(TuyaPacketError, match="Invalid prefix"):
        TuyaPacket33.parse(bytes(raw))


def test_invalid_suffix():
    raw = bytearray(TuyaPacket33.build(1, 0x0A, b"test"))
    raw[-1] = 0xFF

    with pytest.raises(TuyaPacketError, match="Invalid suffix"):
        TuyaPacket33.parse(bytes(raw))


def test_invalid_crc():
    raw = bytearray(TuyaPacket33.build(1, 0x0A, b"test"))
    raw[16] ^= 0xFF

    with pytest.raises(TuyaPacketError, match="CRC32 mismatch"):
        TuyaPacket33.parse(bytes(raw))


def test_invalid_length():
    raw = TuyaPacket33.build(1, 0x0A, b"test")

    with pytest.raises(TuyaPacketError, match="Invalid packet length"):
        TuyaPacket33.parse(raw[:-1])


def test_packet_too_short():
    with pytest.raises(TuyaPacketError):
        TuyaPacket33.parse(b"\x00\x00")


def test_packet_too_large():
    payload = bytes(TuyaPacket33.MAX_PACKET_SIZE)

    with pytest.raises(TuyaPacketError, match="Packet is too large"):
        TuyaPacket33.build(1, 0x0A, payload)


def test_uint32():
    buffer = bytearray(4)

    TuyaPacket33.write_uint32(buffer, 0, 0x12345678)

    assert buffer == bytes.fromhex("12345678")
    assert TuyaPacket33.read_uint32(buffer, 0) == 0x12345678


@pytest.mark.asyncio
async def test_read_async():
    raw = TuyaPacket33.build(1, 0x0A, b"test")

    reader = asyncio.StreamReader()
    reader.feed_data(raw)
    reader.feed_eof()

    packet = await TuyaPacket33.read_async(reader)

    assert packet.sequence == 1
    assert packet.command == 0x0A
    assert packet.payload == b"test"


@pytest.mark.asyncio
async def test_read_fragmented_packet():
    raw = TuyaPacket33.build(2, 0x0A, b"fragmented")

    reader = asyncio.StreamReader()

    async def feed_data():
        for offset in range(0, len(raw), 3):
            reader.feed_data(raw[offset:offset + 3])
            await asyncio.sleep(0)

        reader.feed_eof()

    feeder = asyncio.create_task(feed_data())

    packet = await TuyaPacket33.read_async(reader)

    await feeder

    assert packet.sequence == 2
    assert packet.payload == b"fragmented"


@pytest.mark.asyncio
async def test_read_disconnected():
    reader = asyncio.StreamReader()
    reader.feed_data(b"\x00\x00")
    reader.feed_eof()

    with pytest.raises(asyncio.IncompleteReadError):
        await TuyaPacket33.read_async(reader)


@pytest.mark.asyncio
async def test_read_multiple_packets():
    first = TuyaPacket33.build(1, 0x09)
    second = TuyaPacket33.build(2, 0x0A, b"test")

    reader = asyncio.StreamReader()
    reader.feed_data(first + second)
    reader.feed_eof()

    packet1 = await TuyaPacket33.read_async(reader)
    packet2 = await TuyaPacket33.read_async(reader)

    assert packet1.sequence == 1
    assert packet1.command == 0x09
    assert packet2.sequence == 2
    assert packet2.payload == b"test"
