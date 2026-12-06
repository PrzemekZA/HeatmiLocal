"""Tests for collision-safe transaction ID generation."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio

from custom_components.heatmi_local.heatmi.client import HeatmiClient
from custom_components.heatmi_local.heatmi.requests import (
    HeatmiRequestBuilder as Builder,
)


CONFIG_TX = 0x01000001
STATUS_TX = 0x02000001

CONFIG_TYPE = Builder.TRANSACTION_CONFIGURATION
STATUS_TYPE = Builder.TRANSACTION_STATUS


@pytest_asyncio.fixture
async def client():
    device = MagicMock()

    client = HeatmiClient(device, AsyncMock(), AsyncMock())

    try:
        yield client

    finally:
        await client.queue.stop()
        client.collector.clear()


@pytest.mark.asyncio
async def test_generate_configuration_transaction_id(client):
    with patch.object(Builder, "create_transaction_id", return_value=CONFIG_TX) as generator:

        result = client._create_transaction_id(CONFIG_TYPE)

        assert result == CONFIG_TX

        generator.assert_called_once_with(CONFIG_TYPE)


@pytest.mark.asyncio
async def test_generate_status_transaction_id(client):
    with patch.object(Builder, "create_transaction_id", return_value=STATUS_TX) as generator:

        result = client._create_transaction_id(STATUS_TYPE)

        assert result == STATUS_TX

        generator.assert_called_once_with(STATUS_TYPE)


@pytest.mark.asyncio
async def test_generator_rejects_recent_transaction(client):
    client._remember_transaction(CONFIG_TX)

    with patch.object(Builder, "create_transaction_id", side_effect=[CONFIG_TX, CONFIG_TX + 1]) as generator:

        result = client._create_transaction_id(CONFIG_TYPE)

        assert result == CONFIG_TX + 1
        assert generator.call_count == 2


@pytest.mark.asyncio
async def test_generator_rejects_multiple_recent_transactions(client):
    for offset in range(10):
        client._remember_transaction(CONFIG_TX + offset)

    generated_ids = [
        CONFIG_TX + offset
        for offset in range(11)
    ]

    with patch.object(Builder, "create_transaction_id", side_effect=generated_ids) as generator:

        result = client._create_transaction_id(CONFIG_TYPE)

        assert result == CONFIG_TX + 10
        assert generator.call_count == 11


@pytest.mark.asyncio
async def test_generator_rejects_active_transaction(client):
    client._active_tx = CONFIG_TX

    with patch.object(Builder, "create_transaction_id", side_effect=[CONFIG_TX, CONFIG_TX + 1]) as generator:

        result = client._create_transaction_id(CONFIG_TYPE)

        assert result == CONFIG_TX + 1
        assert generator.call_count == 2


@pytest.mark.asyncio
async def test_generator_rejects_active_and_recent_transactions(client):
    client._active_tx = CONFIG_TX

    client._remember_transaction(CONFIG_TX + 1)
    client._remember_transaction(CONFIG_TX + 2)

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
async def test_generator_accepts_last_allowed_attempt(client):
    client._remember_transaction(CONFIG_TX)

    generated_ids = [CONFIG_TX] * 31 + [CONFIG_TX + 1]

    with patch.object(Builder, "create_transaction_id", side_effect=generated_ids) as generator:

        result = client._create_transaction_id(CONFIG_TYPE)

        assert result == CONFIG_TX + 1
        assert generator.call_count == 32


@pytest.mark.asyncio
async def test_generator_stops_after_maximum_attempts(client):
    client._remember_transaction(CONFIG_TX)

    with patch.object(Builder, "create_transaction_id", return_value=CONFIG_TX) as generator:

        with pytest.raises(RuntimeError, match="Unable to generate a unique transaction ID"):

            client._create_transaction_id(CONFIG_TYPE)

        assert generator.call_count == 32


@pytest.mark.asyncio
async def test_generator_does_not_modify_transaction_history(client):
    client._remember_transaction(CONFIG_TX)
    client._remember_transaction(CONFIG_TX + 1)

    original_history = client._recent.copy()

    with patch.object(Builder, "create_transaction_id", side_effect=[CONFIG_TX, CONFIG_TX + 1, CONFIG_TX + 2]):

        result = client._create_transaction_id(CONFIG_TYPE)

    assert result == CONFIG_TX + 2
    assert client._recent == original_history
    assert result not in client._recent


@pytest.mark.asyncio
async def test_generator_failure_does_not_modify_transaction_history(client):
    client._remember_transaction(CONFIG_TX)

    original_history = client._recent.copy()

    with patch.object(Builder, "create_transaction_id", return_value=CONFIG_TX):

        with pytest.raises(RuntimeError):

            client._create_transaction_id(CONFIG_TYPE)

    assert client._recent == original_history


@pytest.mark.asyncio
async def test_generator_does_not_modify_active_transaction(client):
    client._active_tx = CONFIG_TX

    with patch.object(Builder, "create_transaction_id", return_value=CONFIG_TX + 1):

        result = client._create_transaction_id(CONFIG_TYPE)

    assert result == CONFIG_TX + 1
    assert client._active_tx == CONFIG_TX


@pytest.mark.asyncio
async def test_generator_accepts_evicted_transaction(client):
    client._remember_transaction(CONFIG_TX)

    for offset in range(1, 1025):
        client._remember_transaction(CONFIG_TX + offset)

    assert CONFIG_TX not in client._recent
    assert len(client._recent) == 1024

    with patch.object(Builder, "create_transaction_id", return_value=CONFIG_TX) as generator:

        result = client._create_transaction_id(CONFIG_TYPE)

        assert result == CONFIG_TX

        generator.assert_called_once_with(CONFIG_TYPE)


@pytest.mark.asyncio
async def test_generator_distinguishes_transaction_prefixes(client):
    client._remember_transaction(CONFIG_TX)

    with patch.object(Builder, "create_transaction_id", return_value=STATUS_TX) as generator:

        result = client._create_transaction_id(STATUS_TYPE)

        assert result == STATUS_TX

        generator.assert_called_once_with(STATUS_TYPE)


@pytest.mark.asyncio
async def test_generator_rejects_invalid_transaction_type(client):
    with pytest.raises(ValueError, match="Unsupported transaction type"):

        client._create_transaction_id(0x03)


@pytest.mark.asyncio
async def test_generator_propagates_random_generation_error(client):
    original_history = client._recent.copy()

    with patch.object(Builder, "create_transaction_id", side_effect=OSError("Random generator failure")) as generator:

        with pytest.raises(OSError, match="Random generator failure"):

            client._create_transaction_id(CONFIG_TYPE)

        generator.assert_called_once_with(CONFIG_TYPE)

    assert client._recent == original_history


@pytest.mark.asyncio
@pytest.mark.parametrize("transaction_type", [CONFIG_TYPE, STATUS_TYPE])
async def test_generator_preserves_real_protocol_prefix(client, transaction_type):
    for _ in range(100):

        transaction_id = client._create_transaction_id(transaction_type)

        assert 0 <= transaction_id <= 0xFFFFFFFF
        assert transaction_id >> 24 == transaction_type
        assert transaction_id not in client._recent

        client._remember_transaction(transaction_id)

    assert len(client._recent) == 100