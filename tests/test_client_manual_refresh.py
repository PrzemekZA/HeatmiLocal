"""Tests for manual configuration refresh."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call

import pytest
import pytest_asyncio

from custom_components.heatmi_local.heatmi.client import HeatmiClient
from custom_components.heatmi_local.heatmi.exceptions import HeatmiNotReadyError
from custom_components.heatmi_local.heatmi.request_queue import HeatmiRequestPriority as Priority


@pytest_asyncio.fixture
async def client():
    instance = HeatmiClient(MagicMock(), MagicMock(), MagicMock())
    instance.resolver = MagicMock()
    instance.resolver.dictionary.configuration.configuration.groups = [SimpleNamespace(index=i) for i in range(3)]
    session = instance.state.start_session()
    instance.state.set_ready(session)
    await instance.queue.start()
    try:
        yield instance
    finally:
        await instance.queue.stop()


@pytest.mark.asyncio
async def test_all_groups(client):
    client.read_parameter_group = AsyncMock()
    await client.refresh_all_parameter_groups()
    assert client.read_parameter_group.await_args_list == [call(i, Priority.MANUAL_REFRESH, require_fresh=True) for i in range(3)]


@pytest.mark.asyncio
@pytest.mark.parametrize('failed', [(0,), (1,), (2,), (0, 2), (0, 1, 2)])
async def test_partial_failure(client, failed):
    async def read(index, *args, **kwargs):
        if index in failed:
            raise ValueError(f'Group {index}')

    client.read_parameter_group = AsyncMock(side_effect=read)
    with pytest.raises(ExceptionGroup) as error:
        await client.refresh_all_parameter_groups()
    assert [str(e) for e in error.value.exceptions] == [f'Group {i}' for i in failed]
    assert client.read_parameter_group.await_count == 3
    client.read_parameter_group = AsyncMock()
    await client.refresh_all_parameter_groups()
    assert client.read_parameter_group.await_count == 3


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['disconnect', 'lost', 'new_session'])
async def test_session_change(client, mode):
    async def read(*args, **kwargs):
        if mode == 'disconnect':
            client.state.set_disconnected(client.state.session_id)
        elif mode == 'lost':
            client._lost.set()
        else:
            session = client.state.start_session()
            client.state.set_ready(session)

    client.read_parameter_group = AsyncMock(side_effect=read)
    with pytest.raises(HeatmiNotReadyError):
        await client.refresh_all_parameter_groups()
    assert client.read_parameter_group.await_count == 1
    assert not client._parameter_refresh_in_progress


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['disconnected', 'no_resolver', 'empty_groups'])
async def test_not_ready(client, mode):
    if mode == 'disconnected':
        client.state.set_disconnected(client.state.session_id)
    elif mode == 'no_resolver':
        client.resolver = None
    else:
        client.resolver.dictionary.configuration.configuration.groups = []
    client.read_parameter_group = AsyncMock()
    with pytest.raises(HeatmiNotReadyError):
        await client.refresh_all_parameter_groups()
    client.read_parameter_group.assert_not_awaited()
    assert not client._parameter_refresh_in_progress


@pytest.mark.asyncio
async def test_duplicate_and_cancellation(client):
    entered = asyncio.Event()
    release = asyncio.Event()

    async def read(*args, **kwargs):
        entered.set()
        await release.wait()

    client.read_parameter_group = AsyncMock(side_effect=read)
    task = asyncio.create_task(client.refresh_all_parameter_groups())
    try:
        await asyncio.wait_for(entered.wait(), 2)
        with pytest.raises(RuntimeError, match='already in progress'):
            await client.refresh_all_parameter_groups()
        assert client.read_parameter_group.await_count == 1
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert task.cancelled()
    assert not client._parameter_refresh_in_progress
    client.read_parameter_group = AsyncMock()
    await client.refresh_all_parameter_groups()
    assert client.read_parameter_group.await_count == 3


@pytest.mark.asyncio
async def test_control_priority_between_groups(client):
    entered = asyncio.Event()
    release = asyncio.Event()
    order = []

    async def group(index):
        order.append(index)
        if index == 0:
            entered.set()
            await release.wait()

    async def control():
        order.append('control')

    client._group = group
    refresh = asyncio.create_task(client.refresh_all_parameter_groups())
    command = None
    try:
        await asyncio.wait_for(entered.wait(), 2)
        command = asyncio.create_task(client.queue.execute('control:test', control, Priority.CONTROL))
        await asyncio.sleep(0)
        release.set()
        await asyncio.wait_for(asyncio.gather(refresh, command), 2)
        assert order == [0, 'control', 1, 2]
    finally:
        release.set()
        tasks = [task for task in (refresh, command) if task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.asyncio
async def test_session_change_while_queued(client):
    entered = asyncio.Event()
    release = asyncio.Event()

    async def blocker():
        entered.set()
        await release.wait()

    client._group = AsyncMock()
    blocking = asyncio.create_task(client.queue.execute('blocker', blocker, Priority.CONTROL))
    refresh = None
    try:
        await asyncio.wait_for(entered.wait(), 2)
        refresh = asyncio.create_task(client.refresh_all_parameter_groups())
        async with asyncio.timeout(2):
            while not client.queue.contains_key(client.state.parameter_group_section(0)):
                await asyncio.sleep(0)
        session = client.state.start_session()
        client.state.set_ready(session)
        release.set()
        with pytest.raises(HeatmiNotReadyError):
            await asyncio.wait_for(refresh, 2)
        client._group.assert_not_awaited()
    finally:
        release.set()
        tasks = [task for task in (blocking, refresh) if task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
