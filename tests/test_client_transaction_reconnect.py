
"""Tests for transaction history and late responses across reconnections."""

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
from custom_components.heatmi_local.heatmi.request_queue import (
    HeatmiRequestCancelledError,
    HeatmiRequestPriority as Priority,
)


OWN_TX = 0x01000001
EXTERNAL_TX = 0x01000002
NEXT_TX = 0x01000003
ACTIVE_TX = 0x01000004

PARAMETER_VALUES = Builder.RESPONSE_PARAMETER_VALUES


def create_report(transaction_id, group_index=0, total_pages=1, page_index=0):
    data = struct.pack(
        ">IBBBBB",
        transaction_id,
        total_pages,
        page_index,
        PARAMETER_VALUES,
        group_index,
        0,
    ).ljust(244, b"\x00")

    return {"dps": {"118": base64.b64encode(data).decode("ascii")}}


def send_report(client, transaction_id, **kwargs):
    client._on_dps(create_report(transaction_id, **kwargs))


def create_request(transaction_id, group_index=0):
    return Builder.parameter_group(group_index, True, transaction_id=transaction_id)


async def wait_until(condition, timeout=5):
    async with asyncio.timeout(timeout):
        while not condition():
            await asyncio.sleep(0.001)


class ReconnectEnvironment:
    """Run the actual client lifecycle with simulated device communication."""

    def __init__(self):
        self.device = MagicMock()

        self.device.connect = AsyncMock()
        self.device.disconnect = AsyncMock()
        self.device.start_communication = AsyncMock()
        self.device.get_dps = AsyncMock()
        self.device.set_dps = AsyncMock()

        self.client = HeatmiClient(
            self.device,
            AsyncMock(),
            AsyncMock(),
        )

        self.client.resolver = MagicMock()

        self.client.resolver.dictionary.has_parameter_group.side_effect = (
            lambda index: index in (0, 1, 2)
        )

        self.client._group = AsyncMock(return_value={})

        self.sessions = []
        self.allow_synchronization = asyncio.Event()
        self.allow_synchronization.set()

        self.client._synchronize = AsyncMock(side_effect=self.synchronize)

        self.runner = None

    async def synchronize(self):
        self.sessions.append(self.client.state.session_id)

        await self.allow_synchronization.wait()

    async def start(self):
        self.runner = asyncio.create_task(self.client._run())

        await wait_until(
            lambda: len(self.sessions) == 1 and self.client.state.is_ready
        )

    async def reconnect(self, hold_synchronization=False):
        previous_session = self.client.state.session_id
        expected_sessions = len(self.sessions) + 1

        if hold_synchronization:
            self.allow_synchronization.clear()

        self.client._on_error(ConnectionError("Simulated connection loss"))

        await wait_until(
            lambda: len(self.sessions) == expected_sessions
        )

        assert self.client.state.session_id != previous_session
        assert self.client.queue.is_running

        if hold_synchronization:
            assert not self.client.state.is_ready
        else:
            await wait_until(lambda: self.client.state.is_ready)

    async def finish_synchronization(self):
        self.allow_synchronization.set()

        await wait_until(lambda: self.client.state.is_ready)

    async def complete_exchange(self, transaction_id=OWN_TX):
        async def send_response(dps_id, payload):
            send_report(self.client, transaction_id)

        self.device.set_dps.side_effect = send_response

        return await self.client.queue.execute(
            "test exchange",
            lambda: self.client._exchange(
                (create_request(transaction_id),),
                lambda tx: tx,
            ),
            Priority.MANUAL_REFRESH,
        )

    async def stop(self):
        self.allow_synchronization.set()

        if self.runner is not None:
            self.runner.cancel()

            await asyncio.gather(
                self.runner,
                return_exceptions=True,
            )

        await self.client.queue.stop()
        self.client.collector.clear()


@pytest_asyncio.fixture
async def environment():
    environment = ReconnectEnvironment()

    try:
        await environment.start()

        yield environment

    finally:
        await environment.stop()


@pytest.mark.asyncio
async def test_own_transaction_history_survives_reconnect(environment):
    client = environment.client

    assert await environment.complete_exchange() == OWN_TX

    assert OWN_TX in client._recent

    await environment.reconnect()

    assert OWN_TX in client._recent


@pytest.mark.asyncio
async def test_external_transaction_history_survives_reconnect(environment):
    client = environment.client

    send_report(client, EXTERNAL_TX, group_index=1)

    await wait_until(lambda: client._external_task is not None)

    await asyncio.wait_for(client._external_task, timeout=2)

    assert EXTERNAL_TX in client._recent_external

    await environment.reconnect()

    assert EXTERNAL_TX in client._recent_external


@pytest.mark.asyncio
async def test_late_own_response_after_reconnect_is_ignored(environment):
    client = environment.client

    await environment.complete_exchange()

    await environment.reconnect()

    send_report(client, OWN_TX)

    assert OWN_TX not in client._recent_external
    assert not client._external
    assert client._external_task is None
    assert client.collector._transactions == {}

    client._group.assert_not_awaited()


@pytest.mark.asyncio
async def test_generator_rejects_previous_session_own_id(environment):
    client = environment.client

    await environment.complete_exchange()

    await environment.reconnect()

    with patch.object(Builder, "create_transaction_id", side_effect=[OWN_TX, NEXT_TX]) as generator:
        transaction_id = client._create_transaction_id(
            Builder.TRANSACTION_CONFIGURATION
        )

    assert transaction_id == NEXT_TX
    assert generator.call_count == 2


@pytest.mark.asyncio
async def test_generator_rejects_previous_session_external_id(environment):
    client = environment.client

    client._remember_external_transaction(EXTERNAL_TX)

    await environment.reconnect()

    with patch.object(Builder, "create_transaction_id", side_effect=[EXTERNAL_TX, NEXT_TX]) as generator:
        transaction_id = client._create_transaction_id(
            Builder.TRANSACTION_CONFIGURATION
        )

    assert transaction_id == NEXT_TX
    assert generator.call_count == 2


@pytest.mark.asyncio
async def test_active_transaction_metadata_is_cleared_on_reconnect(environment):
    client = environment.client

    sent = asyncio.Event()

    async def send_partial_response(dps_id, payload):
        send_report(client, ACTIVE_TX, total_pages=2, page_index=0)

        sent.set()

    environment.device.set_dps.side_effect = send_partial_response

    active = client.queue.submit(
        "active exchange",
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

        assert client._active_tx == ACTIVE_TX
        assert client._active_response_types == frozenset((PARAMETER_VALUES,))
        assert client._active_group_index == 0

        assert ACTIVE_TX in client.collector._transactions

        await environment.reconnect()

        with pytest.raises(HeatmiRequestCancelledError):
            await active

        assert client._active_tx is None
        assert client._active_response_types == frozenset()
        assert client._active_group_index is None

        assert client.collector._transactions == {}
        assert client.collector._waiters == {}

        assert client.queue.is_idle

    finally:
        if not active.done():
            active.cancel()

        await asyncio.gather(active, return_exceptions=True)


@pytest.mark.asyncio
async def test_interrupted_transaction_id_survives_reconnect(environment):
    client = environment.client

    sent = asyncio.Event()

    async def send_partial_response(dps_id, payload):
        send_report(client, ACTIVE_TX, total_pages=2, page_index=0)

        sent.set()

    environment.device.set_dps.side_effect = send_partial_response

    active = client.queue.submit(
        "interrupted exchange",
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

        await environment.reconnect()

        with pytest.raises(HeatmiRequestCancelledError):
            await active

        assert ACTIVE_TX in client._recent

        send_report(client, ACTIVE_TX, total_pages=2, page_index=1)

        assert ACTIVE_TX not in client._recent_external
        assert not client._external
        assert client._external_task is None
        assert client.collector._transactions == {}

    finally:
        if not active.done():
            active.cancel()

        await asyncio.gather(active, return_exceptions=True)


@pytest.mark.asyncio
async def test_late_own_response_during_reconnect_synchronization(environment):
    client = environment.client

    await environment.complete_exchange()

    await environment.reconnect(hold_synchronization=True)

    send_report(client, OWN_TX, group_index=1)

    assert OWN_TX not in client._recent_external
    assert not client._external
    assert client._external_task is None

    await environment.finish_synchronization()

    assert client._external_task is None

    client._group.assert_not_awaited()


@pytest.mark.asyncio
async def test_external_report_during_reconnect_synchronization(environment):
    client = environment.client

    await environment.reconnect(hold_synchronization=True)

    send_report(client, EXTERNAL_TX, group_index=2)

    assert EXTERNAL_TX in client._recent_external
    assert client._external == {2}
    assert client._external_task is None

    client._group.assert_not_awaited()

    await environment.finish_synchronization()

    await wait_until(lambda: client._external_task is not None)

    await asyncio.wait_for(client._external_task, timeout=2)

    client._group.assert_awaited_once_with(2)

    assert not client._external


@pytest.mark.asyncio
async def test_known_external_id_still_triggers_refresh_after_reconnect(environment):
    client = environment.client

    client._remember_external_transaction(EXTERNAL_TX)

    await environment.reconnect()

    send_report(client, EXTERNAL_TX, group_index=1)

    await wait_until(lambda: client._external_task is not None)

    await asyncio.wait_for(client._external_task, timeout=2)

    client._group.assert_awaited_once_with(1)

    assert EXTERNAL_TX in client._recent_external
    assert not client._external


@pytest.mark.asyncio
async def test_late_previous_session_response_during_new_exchange(environment):
    client = environment.client

    await environment.complete_exchange()

    await environment.reconnect()

    async def send_response(dps_id, payload):
        send_report(client, NEXT_TX, total_pages=2, page_index=0)

        send_report(client, OWN_TX, total_pages=2, page_index=1)

        assert OWN_TX not in client.collector._transactions
        assert OWN_TX not in client._recent_external

        assert not client.collector.is_response_complete(
            NEXT_TX,
            PARAMETER_VALUES,
        )

        assert not client._external

        send_report(client, NEXT_TX, total_pages=2, page_index=1)

    environment.device.set_dps.side_effect = send_response

    result = await client.queue.execute(
        "new session exchange",
        lambda: client._exchange(
            (create_request(NEXT_TX),),
            lambda tx: tx,
        ),
        Priority.MANUAL_REFRESH,
    )

    assert result == NEXT_TX
    assert OWN_TX in client._recent
    assert NEXT_TX in client._recent

    assert client.collector._transactions == {}
    assert client.collector._waiters == {}


@pytest.mark.asyncio
async def test_histories_preserve_fifo_order_across_reconnect(environment):
    client = environment.client

    own_ids = [0x01000100 + index for index in range(10)]
    external_ids = [0x01000200 + index for index in range(10)]

    for transaction_id in own_ids:
        client._remember_transaction(transaction_id)

    for transaction_id in external_ids:
        client._remember_external_transaction(transaction_id)

    await environment.reconnect()

    assert list(client._recent) == own_ids
    assert list(client._recent_external) == external_ids


@pytest.mark.asyncio
async def test_histories_remain_bounded_across_multiple_reconnects(environment):
    client = environment.client

    for index in range(800):
        client._remember_transaction(0x01001000 + index)
        client._remember_external_transaction(0x01002000 + index)

    await environment.reconnect()

    for index in range(800, 1600):
        client._remember_transaction(0x01001000 + index)
        client._remember_external_transaction(0x01002000 + index)

    await environment.reconnect()

    assert len(client._recent) == 1024
    assert len(client._recent_external) == 1024

    assert list(client._recent) == [
        0x01001000 + index for index in range(576, 1600)
    ]

    assert list(client._recent_external) == [
        0x01002000 + index for index in range(576, 1600)
    ]

    assert len(environment.sessions) == 3
    assert len(set(environment.sessions)) == 3

    assert environment.device.connect.await_count == 3


@pytest.mark.asyncio
async def test_reports_received_while_disconnected_are_ignored(environment):
    client = environment.client

    client._on_error(ConnectionError("Simulated connection loss"))

    send_report(client, EXTERNAL_TX, group_index=2)

    assert EXTERNAL_TX not in client._recent_external
    assert not client._external
    assert client.collector._transactions == {}

    client._group.assert_not_awaited()


@pytest.mark.asyncio
async def test_pending_external_refresh_is_cleared_on_disconnect(environment):
    client = environment.client

    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def blocked_group(index):
        started.set()

        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    client._group.side_effect = blocked_group

    send_report(client, EXTERNAL_TX, group_index=1)

    await asyncio.wait_for(started.wait(), timeout=2)

    send_report(client, EXTERNAL_TX, group_index=2)

    assert client._external == {2}

    await environment.reconnect()

    assert cancelled.is_set()
    assert not client._external
    assert client._external_task is None
    assert client.queue.is_idle

    assert client._group.await_count == 1
