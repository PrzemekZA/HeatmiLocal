"""Integration tests for concurrent own and external transactions."""

import asyncio
import base64
import struct

from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio

from custom_components.heatmi_local.heatmi.client import HeatmiClient
from custom_components.heatmi_local.heatmi.request_queue import (
    HeatmiRequestCancelledError,
    HeatmiRequestPriority as Priority,
)
from custom_components.heatmi_local.heatmi.requests import (
    HeatmiRequestBuilder as Builder,
)


OWN_TX = 0x01000001
EXTERNAL_TX = 0x02000001


def create_report(transaction_id, group_index=0, total_pages=1, page_index=0, response_type=5, dps_id=118):
    """Create a simulated DPS response page."""

    data = struct.pack(
        ">IBBBB",
        transaction_id,
        total_pages,
        page_index,
        response_type,
        group_index,
    )

    data = data.ljust(244, b"\x00")

    return {
        "dps": {
            str(dps_id): base64.b64encode(data).decode("ascii"),
        },
    }


def create_request(transaction_id):
    """Create a real parameter values request for group zero."""

    return Builder.parameter_group(0, True, transaction_id=transaction_id)


async def wait_until(predicate, timeout=2):
    """Wait for a condition."""

    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0)


async def wait_for_external_refresh(client):
    """Wait until external refresh operations finish."""

    if client._external_task is not None:
        await asyncio.wait_for(
            asyncio.shield(client._external_task),
            timeout=2,
        )

    await client.queue.wait_idle(timeout=2)


def assert_collector_empty(client):
    """Verify that no transactions or waiters remain."""

    assert client.collector._transactions == {}
    assert client.collector._waiters == {}
    assert client._active_tx is None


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
async def test_multipage_own_response_with_external_reports(client):
    """External reports must not interrupt a multipage own response."""

    calls = []

    async def read_group(index):
        calls.append(index)
        return index

    client._group = read_group

    async def send_response(dps_id, payload):
        client._on_dps(
            create_report(OWN_TX, total_pages=3, page_index=0)
        )

        client._on_dps(
            create_report(EXTERNAL_TX, group_index=1)
        )

        client._on_dps(
            create_report(OWN_TX, total_pages=3, page_index=2, dps_id=120)
        )

        client._on_dps(
            create_report(EXTERNAL_TX + 1, group_index=2)
        )

        assert not client.collector.is_response_complete(OWN_TX, 5)
        assert not client.collector.is_response_complete(EXTERNAL_TX, 5)

        client._on_dps(
            create_report(OWN_TX, total_pages=3, page_index=1, dps_id=119)
        )

    client.device.set_dps.side_effect = send_response

    request = create_request(OWN_TX)

    def decode(transaction_id):
        assert client.collector.is_response_complete(transaction_id, 5)
        return transaction_id

    result = await client.queue.execute(
        "Own transaction",
        lambda: client._exchange((request,), decode),
        Priority.MAIN_PARAMETERS,
    )

    assert result == OWN_TX

    await wait_for_external_refresh(client)

    assert sorted(calls) == [1, 2]
    assert client.queue.statistics.completed == 3
    assert not client._external
    assert_collector_empty(client)


@pytest.mark.asyncio
async def test_external_change_during_multipage_group_read(client):
    """A change during an own exchange must trigger another exchange."""

    first_page_received = asyncio.Event()

    calls = []
    decoded_values = []

    current_value = 30

    async def read_group(index):
        transaction_id = OWN_TX + len(calls)
        value = current_value

        calls.append((index, transaction_id, value))

        request = create_request(transaction_id)

        def decode(tx):
            assert client.collector.is_response_complete(tx, 5)
            decoded_values.append(value)
            return value

        return await client._exchange((request,), decode)

    async def send_response(dps_id, payload):
        transaction_id = client._active_tx

        if transaction_id == OWN_TX:
            client._on_dps(
                create_report(transaction_id, total_pages=2, page_index=0)
            )

            first_page_received.set()

        else:
            client._on_dps(create_report(transaction_id))

    client._group = read_group
    client.device.set_dps.side_effect = send_response

    original = asyncio.create_task(
        client.read_parameter_group(0, Priority.MAIN_PARAMETERS)
    )

    try:
        await asyncio.wait_for(first_page_received.wait(), timeout=2)

        await wait_until(
            lambda: OWN_TX in client.collector._waiters
        )

        current_value = 35

        client._on_dps(
            create_report(EXTERNAL_TX, group_index=0)
        )

        await wait_until(
            lambda: client.queue.pending_count == 1
        )

        assert client._active_tx == OWN_TX
        assert not client.collector.is_response_complete(OWN_TX, 5)

        client._on_dps(
            create_report(OWN_TX, total_pages=2, page_index=1, dps_id=119)
        )

        assert await original == 30

        await wait_for_external_refresh(client)

        assert calls == [
            (0, OWN_TX, 30),
            (0, OWN_TX + 1, 35),
        ]

        assert decoded_values == [30, 35]
        assert client.device.set_dps.await_count == 2
        assert client.queue.statistics.completed == 2
        assert_collector_empty(client)

    finally:
        if not original.done():
            original.cancel()

        await asyncio.gather(original, return_exceptions=True)


@pytest.mark.asyncio
async def test_external_reports_while_waiting_for_missing_page(client):
    """External reports must not complete an incomplete own response."""

    first_page_received = asyncio.Event()

    calls = []

    async def read_group(index):
        calls.append(index)
        return index

    client._group = read_group

    async def send_response(dps_id, payload):
        client._on_dps(
            create_report(OWN_TX, total_pages=2, page_index=0)
        )

        first_page_received.set()

    client.device.set_dps.side_effect = send_response

    request = create_request(OWN_TX)

    own = asyncio.create_task(
        client.queue.execute(
            "Own transaction",
            lambda: client._exchange((request,), lambda tx: tx),
            Priority.MAIN_PARAMETERS,
        )
    )

    try:
        await asyncio.wait_for(first_page_received.wait(), timeout=2)

        await wait_until(
            lambda: OWN_TX in client.collector._waiters
        )

        for offset in range(30):
            client._on_dps(
                create_report(
                    EXTERNAL_TX + offset,
                    group_index=offset % 3,
                    total_pages=2,
                    page_index=1,
                    dps_id=119,
                )
            )

        await wait_until(
            lambda: client.queue.pending_count == 1
        )

        assert not own.done()
        assert client._active_tx == OWN_TX
        assert not client.collector.is_response_complete(OWN_TX, 5)

        assert set(client.collector._transactions) == {OWN_TX}
        assert calls == []

        client._on_dps(
            create_report(OWN_TX, total_pages=2, page_index=1, dps_id=119)
        )

        assert await own == OWN_TX

        await wait_for_external_refresh(client)

        assert sorted(calls) == [0, 1, 2]
        assert len(calls) == 3
        assert client.queue.statistics.completed == 4
        assert_collector_empty(client)

    finally:
        if not own.done():
            own.cancel()

        await asyncio.gather(own, return_exceptions=True)


@pytest.mark.asyncio
async def test_late_own_response_during_next_transaction(client):
    """Late responses must not contaminate the next transaction."""

    calls = []

    async def read_group(index):
        calls.append(index)
        return index

    client._group = read_group

    async def send_response(dps_id, payload):
        transaction_id = client._active_tx

        if transaction_id == OWN_TX:
            client._on_dps(create_report(OWN_TX))

        else:
            client._on_dps(
                create_report(transaction_id, total_pages=2, page_index=0)
            )

            client._on_dps(
                create_report(OWN_TX, group_index=2)
            )

            assert not client.collector.is_response_complete(OWN_TX, 5)
            assert not client.collector.is_response_complete(transaction_id, 5)
            assert not client._external

            client._on_dps(
                create_report(EXTERNAL_TX, group_index=1)
            )

            client._on_dps(
                create_report(transaction_id, total_pages=2, page_index=1, dps_id=119)
            )

    client.device.set_dps.side_effect = send_response

    for transaction_id in (OWN_TX, OWN_TX + 1):
        request = create_request(transaction_id)

        def decode(tx):
            assert client.collector.is_response_complete(tx, 5)
            return tx

        result = await client.queue.execute(
            "Own transaction",
            lambda: client._exchange((request,), decode),
            Priority.MAIN_PARAMETERS,
        )

        assert result == transaction_id
        assert transaction_id in client._recent

    await wait_for_external_refresh(client)

    assert calls == [1]
    assert client.queue.statistics.completed == 3
    assert_collector_empty(client)


@pytest.mark.asyncio
async def test_duplicate_own_pages_with_external_reports(client):
    """Duplicate own pages must not interfere with external refreshes."""

    calls = []
    received_pages = []

    client.collector.add_page_callback(received_pages.append)

    async def read_group(index):
        calls.append(index)
        return index

    client._group = read_group

    async def send_response(dps_id, payload):
        first_page = create_report(
            OWN_TX, total_pages=2, page_index=0
        )

        client._on_dps(first_page)

        for _ in range(10):
            client._on_dps(first_page)

            client._on_dps(
                create_report(EXTERNAL_TX, group_index=1)
            )

        assert len(received_pages) == 1
        assert not client.collector.is_response_complete(OWN_TX, 5)

        client._on_dps(
            create_report(OWN_TX, total_pages=2, page_index=1, dps_id=119)
        )

    client.device.set_dps.side_effect = send_response

    request = create_request(OWN_TX)

    def decode(tx):
        assert client.collector.is_response_complete(tx, 5)
        return tx

    result = await client.queue.execute(
        "Own transaction",
        lambda: client._exchange((request,), decode),
        Priority.MAIN_PARAMETERS,
    )

    assert result == OWN_TX

    await wait_for_external_refresh(client)

    assert len(received_pages) == 2
    assert calls == [1]
    assert client.queue.statistics.completed == 2
    assert_collector_empty(client)


@pytest.mark.asyncio
async def test_cancelled_transaction_does_not_contaminate_next_exchange(client):
    """A cancelled exchange must not leave pages for the next exchange."""

    first_page_received = asyncio.Event()

    calls = []

    async def read_group(index):
        calls.append(index)
        return index

    client._group = read_group

    async def send_response(dps_id, payload):
        transaction_id = client._active_tx

        if transaction_id == OWN_TX:
            client._on_dps(
                create_report(transaction_id, total_pages=2, page_index=0)
            )

            first_page_received.set()

        else:
            client._on_dps(
                create_report(OWN_TX, total_pages=2, page_index=1)
            )

            assert OWN_TX not in client.collector._transactions

            client._on_dps(create_report(transaction_id))

    client.device.set_dps.side_effect = send_response

    request = create_request(OWN_TX)

    own = asyncio.create_task(
        client._exchange((request,), lambda tx: tx)
    )

    try:
        await asyncio.wait_for(first_page_received.wait(), timeout=2)

        await wait_until(
            lambda: OWN_TX in client.collector._waiters
        )

        own.cancel()

        with pytest.raises(asyncio.CancelledError):
            await own

        assert OWN_TX in client._recent
        assert_collector_empty(client)

        next_request = create_request(OWN_TX + 1)

        result = await client.queue.execute(
            "Next transaction",
            lambda: client._exchange((next_request,), lambda tx: tx),
            Priority.MAIN_PARAMETERS,
        )

        assert result == OWN_TX + 1

        await client.queue.wait_idle(timeout=2)

        assert calls == []
        assert not client._external
        assert client.queue.is_running
        assert_collector_empty(client)

    finally:
        if not own.done():
            own.cancel()

        await asyncio.gather(own, return_exceptions=True)


@pytest.mark.asyncio
async def test_queue_stop_cleans_active_exchange_and_external_refresh(client):
    """Stopping the queue must clean active and pending operations."""

    first_page_received = asyncio.Event()

    calls = []

    async def read_group(index):
        calls.append(index)
        return index

    client._group = read_group

    async def send_response(dps_id, payload):
        client._on_dps(
            create_report(OWN_TX, total_pages=2, page_index=0)
        )

        first_page_received.set()

    client.device.set_dps.side_effect = send_response

    request = create_request(OWN_TX)

    own = client.queue.submit(
        "Own transaction",
        lambda: client._exchange((request,), lambda tx: tx),
        Priority.MAIN_PARAMETERS,
    )

    await asyncio.wait_for(first_page_received.wait(), timeout=2)

    await wait_until(
        lambda: OWN_TX in client.collector._waiters
    )

    client._on_dps(
        create_report(EXTERNAL_TX, group_index=1)
    )

    await wait_until(
        lambda: client.queue.pending_count == 1
    )

    await asyncio.wait_for(client.queue.stop(), timeout=2)

    with pytest.raises(HeatmiRequestCancelledError):
        await own

    await wait_for_external_refresh(client)

    assert calls == []
    assert client.queue.statistics.cancelled == 2
    assert client.queue.pending_count == 0
    assert not client.queue.is_running
    assert client.queue.is_idle
    assert not client._external
    assert OWN_TX in client._recent
    assert_collector_empty(client)