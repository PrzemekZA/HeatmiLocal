
"""Tests for late responses after completed and failed exchanges."""

import asyncio
import base64
import struct

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio

from custom_components.heatmi_local.heatmi.client import HeatmiClient
from custom_components.heatmi_local.heatmi.requests import (
    HeatmiRequestBuilder as Builder,
)


OWN_TX = 0x01000001
NEXT_TX = 0x01000002
EXTERNAL_TX = 0x01000003

PARAMETER_VALUES = Builder.RESPONSE_PARAMETER_VALUES
PARAMETER_NAMES = Builder.RESPONSE_PARAMETER_NAMES


def create_report(transaction_id, group_index=0, total_pages=1, page_index=0, response_type=PARAMETER_VALUES):
    data = struct.pack(
        ">IBBBBB",
        transaction_id,
        total_pages,
        page_index,
        response_type,
        group_index,
        0,
    ).ljust(244, b"\x00")

    return {"dps": {"118": base64.b64encode(data).decode("ascii")}}


def send_report(client, transaction_id, **kwargs):
    client._on_dps(create_report(transaction_id, **kwargs))


def create_request(transaction_id, group_index=0):
    return Builder.parameter_group(group_index, True, transaction_id=transaction_id)


def assert_exchange_clean(client):
    assert client._active_tx is None
    assert client._active_response_types == frozenset()
    assert client._active_group_index is None
    assert client.collector._transactions == {}
    assert client.collector._waiters == {}


def assert_late_response_ignored(client, transaction_id):
    send_report(client, transaction_id)

    assert transaction_id in client._recent
    assert transaction_id not in client._recent_external
    assert not client._external
    assert client._external_task is None
    assert_exchange_clean(client)


async def complete_exchange(client, transaction_id=OWN_TX):
    async def send_response(dps_id, payload):
        send_report(client, transaction_id)

    client.device.set_dps.side_effect = send_response

    return await client._exchange(
        (create_request(transaction_id),),
        lambda tx: tx,
    )


@pytest_asyncio.fixture
async def client():
    device = MagicMock()
    device.set_dps = AsyncMock()

    client = HeatmiClient(device, AsyncMock(), AsyncMock())

    client.resolver = MagicMock()
    client.resolver.dictionary.has_parameter_group.side_effect = (
        lambda index: index in (0, 1, 2)
    )

    session = client.state.start_session()
    client.state.set_ready(session)

    client._refresh_external = AsyncMock()

    try:
        yield client
    finally:
        if client._external_task is not None:
            client._external_task.cancel()
            await asyncio.gather(client._external_task, return_exceptions=True)

        await client.queue.stop()
        client.collector.clear()


@pytest.mark.asyncio
async def test_late_response_after_success(client):
    assert await complete_exchange(client) == OWN_TX

    assert_late_response_ignored(client, OWN_TX)


@pytest.mark.asyncio
async def test_late_response_after_timeout(client):
    original_wait = client.collector.wait_for_responses

    async def short_wait(transaction_id, response_types, timeout):
        return await original_wait(transaction_id, response_types, timeout=0.01)

    client.collector.wait_for_responses = short_wait

    with pytest.raises(TimeoutError):
        await client._exchange(
            (create_request(OWN_TX),),
            lambda tx: tx,
        )

    assert_late_response_ignored(client, OWN_TX)


@pytest.mark.asyncio
async def test_late_missing_page_after_timeout(client):
    original_wait = client.collector.wait_for_responses

    async def short_wait(transaction_id, response_types, timeout):
        return await original_wait(transaction_id, response_types, timeout=0.01)

    async def send_partial_response(dps_id, payload):
        send_report(client, OWN_TX, total_pages=2, page_index=0)

    client.collector.wait_for_responses = short_wait
    client.device.set_dps.side_effect = send_partial_response

    with pytest.raises(TimeoutError):
        await client._exchange(
            (create_request(OWN_TX),),
            lambda tx: tx,
        )

    send_report(client, OWN_TX, total_pages=2, page_index=1)

    assert OWN_TX in client._recent
    assert OWN_TX not in client._recent_external
    assert not client._external
    assert client._external_task is None
    assert_exchange_clean(client)


@pytest.mark.asyncio
async def test_late_response_after_cancellation(client):
    sent = asyncio.Event()

    async def send_partial_response(dps_id, payload):
        send_report(client, OWN_TX, total_pages=2, page_index=0)
        sent.set()

    client.device.set_dps.side_effect = send_partial_response

    task = asyncio.create_task(
        client._exchange((create_request(OWN_TX),), lambda tx: tx)
    )

    try:
        await asyncio.wait_for(sent.wait(), timeout=2)

        async with asyncio.timeout(2):
            while OWN_TX not in client.collector._waiters:
                await asyncio.sleep(0)

        task.cancel()

        with pytest.raises(asyncio.CancelledError):
            await task

        assert_late_response_ignored(client, OWN_TX)

    finally:
        if not task.done():
            task.cancel()

        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_late_response_after_send_failure(client):
    client.device.set_dps.side_effect = OSError("Simulated send failure")

    with pytest.raises(OSError, match="Simulated send failure"):
        await client._exchange(
            (create_request(OWN_TX),),
            lambda tx: tx,
        )

    assert_late_response_ignored(client, OWN_TX)


@pytest.mark.asyncio
async def test_late_response_after_decode_failure(client):
    async def send_response(dps_id, payload):
        send_report(client, OWN_TX)

    def fail_decode(transaction_id):
        raise ValueError("Simulated decode failure")

    client.device.set_dps.side_effect = send_response

    with pytest.raises(ValueError, match="Simulated decode failure"):
        await client._exchange(
            (create_request(OWN_TX),),
            fail_decode,
        )

    assert_late_response_ignored(client, OWN_TX)


@pytest.mark.asyncio
async def test_late_response_during_next_exchange(client):
    assert await complete_exchange(client) == OWN_TX

    async def send_response(dps_id, payload):
        send_report(client, NEXT_TX, total_pages=2, page_index=0)

        send_report(client, OWN_TX, total_pages=2, page_index=1)

        assert OWN_TX not in client.collector._transactions
        assert not client.collector.is_response_complete(NEXT_TX, PARAMETER_VALUES)
        assert not client._external

        send_report(client, NEXT_TX, total_pages=2, page_index=1)

    client.device.set_dps.side_effect = send_response

    result = await client._exchange(
        (create_request(NEXT_TX),),
        lambda tx: tx,
    )

    assert result == NEXT_TX
    assert OWN_TX in client._recent
    assert NEXT_TX in client._recent
    assert_exchange_clean(client)


@pytest.mark.asyncio
async def test_repeated_late_responses_do_not_expand_history(client):
    await complete_exchange(client)

    original_history = client._recent.copy()

    for _ in range(1000):
        send_report(client, OWN_TX)

    assert client._recent == original_history
    assert not client._recent_external
    assert not client._external
    assert client._external_task is None
    assert_exchange_clean(client)


@pytest.mark.asyncio
async def test_late_response_with_different_group_is_ignored(client):
    await complete_exchange(client)

    send_report(client, OWN_TX, group_index=2)

    assert not client._external
    assert OWN_TX not in client._recent_external
    assert client._external_task is None
    assert_exchange_clean(client)


@pytest.mark.asyncio
async def test_late_response_with_different_type_is_ignored(client):
    await complete_exchange(client)

    send_report(client, OWN_TX, response_type=PARAMETER_NAMES)

    assert not client._external
    assert OWN_TX not in client._recent_external
    assert client._external_task is None
    assert_exchange_clean(client)


@pytest.mark.asyncio
async def test_generator_rejects_timed_out_transaction_id(client):
    original_wait = client.collector.wait_for_responses

    async def short_wait(transaction_id, response_types, timeout):
        return await original_wait(transaction_id, response_types, timeout=0.01)

    client.collector.wait_for_responses = short_wait

    with pytest.raises(TimeoutError):
        await client._exchange(
            (create_request(OWN_TX),),
            lambda tx: tx,
        )

    with patch.object(Builder, "create_transaction_id", side_effect=[OWN_TX, NEXT_TX]) as generator:
        transaction_id = client._create_transaction_id(
            Builder.TRANSACTION_CONFIGURATION
        )

    assert transaction_id == NEXT_TX
    assert generator.call_count == 2
    assert OWN_TX in client._recent
    assert_exchange_clean(client)


@pytest.mark.asyncio
async def test_external_report_after_late_own_response(client):
    await complete_exchange(client)

    send_report(client, OWN_TX, group_index=0)
    send_report(client, EXTERNAL_TX, group_index=2)

    assert client._external == {2}
    assert EXTERNAL_TX in client._recent_external
    assert OWN_TX not in client._recent_external

    assert client._external_task is not None

    await asyncio.wait_for(client._external_task, timeout=2)

    client._refresh_external.assert_awaited_once()

    assert_exchange_clean(client)
