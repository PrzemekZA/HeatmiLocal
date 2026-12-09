"""Tests for Tuya TCP receive failures and recovery."""

import asyncio
import struct
import json
from types import SimpleNamespace

from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio

from custom_components.heatmi_local.heatmi import device as device_module
from custom_components.heatmi_local.heatmi.crypto import TuyaCrypto
from custom_components.heatmi_local.heatmi.device import TuyaDevice33
from custom_components.heatmi_local.heatmi.packet import (
    TuyaPacket33,
    TuyaPacketError,
)


@pytest_asyncio.fixture
async def connection():
    device = TuyaDevice33(
        "127.0.0.1",
        "test_device_id",
        "0123456789abcdef",
        heartbeat_interval=60,
        receive_timeout=0.1,
    )

    reader = asyncio.StreamReader()

    writer = MagicMock()
    writer.is_closing.return_value = False
    writer.wait_closed = AsyncMock()

    device._reader = reader
    device._writer = writer

    errors = []
    responses = []

    error_received = asyncio.Event()
    response_received = asyncio.Event()

    def on_error(error):
        errors.append(error)
        error_received.set()

    def on_response(response):
        responses.append(response)
        response_received.set()

    device.add_error_callback(on_error)
    device.add_dps_callback(on_response)

    try:
        yield (
            device,
            reader,
            writer,
            errors,
            responses,
            error_received,
            response_received,
        )

    finally:
        await device.disconnect()


def create_response(sequence=1, value="test"):
    payload = bytes(4) + (
        '{"dps":{"110":"' + value + '"}}'
    ).encode("utf-8")

    return TuyaPacket33.build(sequence, 0x08, payload)


async def assert_communication_failure(connection, error_type):
    (
        device,
        _reader,
        writer,
        errors,
        responses,
        error_received,
        _response_received,
    ) = connection

    await asyncio.wait_for(error_received.wait(), 2)

    assert len(errors) == 1
    assert isinstance(errors[0], error_type)

    assert not device.is_connected
    assert not device.is_communication_running

    assert responses == []

    writer.close.assert_called_once()

    await asyncio.sleep(0)

    assert len(errors) == 1


@pytest.mark.asyncio
async def test_disconnect_during_packet_body(connection):
    device, reader, *_ = connection

    raw = create_response()

    reader.feed_data(raw[:TuyaPacket33.HEADER_SIZE + 3])
    reader.feed_eof()

    await device.start_communication()

    await assert_communication_failure(
        connection,
        asyncio.IncompleteReadError,
    )


@pytest.mark.asyncio
async def test_receive_header_timeout(connection):
    device, reader, *_ = connection

    raw = create_response()

    reader.feed_data(raw[:5])

    await device.start_communication()

    await assert_communication_failure(
        connection,
        TimeoutError,
    )


@pytest.mark.asyncio
async def test_receive_body_timeout(connection):
    device, reader, *_ = connection

    raw = create_response()

    reader.feed_data(raw[:TuyaPacket33.HEADER_SIZE + 3])

    await device.start_communication()

    await assert_communication_failure(
        connection,
        TimeoutError,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "corruption",
    ["prefix", "suffix", "crc"],
)
async def test_corrupted_packet_closes_connection(
    connection,
    corruption,
):
    device, reader, *_ = connection

    raw = bytearray(create_response())

    if corruption == "prefix":
        raw[0] ^= 0xFF

    elif corruption == "suffix":
        raw[-1] ^= 0xFF

    elif corruption == "crc":
        raw[-8] ^= 0xFF

    reader.feed_data(bytes(raw))

    # A valid packet must not be processed after a framing failure.
    reader.feed_data(create_response(sequence=2))

    await device.start_communication()

    await assert_communication_failure(
        connection,
        TuyaPacketError,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "length",
    [
        0,
        TuyaPacket33.FOOTER_SIZE - 1,
        TuyaPacket33.MAX_PACKET_SIZE + 1,
        0xFFFFFFFF,
    ],
)
async def test_invalid_length_rejected_without_body(
    connection,
    length,
):
    device, reader, *_ = connection

    header = struct.pack(
        ">IIII",
        TuyaPacket33.PREFIX,
        1,
        0x08,
        length,
    )

    # Only the header is supplied. The receiver must reject
    # the invalid length without waiting for the packet body.
    reader.feed_data(header)

    await device.start_communication()

    await assert_communication_failure(
        connection,
        TuyaPacketError,
    )


@pytest.mark.asyncio
async def test_invalid_json_does_not_close_connection(connection):
    (
        device,
        reader,
        writer,
        errors,
        responses,
        _error_received,
        response_received,
    ) = connection

    invalid = TuyaPacket33.build(
        1,
        0x08,
        bytes(4) + b"{invalid",
    )

    valid = create_response(sequence=2, value="valid")

    reader.feed_data(invalid + valid)

    await device.start_communication()

    await asyncio.wait_for(response_received.wait(), 2)

    assert responses == [{"dps": {"110": "valid"}}]
    assert errors == []

    assert device.is_connected
    assert device.is_communication_running

    writer.close.assert_not_called()


@pytest.mark.asyncio
async def test_invalid_encryption_does_not_close_connection(connection):
    (
        device,
        reader,
        writer,
        errors,
        responses,
        _error_received,
        response_received,
    ) = connection

    invalid = TuyaPacket33.build(
        1,
        0x08,
        bytes(4) + b"\x01\x02\x03",
    )

    valid = create_response(sequence=2, value="valid")

    reader.feed_data(invalid + valid)

    await device.start_communication()

    await asyncio.wait_for(response_received.wait(), 2)

    assert responses == [{"dps": {"110": "valid"}}]
    assert errors == []

    assert device.is_connected
    assert device.is_communication_running

    writer.close.assert_not_called()


@pytest.mark.asyncio
async def test_nonzero_return_code_does_not_close_connection(connection):
    (
        device,
        reader,
        writer,
        errors,
        responses,
        _error_received,
        response_received,
    ) = connection

    invalid = TuyaPacket33.build(
        1,
        0x08,
        bytes.fromhex("00000001"),
    )

    valid = create_response(sequence=2, value="valid")

    reader.feed_data(invalid + valid)

    await device.start_communication()

    await asyncio.wait_for(response_received.wait(), 2)

    assert responses == [{"dps": {"110": "valid"}}]
    assert errors == []

    assert device.is_connected
    assert device.is_communication_running

    writer.close.assert_not_called()


@pytest.mark.asyncio
async def test_heartbeat_response_is_not_forwarded(connection):
    (
        device,
        reader,
        writer,
        errors,
        responses,
        _error_received,
        response_received,
    ) = connection

    heartbeat = TuyaPacket33.build(1, 0x09)

    valid = create_response(sequence=2, value="valid")

    reader.feed_data(heartbeat + valid)

    await device.start_communication()

    await asyncio.wait_for(response_received.wait(), 2)

    assert responses == [{"dps": {"110": "valid"}}]
    assert errors == []

    assert device.is_connected
    assert device.is_communication_running

    writer.close.assert_not_called()

@pytest.mark.asyncio
@pytest.mark.parametrize("encrypted", [False, True])
async def test_excessively_nested_json_is_discarded_without_disconnect(connection, encrypted, caplog, monkeypatch):
    device, reader, writer, errors, responses, error_received, response_received = connection
    data = b'{"dps":[[0]]}'
    malformed = data.decode("utf-8")

    # Recursion limits of the C JSON parser differ by Python version and OS.
    # Inject exactly that parser failure without relying on a platform stack limit.
    def loads(value):
        if value == malformed:
            raise RecursionError("JSON decoder nesting limit")
        return json.loads(value)

    monkeypatch.setattr(device_module, "json", SimpleNamespace(loads=loads))
    if encrypted:
        data = TuyaCrypto.encrypt_ecb(b"0123456789abcdef", data)
    invalid = TuyaPacket33.build(1, 0x08, bytes(4) + data)
    reader.feed_data(invalid + create_response(sequence=2, value="valid"))
    await device.start_communication()
    await asyncio.wait_for(response_received.wait(), 2)
    assert responses == [{"dps": {"110": "valid"}}]
    assert not errors
    assert not error_received.is_set()
    assert device.is_connected and device.is_communication_running
    writer.close.assert_not_called()
    assert "Invalid Tuya response (TuyaResponseError)" in caplog.text
    assert "0123456789abcdef" not in caplog.text
