
"""Final integration tests for Heatmi transaction handling."""

import asyncio

from unittest.mock import patch

import pytest
import pytest_asyncio

from custom_components.heatmi_local.heatmi.requests import (
    HeatmiRequestBuilder as Builder,
)
from custom_components.heatmi_local.heatmi.request_queue import (
    HeatmiRequestCancelledError,
    HeatmiRequestPriority as Priority,
)

from tests.test_client_transaction_reconnect import (
    ReconnectEnvironment,
    create_request,
    send_report,
    wait_until,
)


PARAMETER_VALUES = Builder.RESPONSE_PARAMETER_VALUES

OWN_TX = 0x01000001
EXTERNAL_TX = 0x01000002
NEXT_TX = 0x01000003
ACTIVE_TX = 0x01000004


@pytest_asyncio.fixture
async def environment():
    environment = ReconnectEnvironment()

    try:
        await environment.start()
        yield environment

    finally:
        await environment.stop()


def assert_clean_transaction_state(client):
    assert client._active_tx is None
    assert client._active_response_types == frozenset()
    assert client._active_group_index is None

    assert client.collector._transactions == {}
    assert client.collector._waiters == {}


async def execute_exchange(environment, transaction_id, group_index=0):
    client = environment.client

    return await client.queue.execute(
        "integration exchange",
        lambda: client._exchange(
            (create_request(transaction_id, group_index),),
            lambda tx: tx,
        ),
        Priority.MANUAL_REFRESH,
    )


async def wait_for_external_refresh(client):
    if client._external_task is not None:
        await asyncio.wait_for(client._external_task, timeout=2)

    await asyncio.wait_for(client.queue.wait_idle(), timeout=2)


@pytest.mark.asyncio
async def test_multipage_exchange_with_external_reports_and_collision(environment):
    client = environment.client

    async def send_response(dps_id, payload):
        send_report(client, OWN_TX, total_pages=3, page_index=0)

        send_report(client, EXTERNAL_TX, group_index=1)

        # Same transaction ID, but an unexpected parameter group.
        send_report(
            client,
            OWN_TX,
            group_index=2,
            total_pages=3,
            page_index=1,
        )

        assert not client.collector.is_response_complete(
            OWN_TX,
            PARAMETER_VALUES,
        )

        send_report(client, OWN_TX, total_pages=3, page_index=2)

        assert not client.collector.is_response_complete(
            OWN_TX,
            PARAMETER_VALUES,
        )

        send_report(client, OWN_TX, total_pages=3, page_index=1)

        assert client.collector.is_response_complete(
            OWN_TX,
            PARAMETER_VALUES,
        )

    environment.device.set_dps.side_effect = send_response

    assert await execute_exchange(environment, OWN_TX) == OWN_TX

    await wait_for_external_refresh(client)

    refreshed_groups = [
        call.args[0]
        for call in client._group.await_args_list
    ]

    assert sorted(refreshed_groups) == [1, 2]

    assert OWN_TX in client._recent
    assert EXTERNAL_TX in client._recent_external

    assert not client._external

    assert_clean_transaction_state(client)


@pytest.mark.asyncio
async def test_generator_avoids_combined_history_after_reconnect(environment):
    client = environment.client

    await environment.complete_exchange(OWN_TX)

    send_report(client, EXTERNAL_TX, group_index=1)

    await wait_for_external_refresh(client)

    await environment.reconnect()

    with patch.object(
        Builder,
        "create_transaction_id",
        side_effect=[OWN_TX, EXTERNAL_TX, NEXT_TX],
    ) as generator:

        transaction_id = client._create_transaction_id(
            Builder.TRANSACTION_CONFIGURATION
        )

    assert transaction_id == NEXT_TX
    assert generator.call_count == 3

    assert await environment.complete_exchange(transaction_id) == NEXT_TX

    assert OWN_TX in client._recent
    assert NEXT_TX in client._recent
    assert EXTERNAL_TX in client._recent_external

    assert_clean_transaction_state(client)


@pytest.mark.asyncio
async def test_late_responses_from_multiple_completed_transactions(environment):
    client = environment.client

    completed_ids = [
        0x01000100 + index
        for index in range(20)
    ]

    for transaction_id in completed_ids:
        assert await environment.complete_exchange(
            transaction_id
        ) == transaction_id

    await environment.reconnect()

    async def send_response(dps_id, payload):
        send_report(client, NEXT_TX, total_pages=2, page_index=0)

        for transaction_id in reversed(completed_ids):
            send_report(client, transaction_id)

            assert transaction_id not in client.collector._transactions
            assert transaction_id not in client._recent_external

        assert not client.collector.is_response_complete(
            NEXT_TX,
            PARAMETER_VALUES,
        )

        assert not client._external

        send_report(client, NEXT_TX, total_pages=2, page_index=1)

    environment.device.set_dps.side_effect = send_response

    assert await execute_exchange(environment, NEXT_TX) == NEXT_TX

    assert list(client._recent) == completed_ids + [NEXT_TX]

    client._group.assert_not_awaited()

    assert_clean_transaction_state(client)


@pytest.mark.asyncio
async def test_reconnect_with_active_exchange_and_external_refresh(environment):
    client = environment.client

    sent = asyncio.Event()

    async def send_partial_response(dps_id, payload):
        send_report(client, ACTIVE_TX, total_pages=2, page_index=0)

        send_report(client, EXTERNAL_TX, group_index=1)

        sent.set()

    environment.device.set_dps.side_effect = send_partial_response

    active = client.queue.submit(
        "active integration exchange",
        lambda: client._exchange(
            (create_request(ACTIVE_TX),),
            lambda tx: tx,
        ),
        Priority.MANUAL_REFRESH,
    )

    try:
        await asyncio.wait_for(sent.wait(), timeout=2)

        await wait_until(
            lambda: ACTIVE_TX in client.collector._waiters
        )

        await wait_until(
            lambda: client.queue.pending_count == 1
        )

        await environment.reconnect()

        with pytest.raises(HeatmiRequestCancelledError):
            await active

        assert ACTIVE_TX in client._recent
        assert EXTERNAL_TX in client._recent_external

        assert not client._external
        assert client._external_task is None
        assert client.queue.is_idle

        client._group.assert_not_awaited()

        # The missing page from the previous session must be ignored.
        send_report(
            client,
            ACTIVE_TX,
            total_pages=2,
            page_index=1,
        )

        assert ACTIVE_TX not in client._recent_external
        assert not client._external

        # A new report using a known external ID must still be processed.
        send_report(client, EXTERNAL_TX, group_index=2)

        await wait_for_external_refresh(client)

        client._group.assert_awaited_once_with(2)

        assert await environment.complete_exchange(NEXT_TX) == NEXT_TX

        assert_clean_transaction_state(client)

    finally:
        if not active.done():
            active.cancel()

        await asyncio.gather(active, return_exceptions=True)


@pytest.mark.asyncio
async def test_exchange_recovery_after_multiple_failure_types(environment):
    client = environment.client

    send_failure_tx = 0x01000301
    decode_failure_tx = 0x01000302
    timeout_tx = 0x01000303
    success_tx = 0x01000304

    # Failure during transmission.
    environment.device.set_dps.side_effect = OSError(
        "Simulated send failure"
    )

    with pytest.raises(OSError, match="Simulated send failure"):
        await execute_exchange(environment, send_failure_tx)

    assert_clean_transaction_state(client)

    # Failure during decoding.
    async def send_decode_response(dps_id, payload):
        send_report(client, decode_failure_tx)

    def fail_decode(transaction_id):
        raise ValueError("Simulated decode failure")

    environment.device.set_dps.side_effect = send_decode_response

    with pytest.raises(ValueError, match="Simulated decode failure"):
        await client.queue.execute(
            "decode failure",
            lambda: client._exchange(
                (create_request(decode_failure_tx),),
                fail_decode,
            ),
            Priority.MANUAL_REFRESH,
        )

    assert_clean_transaction_state(client)

    # Failure caused by an incomplete response.
    original_wait = client.collector.wait_for_responses

    async def short_wait(transaction_id, response_types, timeout):
        return await original_wait(
            transaction_id,
            response_types,
            timeout=0.01,
        )

    async def send_partial_response(dps_id, payload):
        send_report(
            client,
            timeout_tx,
            total_pages=2,
            page_index=0,
        )

    environment.device.set_dps.side_effect = send_partial_response

    with patch.object(
        client.collector,
        "wait_for_responses",
        side_effect=short_wait,
    ):
        with pytest.raises(TimeoutError):
            await execute_exchange(environment, timeout_tx)

    assert_clean_transaction_state(client)

    assert list(client._recent) == [
        send_failure_tx,
        decode_failure_tx,
        timeout_tx,
    ]

    await environment.reconnect()

    async def send_success_response(dps_id, payload):
        for transaction_id in (
            send_failure_tx,
            decode_failure_tx,
            timeout_tx,
        ):
            send_report(client, transaction_id)

            assert transaction_id not in client._recent_external

        send_report(client, success_tx)

    environment.device.set_dps.side_effect = send_success_response

    assert await execute_exchange(environment, success_tx) == success_tx

    assert list(client._recent) == [
        send_failure_tx,
        decode_failure_tx,
        timeout_tx,
        success_tx,
    ]

    assert not client._external

    client._group.assert_not_awaited()

    assert_clean_transaction_state(client)


@pytest.mark.asyncio
async def test_external_reports_continue_during_multiple_own_exchanges(environment):
    client = environment.client

    own_ids = [
        0x01000400 + index
        for index in range(30)
    ]

    for index, transaction_id in enumerate(own_ids):
        group_index = index % 3

        async def send_response(
            dps_id,
            payload,
            tx=transaction_id,
            group=group_index,
        ):
            send_report(client, tx, total_pages=2, page_index=0)

            send_report(client, EXTERNAL_TX, group_index=group)

            send_report(client, tx, total_pages=2, page_index=1)

        environment.device.set_dps.side_effect = send_response

        assert await execute_exchange(
            environment,
            transaction_id,
        ) == transaction_id

        await wait_for_external_refresh(client)

        assert_clean_transaction_state(client)

    assert list(client._recent) == own_ids

    assert list(client._recent_external) == [EXTERNAL_TX]

    assert client._group.await_count == 30

    assert [
        call.args[0]
        for call in client._group.await_args_list
    ] == [
        index % 3
        for index in range(30)
    ]

    assert not client._external
    assert client.queue.is_idle


@pytest.mark.asyncio
async def test_fifo_rotation_during_long_running_communication(environment):
    client = environment.client

    own_base = 0x01010000
    external_base = 0x01020000

    total_transactions = 1200
    transactions_per_session = 400

    for index in range(total_transactions):
        own_id = own_base + index
        external_id = external_base + index

        async def send_response(
            dps_id,
            payload,
            tx=own_id,
            external_tx=external_id,
        ):
            send_report(client, external_tx, group_index=1)

            send_report(client, tx)

        environment.device.set_dps.side_effect = send_response

        assert await execute_exchange(environment, own_id) == own_id

        await wait_for_external_refresh(client)

        assert len(client._recent) <= 1024
        assert len(client._recent_external) <= 1024

        assert_clean_transaction_state(client)

        if (index + 1) % transactions_per_session == 0:
            await environment.reconnect()

    expected_start = total_transactions - 1024

    assert list(client._recent) == [
        own_base + index
        for index in range(expected_start, total_transactions)
    ]

    assert list(client._recent_external) == [
        external_base + index
        for index in range(expected_start, total_transactions)
    ]

    assert len(environment.sessions) == 4
    assert len(set(environment.sessions)) == 4

    assert environment.device.connect.await_count == 4

    assert client._group.await_count == total_transactions

    assert client.queue.is_idle
    assert not client._external

    assert_clean_transaction_state(client)


@pytest.mark.asyncio
async def test_generator_after_fifo_rotation_and_reconnect(environment):
    client = environment.client

    own_base = 0x01030000
    external_base = 0x01040000

    for index in range(1100):
        client._remember_transaction(own_base + index)

        client._remember_external_transaction(external_base + index)

    await environment.reconnect()

    evicted_id = own_base
    retained_own_id = own_base + 1099
    retained_external_id = external_base + 1099

    assert evicted_id not in client._recent
    assert retained_own_id in client._recent
    assert retained_external_id in client._recent_external

    with patch.object(
        Builder,
        "create_transaction_id",
        side_effect=[
            retained_own_id,
            retained_external_id,
            evicted_id,
        ],
    ) as generator:

        transaction_id = client._create_transaction_id(
            Builder.TRANSACTION_CONFIGURATION
        )

    assert transaction_id == evicted_id
    assert generator.call_count == 3

    assert await environment.complete_exchange(
        transaction_id
    ) == evicted_id

    assert len(client._recent) == 1024
    assert list(client._recent)[-1] == evicted_id

    assert len(client._recent_external) == 1024

    assert_clean_transaction_state(client)
