"""Edge case tests for Heatmi request queue shutdown."""

import asyncio

import pytest
import pytest_asyncio

from custom_components.heatmi_local.heatmi.request_queue import (
    HeatmiRequestCancelledError,
    HeatmiRequestQueue,
    HeatmiRequestQueueStoppedError,
)


@pytest_asyncio.fixture
async def queue():
    queue = HeatmiRequestQueue()

    await queue.start()

    try:
        yield queue
    finally:
        await queue.stop()


@pytest_asyncio.fixture
async def active_operation(queue):
    started = asyncio.Event()
    cleanup_started = asyncio.Event()
    cleanup_release = asyncio.Event()
    cleanup_finished = asyncio.Event()
    never = asyncio.Event()

    async def operation():
        started.set()

        try:
            await never.wait()
        finally:
            cleanup_started.set()
            await cleanup_release.wait()
            cleanup_finished.set()

    future = queue.submit("Active operation", operation, key="active")

    try:
        await asyncio.wait_for(started.wait(), 2)

        yield (
            queue,
            future,
            cleanup_started,
            cleanup_release,
            cleanup_finished,
        )

    finally:
        cleanup_release.set()


@pytest.mark.asyncio
async def test_repeated_stop_cancellation(active_operation):
    (
        queue,
        future,
        cleanup_started,
        cleanup_release,
        cleanup_finished,
    ) = active_operation

    stop_task = asyncio.create_task(queue.stop())

    try:
        await asyncio.wait_for(cleanup_started.wait(), 2)

        for _ in range(3):
            stop_task.cancel()

            await asyncio.sleep(0)

            assert not stop_task.done()
            assert not cleanup_finished.is_set()
            assert not queue.is_running

        cleanup_release.set()

        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(stop_task, 2)

        with pytest.raises(HeatmiRequestCancelledError):
            await future

        assert cleanup_finished.is_set()
        assert stop_task.cancelled()
        assert queue.is_idle
        assert not queue.is_busy
        assert queue.pending_count == 0
        assert not queue.contains_key("active")
        assert queue.statistics.cancelled == 1

    finally:
        cleanup_release.set()

        await asyncio.gather(stop_task, return_exceptions=True)


@pytest.mark.asyncio
async def test_stop_cancellation_does_not_interrupt_cleanup(active_operation):
    (
        queue,
        future,
        cleanup_started,
        cleanup_release,
        cleanup_finished,
    ) = active_operation

    stop_task = asyncio.create_task(queue.stop())

    try:
        await asyncio.wait_for(cleanup_started.wait(), 2)

        stop_task.cancel()

        await asyncio.sleep(0)

        assert not stop_task.done()
        assert not future.done()
        assert not cleanup_finished.is_set()
        assert queue.is_busy
        assert not queue.is_running

        cleanup_release.set()

        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(stop_task, 2)

        with pytest.raises(HeatmiRequestCancelledError):
            await future

        assert cleanup_finished.is_set()
        assert queue.is_idle
        assert not queue.contains_key("active")

    finally:
        cleanup_release.set()

        await asyncio.gather(stop_task, return_exceptions=True)


@pytest.mark.asyncio
async def test_restart_waits_for_previous_worker_cleanup(active_operation):
    (
        queue,
        future,
        cleanup_started,
        cleanup_release,
        cleanup_finished,
    ) = active_operation

    stop_task = asyncio.create_task(queue.stop())

    start_task = None

    async def new_operation():
        return 42

    try:
        await asyncio.wait_for(cleanup_started.wait(), 2)

        stop_task.cancel()

        await asyncio.sleep(0)

        start_task = asyncio.create_task(queue.start())

        await asyncio.sleep(0)

        assert not start_task.done()
        assert not stop_task.done()
        assert not queue.is_running
        assert not cleanup_finished.is_set()

        with pytest.raises(HeatmiRequestQueueStoppedError):
            queue.submit("Premature operation", new_operation)

        cleanup_release.set()

        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(stop_task, 2)

        await asyncio.wait_for(start_task, 2)

        with pytest.raises(HeatmiRequestCancelledError):
            await future

        assert cleanup_finished.is_set()
        assert queue.is_running
        assert queue.is_idle
        assert not queue.contains_key("active")

        result = await asyncio.wait_for(
            queue.execute("New operation", new_operation, key="active"),
            2,
        )

        assert result == 42
        assert queue.statistics.completed == 1
        assert queue.statistics.cancelled == 1
        assert queue.is_idle
        assert not queue.contains_key("active")

    finally:
        cleanup_release.set()

        tasks = [stop_task]

        if start_task is not None:
            tasks.append(start_task)

        await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.asyncio
async def test_concurrent_stop_calls(active_operation):
    (
        queue,
        future,
        cleanup_started,
        cleanup_release,
        cleanup_finished,
    ) = active_operation

    first_stop = asyncio.create_task(queue.stop())

    second_stop = None

    try:
        await asyncio.wait_for(cleanup_started.wait(), 2)

        second_stop = asyncio.create_task(queue.stop())

        await asyncio.sleep(0)

        assert not first_stop.done()
        assert not second_stop.done()

        first_stop.cancel()

        await asyncio.sleep(0)

        assert not first_stop.done()
        assert not second_stop.done()
        assert not cleanup_finished.is_set()

        cleanup_release.set()

        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(first_stop, 2)

        await asyncio.wait_for(second_stop, 2)

        with pytest.raises(HeatmiRequestCancelledError):
            await future

        assert cleanup_finished.is_set()
        assert first_stop.cancelled()
        assert not second_stop.cancelled()
        assert not queue.is_running
        assert queue.is_idle
        assert not queue.is_busy
        assert queue.pending_count == 0
        assert not queue.contains_key("active")
        assert queue.statistics.cancelled == 1

    finally:
        cleanup_release.set()

        tasks = [first_stop]

        if second_stop is not None:
            tasks.append(second_stop)

        await asyncio.gather(*tasks, return_exceptions=True)