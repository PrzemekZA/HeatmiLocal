"""Regression tests for the first Core stability changes."""
import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.heatmi_local.heatmi.device import TuyaDevice33
from custom_components.heatmi_local.heatmi.request_queue import HeatmiRequestQueue
from tests.test_client import make_client


@pytest.mark.asyncio
async def test_default_execution_limit():
    queue = HeatmiRequestQueue()
    await queue.start()
    try:
        future = queue.submit('test', AsyncMock())
        assert queue._pending[0].timeout == 300
        await future
    finally:
        await queue.stop()


@pytest.mark.asyncio
async def test_optional_sync_failure_continues():
    client = make_client()
    client.device.get_dps = AsyncMock()
    client.state.start_session()
    client._basic.set()
    client.resolver = MagicMock()
    client.resolver.dictionary.configuration.configuration.groups = []
    client._read = AsyncMock(side_effect=TimeoutError)
    client.read_system_status = AsyncMock(side_effect=TimeoutError)
    client.read_module_status = AsyncMock()
    await client._synchronize()
    client.read_module_status.assert_awaited_once()


@pytest.mark.asyncio
async def test_three_missing_heartbeat_responses():
    device = TuyaDevice33('127.0.0.1', 'test', '0123456789abcdef', heartbeat_interval=0.001)
    device._writer = MagicMock()
    device._writer.is_closing.return_value = False
    device._reader = MagicMock()
    device._reader.at_eof.return_value = False
    device.send_heartbeat = AsyncMock()
    device._handle_communication_error = MagicMock()
    await asyncio.wait_for(device._heartbeat_loop(), 1)
    assert device.send_heartbeat.await_count == 3
    assert device.missed_heartbeat_count == 3
    device._handle_communication_error.assert_called_once()


@pytest.mark.asyncio
async def test_queue_peak_depth_and_safe_failure_log(caplog):
    queue = HeatmiRequestQueue()
    await queue.start()
    try:
        caplog.set_level('DEBUG')
        first = queue.submit('private-request-name', AsyncMock(side_effect=ValueError('private-error-text')))
        second = queue.submit('second', AsyncMock())
        assert queue.statistics.max_pending_count == 2
        with pytest.raises(ValueError):
            await first
        await second
        assert queue.statistics.max_pending_count == 2
        assert 'private-request-name' not in caplog.text
        assert 'private-error-text' not in caplog.text
    finally:
        await queue.stop()


def test_session_statistics(monkeypatch):
    client = make_client()
    monkeypatch.setattr('custom_components.heatmi_local.heatmi.client.time.monotonic', lambda: 15.0)
    client._ready_since = 10.0
    client._successful_sessions = 1
    assert client.connection_statistics['current_ready_seconds'] == 5.0
    client._record_session_end()
    client._record_session_end()
    assert client.connection_statistics == {
        'successful_sessions': 1,
        'ended_sessions': 1,
        'current_ready_seconds': 0.0,
        'total_ready_seconds': 5.0,
    }


@pytest.mark.asyncio
async def test_communication_error_log_does_not_expose_details(caplog):
    device = TuyaDevice33('127.0.0.1', 'test', '0123456789abcdef')
    device._writer = MagicMock()
    device._handle_communication_error(ValueError('private-error-text'))
    assert 'private-error-text' not in caplog.text
    assert 'ValueError' in caplog.text


@pytest.mark.asyncio
async def test_control_statistics_count_actual_sends():
    client = make_client()
    request = MagicMock()

    async def operation():
        await client._send_control(request)
        await client._send_control(request)
        raise ValueError('failure')

    with pytest.raises(ValueError):
        await client._run_control(operation)
    await client._run_control(lambda: client._send_control(request))
    assert client.operation_statistics == {
        'failed_reads': 0, 'failed_controls': 1,
        'write_attempts': 3, 'write_retries': 1,
    }


@pytest.mark.asyncio
async def test_read_statistics_count_execution_failure():
    client = make_client()
    client.state.start_session()
    await client.queue.start()
    try:
        with pytest.raises(ValueError):
            await client._read('configuration', AsyncMock(side_effect=ValueError), 7)
        assert client.operation_statistics['failed_reads'] == 1
    finally:
        await client.queue.stop()
