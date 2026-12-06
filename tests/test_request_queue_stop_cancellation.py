"""Tests for cancellation of the Heatmi queue shutdown."""

import asyncio

import pytest
import pytest_asyncio

from custom_components.heatmi_local.heatmi.request_queue import (
    HeatmiRequestCancelledError,
    HeatmiRequestQueue,
)


@pytest_asyncio.fixture
async def queue():
    queue = HeatmiRequestQueue()

    await queue.start()

    try:
        yield queue
    finally:
        await queue.stop()


@pytest.mark.asyncio
async def test_stop_propagates_caller_cancellation(queue):
    started = asyncio.Event()
    cleanup_started = asyncio.Event()
    cleanup_release = asyncio.Event()
    never = asyncio.Event()

    async def operation():
        started.set()

        try:
            await never.wait()
        finally:
            cleanup_started.set()
            await cleanup_release.wait()

    future = queue.submit("Active operation", operation)

    await asyncio.wait_for(started.wait(), 2)

    stop_task = asyncio.create_task(queue.stop())

    try:
        await asyncio.wait_for(cleanup_started.wait(), 2)

        stop_task.cancel()
        cleanup_release.set()

        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(stop_task, 2)

        with pytest.raises(HeatmiRequestCancelledError):
            await future

        assert not queue.is_running
        assert queue.is_idle
        assert not queue.is_busy
        assert queue.pending_count == 0

    finally:
        cleanup_release.set()

        if not stop_task.done():
            stop_task.cancel()

        await asyncio.gather(stop_task, return_exceptions=True)


@pytest.mark.asyncio
async def test_normal_stop_does_not_propagate_worker_cancellation(queue):
    started = asyncio.Event()
    finished = asyncio.Event()
    never = asyncio.Event()

    async def operation():
        started.set()

        try:
            await never.wait()
        finally:
            finished.set()

    future = queue.submit("Active operation", operation, key="active")

    await asyncio.wait_for(started.wait(), 2)

    await asyncio.wait_for(queue.stop(), 2)

    with pytest.raises(HeatmiRequestCancelledError):
        await future

    assert finished.is_set()
    assert not queue.is_running
    assert queue.is_idle
    assert not queue.contains_key("active")
    assert queue.statistics.cancelled == 1


@pytest.mark.asyncio
async def test_queue_can_restart_after_cancelled_stop(queue):
    started = asyncio.Event()
    cleanup_started = asyncio.Event()
    cleanup_release = asyncio.Event()
    never = asyncio.Event()

    async def operation():
        started.set()

        try:
            await never.wait()
        finally:
            cleanup_started.set()
            await cleanup_release.wait()

    async def new_operation():
        return 42

    future = queue.submit("Old operation", operation, key="test")

    await asyncio.wait_for(started.wait(), 2)

    stop_task = asyncio.create_task(queue.stop())

    try:
        await asyncio.wait_for(cleanup_started.wait(), 2)

        stop_task.cancel()
        cleanup_release.set()

        await asyncio.gather(stop_task, return_exceptions=True)

        with pytest.raises(HeatmiRequestCancelledError):
            await future

        assert not queue.is_running
        assert queue.is_idle
        assert not queue.contains_key("test")

        await queue.start()

        result = await asyncio.wait_for(
            queue.execute("New operation", new_operation, key="test"),
            2,
        )

        assert result == 42
        assert queue.is_running
        assert queue.is_idle
        assert queue.statistics.completed == 1
        assert queue.statistics.cancelled == 1

    finally:
        cleanup_release.set()

        if not stop_task.done():
            stop_task.cancel()

        await asyncio.gather(stop_task, return_exceptions=True)