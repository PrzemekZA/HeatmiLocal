"""Tests for transaction cleanup and bounded internal storage."""

import asyncio
import base64
import struct

from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio

from custom_components.heatmi_local.heatmi.client import HeatmiClient
from custom_components.heatmi_local.heatmi.collector import (
    HeatPumpResponseCollector,
)
from custom_components.heatmi_local.heatmi.request_queue import (
    HeatmiRequestPriority as Priority,
)
from custom_components.heatmi_local.heatmi.requests import (
    HeatmiRequestBuilder as Builder,
)


def create_page(transaction_id, total_pages=1, page_index=0, response_type=5, group_index=0):
    """Create a simulated response page."""

    data = struct.pack(
        ">IBBBB",
        transaction_id,
        total_pages,
        page_index,
        response_type,
        group_index,
    )

    return data.ljust(244, b"\x00")


def create_report(transaction_id, group_index=0):
    """Create a simulated external DPS report."""

    data = create_page(transaction_id, group_index=group_index)

    return {
        "dps": {
            "118": base64.b64encode(data).decode("ascii"),
        },
    }


def create_request(transaction_id):
    """Create a real parameter values request for group zero."""

    return Builder.parameter_group(0, True, transaction_id=transaction_id)


def assert_collector_empty(collector):
    """Verify that no transactions or waiters remain."""

    assert collector._transactions == {}
    assert collector._waiters == {}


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

    await client.queue.start()

    try:
        yield client

    finally:
        if client._external_task is not None:
            client._external_task.cancel()

            await asyncio.gather(
                client._external_task,
                return_exceptions=True,
            )

        await client.queue.stop()
        client.collector.clear()


@pytest.mark.asyncio
async def test_one_thousand_successful_transactions_are_removed(client):
    """Completed exchanges must not accumulate response pages."""

    async def send_response(dps_id, payload):
        transaction_id = client._active_tx

        client._on_dps(create_report(transaction_id))

    client.device.set_dps.side_effect = send_response

    for transaction_id in range(0x01000001, 0x01000000 + 1001):

        request = create_request(transaction_id)

        def decode(tx):
            assert client.collector.is_response_complete(tx, 5)
            return tx

        result = await client.queue.execute(
            "Transaction",
            lambda: client._exchange((request,), decode),
            Priority.MAIN_PARAMETERS,
            key="transaction",
        )

        assert result == transaction_id
        assert client._active_tx is None
        assert_collector_empty(client.collector)

    await client.queue.wait_idle(timeout=2)

    assert client.queue.statistics.completed == 1000
    assert client.queue.pending_count == 0
    assert not client.queue.contains_key("transaction")
    assert len(client._recent) == 1000
    assert not client._external
    assert client._external_task is None


@pytest.mark.asyncio
async def test_one_thousand_external_reports_do_not_fill_collector(client):
    """External reports must not be stored as own transactions."""

    calls = []

    async def read_group(index):
        calls.append(index)
        return index

    client._group = read_group

    for transaction_id in range(10000, 11000):

        client._on_dps(
            create_report(
                transaction_id,
                group_index=transaction_id % 3,
            )
        )

        assert_collector_empty(client.collector)
        assert len(client._external) <= 3

    assert client._external_task is not None

    await asyncio.wait_for(client._external_task, timeout=2)
    await client.queue.wait_idle(timeout=2)

    assert sorted(calls) == [0, 1, 2]
    assert client.queue.statistics.completed == 3
    assert not client._external
    assert not client._recent
    assert_collector_empty(client.collector)


@pytest.mark.asyncio
async def test_repeated_waiter_cancellation_does_not_accumulate_waiters():
    """Cancelled waiters must be removed immediately."""

    collector = HeatPumpResponseCollector()

    for transaction_id in range(1, 201):

        collector.process_page(
            118,
            create_page(transaction_id, total_pages=2),
        )

        waiter = asyncio.create_task(
            collector.wait_for_responses(
                transaction_id,
                (5,),
                timeout=2,
            )
        )

        try:
            await asyncio.sleep(0)

            assert transaction_id in collector._waiters

            waiter.cancel()

            with pytest.raises(asyncio.CancelledError):
                await waiter

            assert collector._waiters == {}

        finally:
            if not waiter.done():
                waiter.cancel()

                await asyncio.gather(
                    waiter,
                    return_exceptions=True,
                )

            collector.remove_transaction(transaction_id)

        assert_collector_empty(collector)


@pytest.mark.asyncio
async def test_repeated_send_failures_remove_transactions(client):
    """Failed transmissions must not leave collected pages behind."""

    async def fail_send(dps_id, payload):
        transaction_id = client._active_tx

        client.collector.process_page(
            118,
            create_page(transaction_id, total_pages=2),
        )

        raise OSError("Simulated transmission failure")

    client.device.set_dps.side_effect = fail_send

    for transaction_id in range(0x01000001, 0x01000000 + 101):

        request = create_request(transaction_id)

        with pytest.raises(OSError, match="Simulated transmission failure"):

            await client._exchange(
                (request,),
                lambda tx: tx,
            )

        assert client._active_tx is None
        assert transaction_id in client._recent
        assert_collector_empty(client.collector)

    assert len(client._recent) == 100


@pytest.mark.asyncio
async def test_repeated_decoder_failures_remove_transactions(client):
    """Decoder errors must not leave completed responses behind."""

    async def send_response(dps_id, payload):
        client._on_dps(create_report(client._active_tx))

    def fail_decode(transaction_id):
        assert client.collector.is_response_complete(transaction_id, 5)

        raise ValueError("Simulated decoder failure")

    client.device.set_dps.side_effect = send_response

    for transaction_id in range(0x01000001, 0x01000000 + 101):

        request = create_request(transaction_id)

        with pytest.raises(ValueError, match="Simulated decoder failure"):

            await client._exchange(
                (request,),
                fail_decode,
            )

        assert client._active_tx is None
        assert transaction_id in client._recent
        assert_collector_empty(client.collector)

    assert len(client._recent) == 100


@pytest.mark.asyncio
async def test_repeated_response_timeouts_remove_transactions(client):
    """Timed-out exchanges must remove partial responses and waiters."""

    original_wait = client.collector.wait_for_responses

    async def short_wait(transaction_id, response_types, timeout):
        return await original_wait(
            transaction_id,
            response_types,
            timeout=0.005,
        )

    async def send_partial_response(dps_id, payload):
        transaction_id = client._active_tx

        client.collector.process_page(
            118,
            create_page(transaction_id, total_pages=2),
        )

    client.collector.wait_for_responses = short_wait
    client.device.set_dps.side_effect = send_partial_response

    for transaction_id in range(0x01000001, 0x01000000 + 51):

        request = create_request(transaction_id)

        with pytest.raises(TimeoutError):

            await client._exchange(
                (request,),
                lambda tx: tx,
            )

        assert client._active_tx is None
        assert transaction_id in client._recent
        assert_collector_empty(client.collector)

    assert len(client._recent) == 50


@pytest.mark.asyncio
async def test_cancelled_exchange_removes_transaction(client):
    """Cancelling an exchange must remove its response and waiter."""

    transaction_id = 0x01003039

    async def send_partial_response(dps_id, payload):
        client.collector.process_page(
            118,
            create_page(transaction_id, total_pages=2),
        )

    client.device.set_dps.side_effect = send_partial_response

    request = create_request(transaction_id)

    task = asyncio.create_task(
        client._exchange(
            (request,),
            lambda tx: tx,
        )
    )

    try:
        async with asyncio.timeout(2):

            while transaction_id not in client.collector._waiters:
                await asyncio.sleep(0)

        assert client._active_tx == transaction_id
        assert transaction_id in client.collector._transactions

        task.cancel()

        with pytest.raises(asyncio.CancelledError):
            await task

        assert client._active_tx is None
        assert transaction_id in client._recent
        assert_collector_empty(client.collector)

    finally:
        if not task.done():
            task.cancel()

            await asyncio.gather(
                task,
                return_exceptions=True,
            )


@pytest.mark.asyncio
async def test_recent_transaction_history_is_bounded(client):
    """The history must never exceed its configured capacity."""

    for transaction_id in range(1, 10001):

        client._remember_transaction(transaction_id)

        assert len(client._recent) <= 1024
        assert transaction_id in client._recent

    assert len(client._recent) == 1024
    assert_collector_empty(client.collector)


@pytest.mark.asyncio
async def test_duplicate_transaction_ids_do_not_expand_history(client):
    """Remembering the same transaction must not consume extra space."""

    for transaction_id in range(1, 1025):
        client._remember_transaction(transaction_id)

    original_history = client._recent.copy()

    for _ in range(10):

        for transaction_id in range(1, 1025):
            client._remember_transaction(transaction_id)

    assert len(client._recent) == 1024
    assert client._recent == original_history

    client._remember_transaction(None)

    assert client._recent == original_history


@pytest.mark.asyncio
async def test_collector_can_be_reused_after_large_cleanup():
    """Clearing many transactions must leave a reusable collector."""

    collector = HeatPumpResponseCollector()

    for transaction_id in range(1, 1001):

        collector.process_page(
            118,
            create_page(transaction_id, total_pages=2),
        )

    assert len(collector._transactions) == 1000

    collector.clear()

    assert_collector_empty(collector)

    transaction_id = 1

    collector.process_page(
        118,
        create_page(transaction_id),
    )

    await collector.wait_for_responses(
        transaction_id,
        (5,),
        timeout=1,
    )

    assert collector.is_response_complete(transaction_id, 5)

    collector.remove_transaction(transaction_id)

    assert_collector_empty(collector)