"""Integration tests for external parameter group refreshes."""

import asyncio
import base64
import struct

from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio

from custom_components.heatmi_local.heatmi.client import HeatmiClient
from custom_components.heatmi_local.heatmi.request_queue import (
    HeatmiRequestPriority as Priority,
)


EXTERNAL_TX = 0x02AABBCC
OWN_TX = 0x01AABBCC


def create_report(
    transaction_id=EXTERNAL_TX,
    group_index=0,
    response_type=5,
    total_pages=1,
    page_index=0,
    dps_id=118,
):
    """Create a simulated parameter group DPS report."""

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


async def wait_until(predicate, timeout=2):
    """Wait for a condition without relying on fixed delays."""

    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0)


async def wait_for_external_refresh(client):
    """Wait for the external refresh task and queue to finish."""

    task = client._external_task

    if task is not None:
        await asyncio.wait_for(asyncio.shield(task), timeout=2)

    await client.queue.wait_idle(timeout=2)


@pytest_asyncio.fixture
async def client():
    device = MagicMock()
    dictionary_storage = AsyncMock()
    overrides_storage = AsyncMock()

    client = HeatmiClient(
        device,
        dictionary_storage,
        overrides_storage,
    )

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
async def test_external_change_during_active_group_read(client):
    started = asyncio.Event()
    release = asyncio.Event()

    calls = []
    current_value = 30

    async def read_group(index):
        value = current_value
        calls.append((index, value))

        if len(calls) == 1:
            started.set()
            await release.wait()

        return value

    client._group = read_group

    original = asyncio.create_task(
        client.read_parameter_group(0, Priority.MAIN_PARAMETERS)
    )

    try:
        await asyncio.wait_for(started.wait(), timeout=2)

        current_value = 35

        client._on_dps(create_report(group_index=0))

        await wait_until(lambda: client.queue.pending_count == 1)

        assert client.queue.pending_requests[0].priority == Priority.EXTERNAL_CHANGE

        release.set()

        assert await original == 30

        await wait_for_external_refresh(client)

        assert calls == [(0, 30), (0, 35)]
        assert client.queue.statistics.completed == 2
        assert not client._external

    finally:
        release.set()
        await asyncio.gather(original, return_exceptions=True)


@pytest.mark.asyncio
async def test_external_change_promotes_pending_group_read(client):
    started = asyncio.Event()
    release = asyncio.Event()

    calls = []

    async def blocker():
        started.set()
        await release.wait()

    async def read_group(index):
        calls.append(index)
        return 35

    client._group = read_group

    blocking = client.queue.submit(
        "Blocker", blocker, Priority.CONTROL,
    )

    scheduled = None

    try:
        await asyncio.wait_for(started.wait(), timeout=2)

        scheduled = asyncio.create_task(
            client.read_parameter_group(0, Priority.MAIN_PARAMETERS)
        )

        await wait_until(lambda: client.queue.pending_count == 1)

        client._on_dps(create_report(group_index=0))

        await wait_until(
            lambda: client.queue.statistics.deduplicated == 1
        )

        assert client.queue.pending_count == 1
        assert client.queue.pending_requests[0].priority == Priority.EXTERNAL_CHANGE

        release.set()

        await blocking

        assert await scheduled == 35

        await wait_for_external_refresh(client)

        assert calls == [0]
        assert client.queue.statistics.completed == 2

    finally:
        release.set()

        tasks = [blocking]

        if scheduled is not None:
            tasks.append(scheduled)

        await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.asyncio
async def test_multiple_external_reports_for_same_group(client):
    calls = []

    async def read_group(index):
        calls.append(index)
        return 35

    client._group = read_group

    for offset in range(10):
        client._on_dps(
            create_report(
                transaction_id=EXTERNAL_TX + offset,
                group_index=0,
            )
        )

    await wait_for_external_refresh(client)

    assert calls == [0]
    assert client.queue.statistics.completed == 1
    assert not client._external


@pytest.mark.asyncio
async def test_external_reports_for_different_groups(client):
    calls = []

    async def read_group(index):
        calls.append(index)
        return index

    client._group = read_group

    client._on_dps(
        create_report(
            transaction_id=EXTERNAL_TX,
            group_index=0,
        )
    )

    client._on_dps(
        create_report(
            transaction_id=EXTERNAL_TX + 1,
            group_index=1,
        )
    )

    client._on_dps(
        create_report(
            transaction_id=EXTERNAL_TX + 2,
            group_index=2,
        )
    )

    await wait_for_external_refresh(client)

    assert sorted(calls) == [0, 1, 2]
    assert len(calls) == 3
    assert client.queue.statistics.completed == 3
    assert not client._external


@pytest.mark.asyncio
async def test_external_change_during_external_refresh(client):
    started = asyncio.Event()
    release = asyncio.Event()

    calls = []
    current_value = 35

    async def read_group(index):
        value = current_value
        calls.append((index, value))

        if len(calls) == 1:
            started.set()
            await release.wait()

        return value

    client._group = read_group

    try:
        client._on_dps(
            create_report(
                transaction_id=EXTERNAL_TX,
                group_index=0,
            )
        )

        await asyncio.wait_for(started.wait(), timeout=2)

        current_value = 40

        client._on_dps(
            create_report(
                transaction_id=EXTERNAL_TX + 1,
                group_index=0,
            )
        )

        assert 0 in client._external

        release.set()

        await wait_for_external_refresh(client)

        assert calls == [(0, 35), (0, 40)]
        assert client.queue.statistics.completed == 2
        assert not client._external

    finally:
        release.set()


@pytest.mark.asyncio
async def test_late_own_transaction_does_not_trigger_refresh(client):
    client._group = AsyncMock()

    client._remember_transaction(OWN_TX)

    client._on_dps(
        create_report(
            transaction_id=OWN_TX,
            group_index=0,
        )
    )

    await asyncio.sleep(0)

    assert client._external_task is None
    assert not client._external
    assert client.queue.is_idle

    client._group.assert_not_awaited()


@pytest.mark.asyncio
async def test_own_response_and_external_report_are_separated(client):
    calls = []

    async def read_group(index):
        calls.append(index)
        return 35

    client._group = read_group

    client._active_tx = OWN_TX
    client._active_response_types = frozenset((5,))
    client._active_group_index = 0

    client._on_dps(
        create_report(
            transaction_id=OWN_TX,
            group_index=0,
        )
    )

    assert client.collector.is_response_complete(OWN_TX, 5)
    assert not client._external

    client._on_dps(
        create_report(
            transaction_id=EXTERNAL_TX,
            group_index=1,
        )
    )

    assert not client.collector.is_response_complete(EXTERNAL_TX, 5)
    assert 1 in client._external

    client._active_tx = None
    client._active_response_types = frozenset()
    client._active_group_index = None

    await wait_for_external_refresh(client)

    assert calls == [1]
    assert client.collector.is_response_complete(OWN_TX, 5)
    assert not client.collector.is_response_complete(EXTERNAL_TX, 5)


@pytest.mark.asyncio
async def test_unknown_external_group_is_ignored(client):
    client._group = AsyncMock()

    client._on_dps(
        create_report(
            group_index=99,
        )
    )

    await wait_for_external_refresh(client)

    client._group.assert_not_awaited()

    assert not client._external
    assert client.queue.statistics.submitted == 0


@pytest.mark.asyncio
async def test_external_non_parameter_report_is_ignored(client):
    client._group = AsyncMock()

    client._on_dps(
        create_report(
            group_index=0,
            response_type=4,
        )
    )

    await asyncio.sleep(0)

    assert client._external_task is None
    assert not client._external

    client._group.assert_not_awaited()


@pytest.mark.asyncio
async def test_external_report_while_disconnected_is_ignored(client):
    client._group = AsyncMock()

    client._on_error(ConnectionError("Connection lost"))

    client._on_dps(create_report(group_index=0))

    await asyncio.sleep(0)

    assert client._external_task is None
    assert not client._external

    client._group.assert_not_awaited()


@pytest.mark.asyncio
async def test_external_refresh_failure_does_not_block_other_groups(client):
    calls = []

    async def read_group(index):
        calls.append(index)

        if index == 0:
            raise ValueError("Invalid group response")

        return 35

    client._group = read_group

    client._on_dps(
        create_report(
            transaction_id=EXTERNAL_TX,
            group_index=0,
        )
    )

    client._on_dps(
        create_report(
            transaction_id=EXTERNAL_TX + 1,
            group_index=1,
        )
    )

    await wait_for_external_refresh(client)

    assert sorted(calls) == [0, 1]
    assert client.queue.statistics.failed == 1
    assert client.queue.statistics.completed == 1
    assert client.queue.is_running
    assert not client._external