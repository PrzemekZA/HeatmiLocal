"""Integration tests for collision-safe transaction ID generation."""

import base64
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio

from custom_components.heatmi_local.heatmi.client import HeatmiClient
from custom_components.heatmi_local.heatmi.requests import (
    HeatmiRequestBuilder as Builder,
)


CONFIG_TYPE = Builder.TRANSACTION_CONFIGURATION
STATUS_TYPE = Builder.TRANSACTION_STATUS

CONFIG_TX = 0x01000001
STATUS_TX = 0x02000001


class ExchangeCaptured(Exception):
    """Stop an operation after its request has been built."""


@pytest_asyncio.fixture
async def client():
    device = MagicMock()
    device.set_dps = AsyncMock()

    client = HeatmiClient(device, AsyncMock(), AsyncMock())
    client.resolver = MagicMock()

    session = client.state.start_session()
    client.state.set_ready(session)

    try:
        yield client

    finally:
        await client.queue.stop()
        client.collector.clear()


async def execute_operation(client, operation):
    if operation == "definitions":
        await client._definitions()

    elif operation == "group_full":
        await client._group(0, force_full=True)

    elif operation == "group_values":
        client.resolver.dictionary.clone.return_value.has_parameter_group.return_value = True
        await client._group(0)

    elif operation == "system":
        await client._system()

    elif operation == "module":
        await client._module()

    else:
        raise AssertionError(f"Unknown operation: {operation}")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("operation", "transaction_type", "collision", "request_count"),
    [
        ("definitions", CONFIG_TYPE, CONFIG_TX, 2),
        ("group_full", CONFIG_TYPE, CONFIG_TX, 1),
        ("group_values", CONFIG_TYPE, CONFIG_TX, 1),
        ("system", STATUS_TYPE, STATUS_TX, 1),
        ("module", STATUS_TYPE, STATUS_TX, 1),
    ],
)
async def test_read_operation_uses_collision_safe_transaction_id(
    client, operation, transaction_type, collision, request_count
):
    client._remember_transaction(collision)

    expected_transaction = collision + 1

    with (
        patch.object(
            Builder,
            "create_transaction_id",
            side_effect=[collision, expected_transaction],
        ) as generator,
        patch.object(
            client,
            "_exchange",
            new_callable=AsyncMock,
            side_effect=ExchangeCaptured,
        ) as exchange,
    ):
        with pytest.raises(ExchangeCaptured):
            await execute_operation(client, operation)

        assert generator.call_count == 2

        for call in generator.call_args_list:
            assert call.args == (transaction_type,)

        exchange.assert_awaited_once()

        requests = exchange.await_args.args[0]

        assert len(requests) == request_count

        for request in requests:
            assert request.transaction_id == expected_transaction
            assert int.from_bytes(request.data[:4], "big") == expected_transaction
            assert request.transaction_id >> 24 == transaction_type

    client.device.set_dps.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("operation", "transaction_type", "collision"),
    [
        ("definitions", CONFIG_TYPE, CONFIG_TX),
        ("group_full", CONFIG_TYPE, CONFIG_TX),
        ("group_values", CONFIG_TYPE, CONFIG_TX),
        ("system", STATUS_TYPE, STATUS_TX),
        ("module", STATUS_TYPE, STATUS_TX),
    ],
)
async def test_read_operation_does_not_send_after_generator_failure(
    client, operation, transaction_type, collision
):
    client._remember_transaction(collision)

    original_history = client._recent.copy()

    with (
        patch.object(
            Builder,
            "create_transaction_id",
            return_value=collision,
        ) as generator,
        patch.object(
            client,
            "_exchange",
            new_callable=AsyncMock,
        ) as exchange,
    ):
        with pytest.raises(RuntimeError, match="Unable to generate a unique transaction ID"):
            await execute_operation(client, operation)

        assert generator.call_count == 32

        for call in generator.call_args_list:
            assert call.args == (transaction_type,)

        exchange.assert_not_awaited()

    client.device.set_dps.assert_not_awaited()

    assert client._recent == original_history
    assert client._active_tx is None


@pytest.mark.asyncio
async def test_configuration_requests_share_safe_transaction_id(client):
    client._remember_transaction(CONFIG_TX)

    expected_transaction = CONFIG_TX + 1

    with (
        patch.object(
            Builder,
            "create_transaction_id",
            side_effect=[CONFIG_TX, expected_transaction],
        ) as generator,
        patch.object(
            client,
            "_exchange",
            new_callable=AsyncMock,
            side_effect=ExchangeCaptured,
        ) as exchange,
    ):
        with pytest.raises(ExchangeCaptured):
            await client._definitions()

        requests = exchange.await_args.args[0]

        assert len(requests) == 2
        assert generator.call_count == 2

        first_request, second_request = requests

        assert first_request.transaction_id == expected_transaction
        assert second_request.transaction_id == expected_transaction

        assert first_request.data[:4] == second_request.data[:4]

        first_payload = base64.b64decode(first_request.payload)
        second_payload = base64.b64decode(second_request.payload)

        assert first_payload[:4] == second_payload[:4]
        assert int.from_bytes(first_payload[:4], "big") == expected_transaction


@pytest.mark.asyncio
async def test_parameter_write_uses_collision_safe_transaction_id(client):
    parameter_id = 0x01B5
    session_id = client.state.session_id

    client._remember_transaction(CONFIG_TX)

    expected_transaction = CONFIG_TX + 1

    rule = MagicMock()
    rule.parameter_id = parameter_id
    rule.group_index = 0
    rule.parameter_index = 1

    parameter = MagicMock()
    parameter.raw_value = 0

    with (
        patch.object(
            client,
            "_ensure_control_ready",
        ),
        patch.object(
            client,
            "_read_parameter_group_for_control",
            new_callable=AsyncMock,
        ),
        patch(
            "custom_components.heatmi_local.heatmi.client.HeatmiParameterWritePolicy.validate",
            return_value=rule,
        ),
        patch.object(
            client.state,
            "get_parameter",
            return_value=parameter,
        ),
        patch.object(
            Builder,
            "create_transaction_id",
            side_effect=[CONFIG_TX, expected_transaction],
        ) as generator,
        patch.object(
            Builder,
            "set_parameter",
            wraps=Builder.set_parameter,
        ) as builder,
    ):
        client.device.set_dps.side_effect = ExchangeCaptured

        with pytest.raises(Exception) as error:
            await client._execute_parameter_control(parameter_id, 1, session_id)

        assert isinstance(error.value.__cause__, ExchangeCaptured)

        assert generator.call_count == 2

        builder.assert_called_once_with(
            rule.group_index,
            rule.parameter_index,
            1,
            transaction_id=expected_transaction,
        )

        client.device.set_dps.assert_awaited_once()

        payload = client.device.set_dps.await_args.args[1]
        data = base64.b64decode(payload)

        assert int.from_bytes(data[:4], "big") == expected_transaction
        assert expected_transaction in client._recent


@pytest.mark.asyncio
async def test_parameter_write_does_not_send_after_generator_failure(client):
    parameter_id = 0x01B5
    session_id = client.state.session_id

    client._remember_transaction(CONFIG_TX)

    original_history = client._recent.copy()

    rule = MagicMock()
    rule.parameter_id = parameter_id
    rule.group_index = 0
    rule.parameter_index = 1

    parameter = MagicMock()
    parameter.raw_value = 0

    with (
        patch.object(
            client,
            "_ensure_control_ready",
        ),
        patch.object(
            client,
            "_read_parameter_group_for_control",
            new_callable=AsyncMock,
        ),
        patch(
            "custom_components.heatmi_local.heatmi.client.HeatmiParameterWritePolicy.validate",
            return_value=rule,
        ),
        patch.object(
            client.state,
            "get_parameter",
            return_value=parameter,
        ),
        patch.object(
            Builder,
            "create_transaction_id",
            return_value=CONFIG_TX,
        ) as generator,
        patch.object(
            Builder,
            "set_parameter",
            wraps=Builder.set_parameter,
        ) as builder,
    ):
        with pytest.raises(RuntimeError, match="Unable to generate a unique transaction ID"):
            await client._execute_parameter_control(parameter_id, 1, session_id)

        assert generator.call_count == 32

        builder.assert_not_called()

    client.device.set_dps.assert_not_awaited()

    assert client._recent == original_history
    assert client._active_tx is None
    assert client._zone1_limits_transition is None