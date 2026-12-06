"""Tests for safe cancellation of Heatmi control requests."""

import asyncio

import pytest
import pytest_asyncio

from custom_components.heatmi_local.heatmi.request_queue import (
    HeatmiRequestPriority,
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
async def test_cancelled_pending_control_is_not_executed(queue):
    started = asyncio.Event()
    release = asyncio.Event()

    writes = []

    async def background():
        started.set()
        await release.wait()

    async def control():
        writes.append(35)

    background_future = queue.submit(
        "Background read",
        background,
        HeatmiRequestPriority.BACKGROUND,
    )

    await asyncio.wait_for(started.wait(), 2)

    control_task = asyncio.create_task(
        queue.execute(
            "Set zone temperature",
            control,
            HeatmiRequestPriority.CONTROL,
        )
    )

    try:
        await asyncio.sleep(0)

        assert queue.pending_count == 1

        control_task.cancel()

        with pytest.raises(asyncio.CancelledError):
            await control_task

        release.set()

        await background_future
        await queue.wait_idle(timeout=2)

        assert writes == []
        assert queue.statistics.cancelled == 1
        assert queue.statistics.completed == 1
        assert queue.is_running

    finally:
        release.set()

        if not control_task.done():
            control_task.cancel()

        await asyncio.gather(control_task, return_exceptions=True)


@pytest.mark.asyncio
async def test_cancelled_active_control_finishes_confirmation(queue):
    started = asyncio.Event()
    release = asyncio.Event()

    operations = []

    async def control():
        operations.append("Write")

        started.set()

        await release.wait()

        operations.append("Confirmation")

    async def next_control():
        operations.append("Next write")

    control_task = asyncio.create_task(
        queue.execute(
            "Set zone temperature",
            control,
            HeatmiRequestPriority.CONTROL,
        )
    )

    try:
        await asyncio.wait_for(started.wait(), 2)

        control_task.cancel()

        with pytest.raises(asyncio.CancelledError):
            await control_task

        assert queue.is_busy
        assert operations == ["Write"]

        next_future = queue.submit(
            "Next control",
            next_control,
            HeatmiRequestPriority.CONTROL,
        )

        release.set()

        await asyncio.wait_for(next_future, 2)
        await queue.wait_idle(timeout=2)

        assert operations == [
            "Write",
            "Confirmation",
            "Next write",
        ]

        assert queue.statistics.completed == 2
        assert queue.statistics.cancelled == 0
        assert queue.is_running

    finally:
        release.set()

        if not control_task.done():
            control_task.cancel()

        await asyncio.gather(control_task, return_exceptions=True)


@pytest.mark.asyncio
async def test_cancelled_pending_read_is_still_executed(queue):
    started = asyncio.Event()
    release = asyncio.Event()

    reads = []

    async def background():
        started.set()
        await release.wait()

    async def read():
        reads.append("Read")

    background_future = queue.submit(
        "Background operation",
        background,
        HeatmiRequestPriority.BACKGROUND,
    )

    await asyncio.wait_for(started.wait(), 2)

    read_task = asyncio.create_task(
        queue.execute(
            "System status",
            read,
            HeatmiRequestPriority.SYSTEM_STATUS,
            key="system_status",
        )
    )

    try:
        await asyncio.sleep(0)

        assert queue.pending_count == 1

        read_task.cancel()

        with pytest.raises(asyncio.CancelledError):
            await read_task

        release.set()

        await background_future
        await queue.wait_idle(timeout=2)

        assert reads == ["Read"]
        assert queue.statistics.completed == 2
        assert queue.statistics.cancelled == 0
        assert not queue.contains_key("system_status")
        assert queue.is_running

    finally:
        release.set()

        if not read_task.done():
            read_task.cancel()

        await asyncio.gather(read_task, return_exceptions=True)


@pytest.mark.asyncio
async def test_cancelled_pending_control_future_is_not_executed(queue):
    started = asyncio.Event()
    release = asyncio.Event()

    writes = []

    async def background():
        started.set()
        await release.wait()

    async def control():
        writes.append(40)

    background_future = queue.submit(
        "Background read",
        background,
        HeatmiRequestPriority.BACKGROUND,
    )

    await asyncio.wait_for(started.wait(), 2)

    control_future = queue.submit(
        "Set zone temperature",
        control,
        HeatmiRequestPriority.CONTROL,
    )

    try:
        assert queue.pending_count == 1

        control_future.cancel()

        with pytest.raises(asyncio.CancelledError):
            await control_future

        release.set()

        await background_future
        await queue.wait_idle(timeout=2)

        assert writes == []
        assert queue.statistics.cancelled == 1
        assert queue.statistics.completed == 1
        assert queue.is_running

    finally:
        release.set()