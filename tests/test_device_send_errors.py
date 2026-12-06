"""Tests for TCP send failures and connection recovery."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio

from custom_components.heatmi_local.heatmi.device import (
    TuyaConnectionError,
    TuyaDevice33,
    TuyaSendLockTimeoutError,
)


def create_writer():
    writer = MagicMock()
    writer.is_closing.return_value = False
    writer.get_extra_info.return_value = None
    writer.drain = AsyncMock()
    writer.wait_closed = AsyncMock()

    def close():
        writer.is_closing.return_value = True

    writer.close.side_effect = close

    return writer


@pytest_asyncio.fixture
async def device():
    device = TuyaDevice33(
        ip_address="127.0.0.1",
        device_id="test-device",
        local_key="0123456789abcdef",
    )

    device._reader = asyncio.StreamReader()
    device._writer = create_writer()

    return device


@pytest.mark.asyncio
async def test_write_error_triggers_communication_failure(device):
    writer = device._writer
    callback = MagicMock()

    device.add_error_callback(callback)

    error = BrokenPipeError("Simulated write failure")
    writer.write.side_effect = error

    with pytest.raises(BrokenPipeError):
        await device._send_packet(device.CMD_CONTROL)

    assert device._communication_failed
    assert not device.is_connected

    writer.close.assert_called_once()
    writer.drain.assert_not_awaited()

    callback.assert_called_once_with(error)


@pytest.mark.asyncio
async def test_drain_error_triggers_communication_failure(device):
    writer = device._writer
    callback = MagicMock()

    device.add_error_callback(callback)

    error = ConnectionResetError("Simulated drain failure")
    writer.drain.side_effect = error

    with pytest.raises(ConnectionResetError):
        await device._send_packet(device.CMD_CONTROL)

    assert device._communication_failed
    assert not device.is_connected

    writer.write.assert_called_once()
    writer.drain.assert_awaited_once()
    writer.close.assert_called_once()

    callback.assert_called_once_with(error)


@pytest.mark.asyncio
async def test_drain_timeout_triggers_communication_failure(device):
    writer = device._writer
    callback = MagicMock()

    device.add_error_callback(callback)

    async def blocked_drain():
        await asyncio.Event().wait()

    writer.drain.side_effect = blocked_drain

    with pytest.raises(TimeoutError) as error:
        await device._send_packet(device.CMD_CONTROL, timeout=0.02)

    assert not isinstance(error.value, TuyaSendLockTimeoutError)
    assert device._communication_failed
    assert not device.is_connected

    writer.write.assert_called_once()
    writer.close.assert_called_once()

    callback.assert_called_once_with(error.value)

    assert not device._send_lock.locked()


@pytest.mark.asyncio
async def test_send_lock_timeout_does_not_disconnect(device):
    writer = device._writer
    callback = MagicMock()

    device.add_error_callback(callback)

    async with device._send_lock:
        with pytest.raises(TuyaSendLockTimeoutError):
            await device._send_packet(device.CMD_CONTROL, timeout=0.02)

        assert device.is_connected
        assert not device._communication_failed

        writer.write.assert_not_called()
        writer.drain.assert_not_awaited()
        writer.close.assert_not_called()

        callback.assert_not_called()

    sequence = await device._send_packet(device.CMD_CONTROL)

    assert sequence == 1
    assert device.is_connected

    writer.write.assert_called_once()
    writer.drain.assert_awaited_once()


@pytest.mark.asyncio
async def test_cancelled_send_does_not_disconnect(device):
    writer = device._writer
    callback = MagicMock()

    device.add_error_callback(callback)

    started = asyncio.Event()

    async def blocked_drain():
        started.set()
        await asyncio.Event().wait()

    writer.drain.side_effect = blocked_drain

    task = asyncio.create_task(device._send_packet(device.CMD_CONTROL))

    try:
        await asyncio.wait_for(started.wait(), 2)

        task.cancel()

        with pytest.raises(asyncio.CancelledError):
            await task

        assert device.is_connected
        assert not device._communication_failed
        assert not device._send_lock.locked()

        writer.close.assert_not_called()
        callback.assert_not_called()

        writer.drain.side_effect = None

        sequence = await device._send_packet(device.CMD_CONTROL)

        assert sequence == 2

    finally:
        if not task.done():
            task.cancel()

        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_communication_failure_is_reported_only_once(device):
    writer = device._writer
    callback = MagicMock()

    device.add_error_callback(callback)

    first_error = ConnectionResetError("First failure")
    second_error = BrokenPipeError("Second failure")

    device._handle_communication_error(first_error)
    device._handle_communication_error(second_error)

    assert device._communication_failed
    assert not device.is_connected

    writer.close.assert_called_once()
    callback.assert_called_once_with(first_error)

    with pytest.raises(TuyaConnectionError):
        await device._send_packet(device.CMD_CONTROL)

    writer.write.assert_not_called()

    callback.assert_called_once_with(first_error)


@pytest.mark.asyncio
async def test_reconnect_resets_communication_failure(device, monkeypatch):
    old_writer = device._writer
    new_writer = create_writer()
    new_reader = asyncio.StreamReader()

    callback = MagicMock()

    device.add_error_callback(callback)

    first_error = ConnectionResetError("First connection failure")

    device._handle_communication_error(first_error)

    assert device._communication_failed
    assert not device.is_connected

    open_connection = AsyncMock(return_value=(new_reader, new_writer))

    monkeypatch.setattr(asyncio, "open_connection", open_connection)

    try:
        await device.connect()

        assert device.is_connected
        assert not device._communication_failed
        assert device._writer is new_writer
        assert device._reader is new_reader

        old_writer.wait_closed.assert_awaited_once()

        sequence = await device._send_packet(device.CMD_CONTROL)

        assert sequence == 1

        new_writer.write.assert_called_once()

        second_error = BrokenPipeError("Second connection failure")

        new_writer.drain.side_effect = second_error

        with pytest.raises(BrokenPipeError):
            await device._send_packet(device.CMD_CONTROL)

        assert device._communication_failed
        assert not device.is_connected
        assert callback.call_count == 2

        assert callback.call_args_list[0].args == (first_error,)
        assert callback.call_args_list[1].args == (second_error,)

    finally:
        await device.disconnect()


@pytest.mark.asyncio
async def test_pending_send_cannot_use_new_connection(device, monkeypatch):
    old_writer = device._writer
    new_writer = create_writer()
    new_reader = asyncio.StreamReader()

    callback = MagicMock()

    device.add_error_callback(callback)

    monkeypatch.setattr(
        asyncio,
        "open_connection",
        AsyncMock(return_value=(new_reader, new_writer)),
    )

    task = None

    try:
        async with device._send_lock:
            task = asyncio.create_task(device._send_packet(device.CMD_CONTROL))

            await asyncio.sleep(0)

            assert not task.done()

            await device.connect()

            assert device.is_connected
            assert device._writer is new_writer

        with pytest.raises(TuyaConnectionError):
            await asyncio.wait_for(task, 2)

        assert device.is_connected
        assert not device._communication_failed

        old_writer.write.assert_not_called()
        new_writer.write.assert_not_called()

        callback.assert_not_called()

        sequence = await device._send_packet(device.CMD_CONTROL)

        assert sequence == 1

        new_writer.write.assert_called_once()

    finally:
        if task is not None:
            if not task.done():
                task.cancel()

            await asyncio.gather(task, return_exceptions=True)

        await device.disconnect()


@pytest.mark.asyncio
async def test_heartbeat_continues_after_send_lock_timeout(device):
    writer = device._writer
    callback = MagicMock()

    device.add_error_callback(callback)

    device._heartbeat_interval = 0.01

    timeout_seen = asyncio.Event()
    heartbeat_sent = asyncio.Event()

    attempts = 0

    async def heartbeat():
        nonlocal attempts

        attempts += 1

        if attempts == 1:
            timeout_seen.set()
            raise TuyaSendLockTimeoutError("Simulated send lock timeout")

        heartbeat_sent.set()

        return 1

    device.send_heartbeat = AsyncMock(side_effect=heartbeat)

    task = asyncio.create_task(device._heartbeat_loop())

    try:
        await asyncio.wait_for(timeout_seen.wait(), 2)
        await asyncio.wait_for(heartbeat_sent.wait(), 2)

        assert attempts >= 2
        assert device.is_connected
        assert not device._communication_failed

        writer.close.assert_not_called()
        callback.assert_not_called()

    finally:
        task.cancel()

        await asyncio.gather(task, return_exceptions=True)