"""Tests for bounded FIFO transaction history."""

import asyncio
import base64
import struct

from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio

from custom_components.heatmi_local.heatmi.client import HeatmiClient


HISTORY_LIMIT = 1024
FIRST_TX = 0x01000000


def create_report(transaction_id, group_index=0):
    """Create a simulated parameter group report."""

    data = struct.pack(
        ">IBBBB",
        transaction_id,
        1,
        0,
        5,
        group_index,
    )

    return {
        "dps": {
            "118": base64.b64encode(
                data.ljust(244, b"\x00")
            ).decode("ascii"),
        },
    }


@pytest_asyncio.fixture
async def client():
    device = MagicMock()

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


def fill_history(client):
    """Fill the transaction history to its capacity."""

    for offset in range(HISTORY_LIMIT):
        client._remember_transaction(FIRST_TX + offset)


@pytest.mark.asyncio
async def test_history_stores_transaction(client):
    client._remember_transaction(FIRST_TX)

    assert FIRST_TX in client._recent
    assert len(client._recent) == 1


@pytest.mark.asyncio
async def test_history_ignores_none(client):
    client._remember_transaction(None)

    assert len(client._recent) == 0


@pytest.mark.asyncio
async def test_history_ignores_duplicate_transaction(client):
    for _ in range(100):
        client._remember_transaction(FIRST_TX)

    assert len(client._recent) == 1
    assert FIRST_TX in client._recent


@pytest.mark.asyncio
async def test_history_preserves_insertion_order(client):
    transactions = [
        FIRST_TX + 500,
        FIRST_TX + 10,
        FIRST_TX + 900,
        FIRST_TX + 20,
    ]

    for transaction_id in transactions:
        client._remember_transaction(transaction_id)

    assert list(client._recent) == transactions


@pytest.mark.asyncio
async def test_history_accepts_exact_capacity(client):
    fill_history(client)

    assert len(client._recent) == HISTORY_LIMIT

    assert set(client._recent) == set(
        range(FIRST_TX, FIRST_TX + HISTORY_LIMIT)
    )


@pytest.mark.asyncio
async def test_history_evicts_oldest_transaction(client):
    fill_history(client)

    new_transaction = FIRST_TX + HISTORY_LIMIT

    client._remember_transaction(new_transaction)

    assert len(client._recent) == HISTORY_LIMIT
    assert FIRST_TX not in client._recent
    assert new_transaction in client._recent

    assert set(client._recent) == set(
        range(FIRST_TX + 1, new_transaction + 1)
    )


@pytest.mark.asyncio
async def test_history_retains_latest_transactions(client):
    transaction_count = 5000

    for offset in range(transaction_count):
        client._remember_transaction(FIRST_TX + offset)

        assert len(client._recent) <= HISTORY_LIMIT

    expected = list(
        range(
            FIRST_TX + transaction_count - HISTORY_LIMIT,
            FIRST_TX + transaction_count,
        )
    )

    assert list(client._recent) == expected


@pytest.mark.asyncio
async def test_duplicate_does_not_change_history_order(client):
    transactions = [
        FIRST_TX + 500,
        FIRST_TX + 10,
        FIRST_TX + 900,
        FIRST_TX + 20,
    ]

    for transaction_id in transactions:
        client._remember_transaction(transaction_id)

    client._remember_transaction(transactions[0])
    client._remember_transaction(transactions[2])

    assert list(client._recent) == transactions


@pytest.mark.asyncio
async def test_duplicate_does_not_evict_transaction(client):
    fill_history(client)

    original_history = list(client._recent)

    client._remember_transaction(FIRST_TX)

    assert len(client._recent) == HISTORY_LIMIT
    assert list(client._recent) == original_history


@pytest.mark.asyncio
async def test_duplicate_oldest_transaction_is_still_evicted(client):
    fill_history(client)

    client._remember_transaction(FIRST_TX)

    client._remember_transaction(
        FIRST_TX + HISTORY_LIMIT
    )

    assert FIRST_TX not in client._recent
    assert FIRST_TX + 1 in client._recent


@pytest.mark.asyncio
async def test_evicted_transaction_can_be_remembered_again(client):
    fill_history(client)

    client._remember_transaction(
        FIRST_TX + HISTORY_LIMIT
    )

    assert FIRST_TX not in client._recent

    client._remember_transaction(FIRST_TX)

    assert len(client._recent) == HISTORY_LIMIT
    assert FIRST_TX in client._recent
    assert FIRST_TX + 1 not in client._recent
    assert list(client._recent)[-1] == FIRST_TX


@pytest.mark.asyncio
async def test_history_can_be_cleared_and_reused(client):
    fill_history(client)

    client._recent.clear()

    assert len(client._recent) == 0

    transactions = [
        FIRST_TX + 300,
        FIRST_TX + 100,
        FIRST_TX + 200,
    ]

    for transaction_id in transactions:
        client._remember_transaction(transaction_id)

    assert list(client._recent) == transactions


@pytest.mark.asyncio
async def test_late_recent_response_is_ignored(client):
    client._group = AsyncMock()

    transaction_count = 5000

    for offset in range(transaction_count):
        client._remember_transaction(FIRST_TX + offset)

    recent_transactions = range(
        FIRST_TX + transaction_count - HISTORY_LIMIT,
        FIRST_TX + transaction_count,
    )

    for transaction_id in recent_transactions:
        client._on_dps(create_report(transaction_id))

    await asyncio.sleep(0)

    assert client._external_task is None
    assert not client._external
    assert client.queue.is_idle

    client._group.assert_not_awaited()


@pytest.mark.asyncio
async def test_unknown_external_transaction_still_triggers_refresh(client):
    client._group = AsyncMock(return_value=35)

    fill_history(client)

    external_transaction = FIRST_TX + 10000

    client._on_dps(
        create_report(external_transaction, group_index=1)
    )

    assert client._external_task is not None

    await asyncio.wait_for(client._external_task, timeout=2)
    await client.queue.wait_idle(timeout=2)

    client._group.assert_awaited_once_with(1)

    assert not client._external
    assert external_transaction not in client._recent
    assert len(client._recent) == HISTORY_LIMIT


@pytest.mark.asyncio
async def test_eviction_follows_age_not_numeric_value(client):
    transactions = [
        FIRST_TX + HISTORY_LIMIT - offset
        for offset in range(HISTORY_LIMIT)
    ]

    for transaction_id in transactions:
        client._remember_transaction(transaction_id)

    oldest_transaction = transactions[0]
    newest_transaction = FIRST_TX + 10000

    client._remember_transaction(newest_transaction)

    assert oldest_transaction not in client._recent

    assert list(client._recent) == (
        transactions[1:] + [newest_transaction]
    )