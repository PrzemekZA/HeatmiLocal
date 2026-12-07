"""Client lifecycle and transaction tests without a pump."""
import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from custom_components.heatmi_local.heatmi.client import HeatmiClient
from custom_components.heatmi_local.heatmi.dictionary import HeatmiDictionary
from custom_components.heatmi_local.heatmi.dictionary_overrides import HeatmiDictionaryOverrides
from custom_components.heatmi_local.heatmi.requests import HeatmiRequestBuilder


def make_client():
    device = Mock()
    for name in ('connect', 'disconnect', 'start_communication', 'set_dps'):
        setattr(device, name, AsyncMock())
    storage = Mock(load=AsyncMock(return_value=HeatmiDictionary(device_id='test')), save=AsyncMock())
    overrides = Mock(load=AsyncMock(return_value=HeatmiDictionaryOverrides(device_id='test')))
    return HeatmiClient(device, storage, overrides)


@pytest.mark.asyncio
async def test_disconnected_read():
    client = make_client()
    with pytest.raises(ConnectionError):
        await client.read_system_status()


@pytest.mark.asyncio
async def test_start_stop():
    client = make_client()
    ready = asyncio.Event()
    async def synchronize():
        ready.set()
    client._synchronize = synchronize
    try:
        await client.start()
        await asyncio.wait_for(ready.wait(), 1)
        await client.start()
        assert client.device.connect.await_count == 1
    finally:
        await client.stop()
    assert not client.state.is_connected
    assert not client.queue.is_running
    client.device.disconnect.assert_awaited()


@pytest.mark.asyncio
async def test_exchange_cleanup_on_failure():
    client = make_client()
    client.device.set_dps.side_effect = OSError('send failed')
    request = HeatmiRequestBuilder.system_status()
    with pytest.raises(OSError):
        await client._exchange((request,), Mock())
    assert client._active_tx is None
    assert request.transaction_id in client._recent


@pytest.mark.asyncio
async def test_error_invalidates_session():
    client = make_client()
    client.state.start_session()
    client._on_error(OSError('lost'))
    assert client._lost.is_set()
    assert not client.state.is_connected
    assert client.state.last_connection_error == 'Connection lost or I/O failed.'
