
"""Tests for asynchronous Tuya 3.3 communication."""

import asyncio
import json

import pytest

from custom_components.heatmi_local.heatmi.crypto import TuyaCrypto
from custom_components.heatmi_local.heatmi.device import (
    TuyaDevice33,
    TuyaConnectionError,
    TuyaResponseError,
)
from custom_components.heatmi_local.heatmi.packet import TuyaPacket33


TEST_KEY = "0123456789abcdef"
TEST_DEVICE_ID = "test_device_id"


def create_device():
    return TuyaDevice33("127.0.0.1", TEST_DEVICE_ID, TEST_KEY)


def create_response(payload, command=0x08):
    return TuyaPacket33(sequence=1, command=command, payload=payload)


def test_create_device():
    device = create_device()

    assert not device.is_connected
    assert not device.is_communication_running


def test_invalid_local_key():
    with pytest.raises(ValueError, match="16 bytes"):
        TuyaDevice33("127.0.0.1", TEST_DEVICE_ID, "invalid")


def test_decode_empty_response():
    device = create_device()

    packet = create_response(bytes(4))

    assert device._decode_response(packet) is None


def test_decode_plain_response():
    device = create_device()

    packet = create_response(bytes(4) + b'{"dps":{"110":"test"}}')

    assert device._decode_response(packet) == {
        "dps": {"110": "test"}
    }


@pytest.mark.parametrize("with_header", [False, True])
def test_decode_encrypted_response(with_header):
    device = create_device()

    data = b'{"dps":{"110":"test"}}'

    encrypted = TuyaCrypto.encrypt_ecb(TEST_KEY.encode(), data)

    header = TuyaDevice33.VERSION_HEADER if with_header else b""

    packet = create_response(bytes(4) + header + encrypted)

    assert device._decode_response(packet) == {
        "dps": {"110": "test"}
    }


def test_decode_invalid_return_code():
    device = create_device()

    packet = create_response(bytes.fromhex("00000001"))

    with pytest.raises(TuyaResponseError, match="Device returned error"):
        device._decode_response(packet)


def test_decode_missing_return_code():
    device = create_device()

    packet = create_response(b"\x00\x00")

    with pytest.raises(TuyaResponseError, match="return code"):
        device._decode_response(packet)


def test_decode_invalid_json():
    device = create_device()

    packet = create_response(bytes(4) + b"{invalid")

    with pytest.raises(TuyaResponseError):
        device._decode_response(packet)


def test_decode_invalid_encrypted_data():
    device = create_device()

    packet = create_response(bytes(4) + b"\x01\x02\x03")

    with pytest.raises(TuyaResponseError):
        device._decode_response(packet)


def test_dps_callback():
    device = create_device()

    received = []

    device.add_dps_callback(received.append)

    response = {"dps": {"110": "test"}}

    device._notify_dps(response)

    assert received == [response]


def test_remove_dps_callback():
    device = create_device()

    received = []

    callback = received.append

    device.add_dps_callback(callback)
    device.remove_dps_callback(callback)

    device._notify_dps({"dps": {"110": "test"}})

    assert received == []


@pytest.mark.asyncio
async def test_send_without_connection():
    device = create_device()

    with pytest.raises(TuyaConnectionError):
        await device.get_dps()


@pytest.mark.asyncio
async def test_start_without_connection():
    device = create_device()

    with pytest.raises(TuyaConnectionError):
        await device.start_communication()


@pytest.mark.asyncio
async def test_disconnect_without_connection():
    device = create_device()

    await device.disconnect()

    assert not device.is_connected


@pytest.mark.asyncio
async def test_tcp_get_dps():
    received_request = asyncio.get_running_loop().create_future()
    received_response = asyncio.get_running_loop().create_future()

    async def handle_client(reader, writer):
        try:
            packet = await TuyaPacket33.read_async(reader)

            decrypted = TuyaCrypto.decrypt_ecb(
                TEST_KEY.encode(), packet.payload
            )

            received_request.set_result(
                (packet, json.loads(decrypted))
            )

            response = b'{"dps":{"110":"test"}}'

            encrypted = TuyaCrypto.encrypt_ecb(
                TEST_KEY.encode(), response
            )

            raw = TuyaPacket33.build(
                packet.sequence, 0x0A, bytes(4) + encrypted
            )

            writer.write(raw)
            await writer.drain()

            await reader.read()

        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(
        handle_client, "127.0.0.1", 0
    )

    port = server.sockets[0].getsockname()[1]

    device = TuyaDevice33(
        "127.0.0.1", TEST_DEVICE_ID, TEST_KEY, port=port
    )

    def on_dps(response):
        if not received_response.done():
            received_response.set_result(response)

    device.add_dps_callback(on_dps)

    async with server:
        try:
            await device.connect()
            await device.start_communication()

            sequence = await device.get_dps()

            packet, request = await asyncio.wait_for(
                received_request, 2.0
            )

            response = await asyncio.wait_for(
                received_response, 2.0
            )

            assert sequence == 1
            assert packet.command == 0x0A

            assert request["gwId"] == TEST_DEVICE_ID
            assert request["devId"] == TEST_DEVICE_ID
            assert request["uid"] == TEST_DEVICE_ID

            assert response == {"dps": {"110": "test"}}

            assert device.is_communication_running

        finally:
            await device.disconnect()

    assert not device.is_connected
    assert not device.is_communication_running


@pytest.mark.asyncio
async def test_tcp_set_dps():
    received_request = asyncio.get_running_loop().create_future()

    async def handle_client(reader, writer):
        try:
            packet = await TuyaPacket33.read_async(reader)

            decrypted = TuyaCrypto.decrypt_ecb(
                TEST_KEY.encode(), packet.payload[15:]
            )

            received_request.set_result(
                (packet, json.loads(decrypted))
            )

            await reader.read()

        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(
        handle_client, "127.0.0.1", 0
    )

    port = server.sockets[0].getsockname()[1]

    device = TuyaDevice33(
        "127.0.0.1", TEST_DEVICE_ID, TEST_KEY, port=port
    )

    async with server:
        try:
            await device.connect()

            await device.set_dps(111, "test_value")

            packet, request = await asyncio.wait_for(
                received_request, 2.0
            )

            assert packet.command == 0x07

            assert packet.payload[:15] == TuyaDevice33.VERSION_HEADER

            assert request["dps"] == {"111": "test_value"}

        finally:
            await device.disconnect()


@pytest.mark.asyncio
async def test_tcp_heartbeat():
    received_packet = asyncio.get_running_loop().create_future()

    async def handle_client(reader, writer):
        try:
            packet = await TuyaPacket33.read_async(reader)

            received_packet.set_result(packet)

            await reader.read()

        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(
        handle_client, "127.0.0.1", 0
    )

    port = server.sockets[0].getsockname()[1]

    device = TuyaDevice33(
        "127.0.0.1",
        TEST_DEVICE_ID,
        TEST_KEY,
        port=port,
        heartbeat_interval=0.05,
    )

    async with server:
        try:
            await device.connect()
            await device.start_communication()

            packet = await asyncio.wait_for(
                received_packet, 2.0
            )

            assert packet.command == 0x09
            assert packet.payload == b""

        finally:
            await device.disconnect()


@pytest.mark.asyncio
async def test_tcp_remote_disconnect():
    received_error = asyncio.get_running_loop().create_future()

    async def handle_client(reader, writer):
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(
        handle_client, "127.0.0.1", 0
    )

    port = server.sockets[0].getsockname()[1]

    device = TuyaDevice33(
        "127.0.0.1", TEST_DEVICE_ID, TEST_KEY, port=port
    )

    def on_error(error):
        if not received_error.done():
            received_error.set_result(error)

    device.add_error_callback(on_error)

    async with server:
        try:
            await device.connect()
            await device.start_communication()

            error = await asyncio.wait_for(received_error, 2.0)

            assert isinstance(error, (OSError, asyncio.IncompleteReadError))
            assert not device.is_communication_running

        finally:
            await device.disconnect()
