"""Tests for external transaction history and collision prevention."""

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


HISTORY_LIMIT = 1024

CONFIG_TYPE = Builder.TRANSACTION_CONFIGURATION
STATUS_TYPE = Builder.TRANSACTION_STATUS

CONFIG_TX = 0x01000001
STATUS_TX = 0x02000001


def create_report(transaction_id, response_type=5, group_index=0):
    data = struct.pack(">IBBBB", transaction_id, 1, 0, response_type, group_index)

    return {
        "dps": {
            "118": base64.b64encode(data.ljust(244, b"\x00")).decode("ascii")
        }
    }


@pytest_asyncio.fixture
async def client():
    device = MagicMock()
    device.set_dps = AsyncMock()

    client = HeatmiClient(device, AsyncMock(), AsyncMock())
    client.resolver = MagicMock()

    client.resolver.dictionary.has_parameter_group.side_effect = lambda index: index in (0, 1, 2)

    session = client.state.start_session()
    client.state.set_ready(session)

    client._group = AsyncMock(return_value=35)

    await client.queue.start()

    try:
        yield client

    finally:
        if client._external_task is not None:
            client._external_task.cancel()
            await asyncio.gather(client._external_task, return_exceptions=True)

        await client.queue.stop()
        client.collector.clear()


async def wait_for_external_refresh(client):
    if client._external_task is not None:
        await asyncio.wait_for(client._external_task, timeout=2)

    await asyncio.wait_for(client.queue.wait_idle(), timeout=2)


@pytest.mark.asyncio
async def test_external_history_is_initially_empty(client):
    assert len(client._recent_external) == 0


@pytest.mark.asyncio
async def test_external_history_stores_transaction(client):
    client._remember_external_transaction(CONFIG_TX)

    assert CONFIG_TX in client._recent_external
    assert len(client._recent_external) == 1


@pytest.mark.asyncio
async def test_external_history_ignores_none(client):
    client._remember_external_transaction(None)

    assert len(client._recent_external) == 0


@pytest.mark.asyncio
async def test_external_history_ignores_duplicate(client):
    for _ in range(100):
        client._remember_external_transaction(CONFIG_TX)

    assert len(client._recent_external) == 1


@pytest.mark.asyncio
async def test_external_history_preserves_insertion_order(client):
    transactions = [
        CONFIG_TX + 500,
        CONFIG_TX + 10,
        CONFIG_TX + 900,
        CONFIG_TX + 20,
    ]

    for transaction_id in transactions:
        client._remember_external_transaction(transaction_id)

    assert list(client._recent_external) == transactions


@pytest.mark.asyncio
async def test_external_history_has_bounded_capacity(client):
    for offset in range(5000):
        client._remember_external_transaction(CONFIG_TX + offset)

        assert len(client._recent_external) <= HISTORY_LIMIT

    expected = list(range(CONFIG_TX + 5000 - HISTORY_LIMIT, CONFIG_TX + 5000))

    assert list(client._recent_external) == expected


@pytest.mark.asyncio
async def test_external_history_evicts_oldest_transaction(client):
    transactions = [
        CONFIG_TX + HISTORY_LIMIT - offset
        for offset in range(HISTORY_LIMIT)
    ]

    for transaction_id in transactions:
        client._remember_external_transaction(transaction_id)

    newest_transaction = CONFIG_TX + 10000

    client._remember_external_transaction(newest_transaction)

    assert transactions[0] not in client._recent_external
    assert list(client._recent_external) == transactions[1:] + [newest_transaction]


@pytest.mark.asyncio
async def test_external_duplicate_does_not_change_history_order(client):
    transactions = [
        CONFIG_TX + 300,
        CONFIG_TX + 100,
        CONFIG_TX + 200,
    ]

    for transaction_id in transactions:
        client._remember_external_transaction(transaction_id)

    client._remember_external_transaction(transactions[0])
    client._remember_external_transaction(transactions[1])

    assert list(client._recent_external) == transactions


@pytest.mark.asyncio
async def test_external_and_own_histories_are_independent(client):
    client._remember_transaction(CONFIG_TX)
    client._remember_external_transaction(CONFIG_TX + 1)

    assert CONFIG_TX in client._recent
    assert CONFIG_TX not in client._recent_external

    assert CONFIG_TX + 1 in client._recent_external
    assert CONFIG_TX + 1 not in client._recent


@pytest.mark.asyncio
async def test_external_history_can_be_cleared_and_reused(client):
    client._remember_transaction(CONFIG_TX)
    client._remember_external_transaction(CONFIG_TX + 1)

    client._recent_external.clear()

    assert len(client._recent_external) == 0
    assert CONFIG_TX in client._recent

    client._remember_external_transaction(CONFIG_TX + 2)

    assert list(client._recent_external) == [CONFIG_TX + 2]


@pytest.mark.asyncio
async def test_generator_rejects_external_transaction(client):
    client._remember_external_transaction(CONFIG_TX)

    with patch.object(Builder, "create_transaction_id", side_effect=[CONFIG_TX, CONFIG_TX + 1]) as generator:
        result = client._create_transaction_id(CONFIG_TYPE)

    assert result == CONFIG_TX + 1
    assert generator.call_count == 2


@pytest.mark.asyncio
async def test_generator_rejects_own_active_and_external_transactions(client):
    client._active_tx = CONFIG_TX

    client._remember_transaction(CONFIG_TX + 1)
    client._remember_external_transaction(CONFIG_TX + 2)

    generated_ids = [
        CONFIG_TX,
        CONFIG_TX + 1,
        CONFIG_TX + 2,
        CONFIG_TX + 3,
    ]

    with patch.object(Builder, "create_transaction_id", side_effect=generated_ids) as generator:
        result = client._create_transaction_id(CONFIG_TYPE)

    assert result == CONFIG_TX + 3
    assert generator.call_count == 4


@pytest.mark.asyncio
async def test_generator_stops_after_external_collisions(client):
    client._remember_external_transaction(CONFIG_TX)

    with patch.object(Builder, "create_transaction_id", return_value=CONFIG_TX) as generator:
        with pytest.raises(RuntimeError, match="Unable to generate a unique transaction ID"):
            client._create_transaction_id(CONFIG_TYPE)

    assert generator.call_count == 32


@pytest.mark.asyncio
async def test_generator_does_not_modify_external_history(client):
    client._remember_external_transaction(CONFIG_TX)

    original_history = client._recent_external.copy()

    with patch.object(Builder, "create_transaction_id", side_effect=[CONFIG_TX, CONFIG_TX + 1]):
        result = client._create_transaction_id(CONFIG_TYPE)

    assert result == CONFIG_TX + 1
    assert client._recent_external == original_history


@pytest.mark.asyncio
async def test_generator_accepts_evicted_external_transaction(client):
    for offset in range(HISTORY_LIMIT + 1):
        client._remember_external_transaction(CONFIG_TX + offset)

    assert CONFIG_TX not in client._recent_external

    with patch.object(Builder, "create_transaction_id", return_value=CONFIG_TX) as generator:
        result = client._create_transaction_id(CONFIG_TYPE)

    assert result == CONFIG_TX
    generator.assert_called_once_with(CONFIG_TYPE)


@pytest.mark.asyncio
async def test_external_parameter_report_is_remembered(client):
    client._on_dps(create_report(CONFIG_TX, response_type=5, group_index=1))

    await wait_for_external_refresh(client)

    assert CONFIG_TX in client._recent_external
    assert CONFIG_TX not in client._recent

    client._group.assert_awaited_once_with(1)


@pytest.mark.asyncio
@pytest.mark.parametrize("response_type", [1, 2, 3, 4])
async def test_external_non_parameter_report_is_remembered(client, response_type):
    client._on_dps(create_report(STATUS_TX, response_type=response_type))

    assert STATUS_TX in client._recent_external
    assert STATUS_TX not in client._recent

    assert client._external_task is None

    client._group.assert_not_awaited()


@pytest.mark.asyncio
async def test_repeated_external_report_still_triggers_refresh(client):
    report = create_report(CONFIG_TX, response_type=5, group_index=1)

    client._on_dps(report)

    await wait_for_external_refresh(client)

    assert CONFIG_TX in client._recent_external
    assert client._group.await_count == 1

    client._on_dps(report)

    await wait_for_external_refresh(client)

    assert client._group.await_count == 2
    assert len(client._recent_external) == 1


@pytest.mark.asyncio
async def test_active_own_transaction_is_not_remembered_as_external(client):
    client._active_tx = CONFIG_TX
    client._active_response_types = frozenset((5,))
    client._active_group_index = 0

    with patch.object(client.collector, "process_page") as collector:
        client._on_dps(create_report(CONFIG_TX))

        collector.assert_called_once()

    assert CONFIG_TX not in client._recent_external
    assert client._external_task is None


@pytest.mark.asyncio
async def test_recent_own_transaction_is_not_remembered_as_external(client):
    client._remember_transaction(CONFIG_TX)

    client._on_dps(create_report(CONFIG_TX))

    assert CONFIG_TX not in client._recent_external
    assert client._external_task is None

    client._group.assert_not_awaited()


@pytest.mark.asyncio
async def test_invalid_base64_is_not_remembered(client):
    client._on_dps({"dps": {"118": "!!!INVALID!!!"}})

    assert len(client._recent_external) == 0


@pytest.mark.asyncio
async def test_invalid_page_count_is_not_remembered(client):
    data = struct.pack(">IBBBB", CONFIG_TX, 0, 0, 5, 0)

    report = {
        "dps": {
            "118": base64.b64encode(data.ljust(244, b"\x00")).decode("ascii")
        }
    }

    client._on_dps(report)

    assert len(client._recent_external) == 0


@pytest.mark.asyncio
async def test_invalid_page_index_is_not_remembered(client):
    data = struct.pack(">IBBBB", CONFIG_TX, 1, 1, 5, 0)

    report = {
        "dps": {
            "118": base64.b64encode(data.ljust(244, b"\x00")).decode("ascii")
        }
    }

    client._on_dps(report)

    assert len(client._recent_external) == 0


@pytest.mark.asyncio
async def test_short_page_is_not_remembered(client):
    data = CONFIG_TX.to_bytes(4, "big")

    report = {
        "dps": {
            "118": base64.b64encode(data).decode("ascii")
        }
    }

    client._on_dps(report)

    assert len(client._recent_external) == 0


@pytest.mark.asyncio
async def test_non_transaction_dps_is_not_remembered(client):
    report = create_report(CONFIG_TX)

    report["dps"]["117"] = report["dps"].pop("118")

    client._on_dps(report)

    assert len(client._recent_external) == 0


@pytest.mark.asyncio
async def test_external_report_after_connection_loss_is_not_remembered(client):
    client._lost.set()

    client._on_dps(create_report(CONFIG_TX))

    assert len(client._recent_external) == 0
    assert client._external_task is None