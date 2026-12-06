"""Edge case tests for Heatmi request cancellation."""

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


@pytest_asyncio.fixture
async def blocked_queue(queue):
    started = asyncio.Event()
    release = asyncio.Event()

    async def blocker():
        started.set()
        await release.wait()

    future = queue.submit(
        "Blocking operation",
        blocker,
        HeatmiRequestPriority.BACKGROUND,
    )

    try:
        await asyncio.wait_for(started.wait(), 2)

        yield queue, release, future

    finally:
        release.set()
        await asyncio.wait_for(future, 2)


@pytest.mark.asyncio
async def test_cancel_one_shared_control_waiter(blocked_queue):
    queue, release, blocker = blocked_queue

    writes = []

    async def control():
        writes.append(35)
        return 35

    first = queue.submit(
        "Set temperature",
        control,
        HeatmiRequestPriority.CONTROL,
        key="control",
    )

    second = queue.submit(
        "Set temperature duplicate",
        control,
        HeatmiRequestPriority.CONTROL,
        key="control",
    )

    assert queue.pending_count == 1

    first.cancel()

    with pytest.raises(asyncio.CancelledError):
        await first

    await asyncio.sleep(0)

    assert queue.pending_count == 1
    assert queue.contains_key("control")
    assert not second.done()

    release.set()

    await blocker

    assert await asyncio.wait_for(second, 2) == 35

    await queue.wait_idle(timeout=2)

    assert writes == [35]
    assert queue.statistics.submitted == 2
    assert queue.statistics.completed == 2
    assert queue.statistics.cancelled == 0
    assert queue.statistics.deduplicated == 1
    assert not queue.contains_key("control")
    assert queue.is_running


@pytest.mark.asyncio
async def test_cancel_all_shared_control_waiters(blocked_queue):
    queue, release, blocker = blocked_queue

    writes = []

    async def control():
        writes.append(35)

    first = queue.submit(
        "Set temperature",
        control,
        HeatmiRequestPriority.CONTROL,
        key="control",
    )

    second = queue.submit(
        "Set temperature duplicate",
        control,
        HeatmiRequestPriority.CONTROL,
        key="control",
    )

    assert queue.pending_count == 1

    first.cancel()
    second.cancel()

    with pytest.raises(asyncio.CancelledError):
        await first

    with pytest.raises(asyncio.CancelledError):
        await second

    await asyncio.sleep(0)

    assert queue.pending_count == 0
    assert not queue.contains_key("control")
    assert queue.statistics.cancelled == 1

    release.set()

    await blocker
    await queue.wait_idle(timeout=2)

    assert writes == []
    assert queue.statistics.submitted == 2
    assert queue.statistics.completed == 1
    assert queue.statistics.cancelled == 1
    assert queue.statistics.deduplicated == 1
    assert queue.is_running


@pytest.mark.asyncio
async def test_cancelled_control_key_can_be_reused_immediately(blocked_queue):
    queue, release, blocker = blocked_queue

    writes = []

    async def old_control():
        writes.append(35)
        return 35

    async def new_control():
        writes.append(40)
        return 40

    old_future = queue.submit(
        "Old temperature",
        old_control,
        HeatmiRequestPriority.CONTROL,
        key="control",
    )

    old_future.cancel()

    # Submit the replacement before cancellation callbacks can run.
    new_future = queue.submit(
        "New temperature",
        new_control,
        HeatmiRequestPriority.CONTROL,
        key="control",
    )

    assert queue.pending_count == 1
    assert queue.contains_key("control")
    assert queue.statistics.cancelled == 1
    assert queue.statistics.deduplicated == 0

    with pytest.raises(asyncio.CancelledError):
        await old_future

    await asyncio.sleep(0)

    assert queue.pending_count == 1
    assert queue.contains_key("control")
    assert not new_future.done()

    release.set()

    await blocker

    assert await asyncio.wait_for(new_future, 2) == 40

    await queue.wait_idle(timeout=2)

    assert writes == [40]
    assert queue.statistics.submitted == 3
    assert queue.statistics.completed == 2
    assert queue.statistics.cancelled == 1
    assert not queue.contains_key("control")
    assert queue.is_running


@pytest.mark.asyncio
async def test_control_cancelled_before_worker_dispatch(blocked_queue):
    queue, release, blocker = blocked_queue

    writes = []

    async def control():
        writes.append(35)

    control_future = queue.submit(
        "Set temperature",
        control,
        HeatmiRequestPriority.CONTROL,
        key="control",
    )

    assert queue.pending_count == 1

    # Schedule the worker to resume before the cancellation callback.
    release.set()
    control_future.cancel()

    # No await between releasing the worker and cancelling the waiter.
    await blocker

    with pytest.raises(asyncio.CancelledError):
        await control_future

    await queue.wait_idle(timeout=2)

    assert writes == []
    assert queue.pending_count == 0
    assert queue.statistics.completed == 1
    assert queue.statistics.cancelled == 1
    assert not queue.contains_key("control")
    assert queue.is_running


@pytest.mark.asyncio
async def test_promoted_read_preserves_cancellation_policy(blocked_queue):
    queue, release, blocker = blocked_queue

    reads = []

    async def read():
        reads.append("Read")
        return 42

    first = queue.submit(
        "System status",
        read,
        HeatmiRequestPriority.SYSTEM_STATUS,
        key="system_status",
    )

    second = queue.submit(
        "Promoted system status",
        read,
        HeatmiRequestPriority.CONTROL,
        key="system_status",
    )

    assert queue.pending_count == 1
    assert queue.pending_requests[0].priority == HeatmiRequestPriority.CONTROL

    first.cancel()
    second.cancel()

    with pytest.raises(asyncio.CancelledError):
        await first

    with pytest.raises(asyncio.CancelledError):
        await second

    await asyncio.sleep(0)

    assert queue.pending_count == 1
    assert queue.contains_key("system_status")
    assert queue.statistics.cancelled == 0

    release.set()

    await blocker
    await queue.wait_idle(timeout=2)

    assert reads == ["Read"]
    assert queue.statistics.submitted == 2
    assert queue.statistics.completed == 2
    assert queue.statistics.cancelled == 0
    assert queue.statistics.deduplicated == 1
    assert not queue.contains_key("system_status")
    assert queue.is_running