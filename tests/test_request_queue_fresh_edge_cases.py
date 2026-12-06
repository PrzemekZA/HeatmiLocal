"""Edge case tests for fresh Heatmi request queue operations."""

import asyncio

import pytest
import pytest_asyncio

from custom_components.heatmi_local.heatmi.request_queue import (
    HeatmiRequestCancelledError,
    HeatmiRequestPriority as Priority,
    HeatmiRequestQueue,
    HeatmiRequestTimeoutError,
)


KEY = "parameter_group:0"


@pytest_asyncio.fixture
async def queue():
    queue = HeatmiRequestQueue()

    await queue.start()

    try:
        yield queue
    finally:
        await queue.stop()


@pytest.mark.asyncio
async def test_cancel_pending_fresh_read_by_key(queue):
    started = asyncio.Event()
    release = asyncio.Event()

    calls = []

    async def original_read():
        calls.append("original")
        started.set()
        await release.wait()
        return 30

    async def fresh_read():
        calls.append("fresh")
        return 35

    try:
        original = queue.submit(
            "Original read", original_read, Priority.MAIN_PARAMETERS, key=KEY,
        )

        await asyncio.wait_for(started.wait(), timeout=2)

        fresh = queue.submit(
            "Fresh read", fresh_read, Priority.EXTERNAL_CHANGE,
            key=KEY, require_fresh=True,
        )

        assert queue.cancel_pending_by_key(KEY)

        with pytest.raises(HeatmiRequestCancelledError):
            await fresh

        assert queue.pending_count == 0
        assert queue.contains_key(KEY)
        assert not queue.cancel_pending_by_key(KEY)

        regular = queue.submit(
            "Regular read", original_read, Priority.MANUAL_REFRESH, key=KEY,
        )

        assert queue.pending_count == 0

        release.set()

        assert await original == 30
        assert await regular == 30

        await queue.wait_idle(timeout=2)

        assert calls == ["original"]
        assert not queue.contains_key(KEY)
        assert queue.statistics.cancelled == 1

    finally:
        release.set()


@pytest.mark.asyncio
async def test_cancel_all_pending_fresh_reads(queue):
    started = asyncio.Event()
    release = asyncio.Event()

    calls = []

    async def original_read():
        calls.append("original")
        started.set()
        await release.wait()
        return 30

    async def fresh_read():
        calls.append("fresh")
        return 35

    try:
        original = queue.submit(
            "Original read", original_read, Priority.MAIN_PARAMETERS, key=KEY,
        )

        await asyncio.wait_for(started.wait(), timeout=2)

        fresh = queue.submit(
            "Fresh read", fresh_read, Priority.EXTERNAL_CHANGE,
            key=KEY, require_fresh=True,
        )

        other = queue.submit(
            "Other read", fresh_read, Priority.BACKGROUND,
            key="parameter_group:1",
        )

        assert queue.cancel_pending() == 2

        with pytest.raises(HeatmiRequestCancelledError):
            await fresh

        with pytest.raises(HeatmiRequestCancelledError):
            await other

        assert queue.pending_count == 0
        assert queue.contains_key(KEY)
        assert not queue.contains_key("parameter_group:1")

        replacement = queue.submit(
            "Replacement fresh read", fresh_read, Priority.EXTERNAL_CHANGE,
            key=KEY, require_fresh=True,
        )

        assert queue.pending_count == 1

        release.set()

        assert await original == 30
        assert await replacement == 35

        await queue.wait_idle(timeout=2)

        assert calls == ["original", "fresh"]
        assert not queue.contains_key(KEY)
        assert queue.statistics.cancelled == 2

    finally:
        release.set()


@pytest.mark.asyncio
async def test_active_read_failure_preserves_fresh_read(queue):
    started = asyncio.Event()
    release = asyncio.Event()

    calls = []

    async def original_read():
        calls.append("original")
        started.set()
        await release.wait()
        raise ValueError("Invalid response")

    async def fresh_read():
        calls.append("fresh")
        return 35

    try:
        original = queue.submit(
            "Original read", original_read, Priority.MAIN_PARAMETERS, key=KEY,
        )

        await asyncio.wait_for(started.wait(), timeout=2)

        fresh = queue.submit(
            "Fresh read", fresh_read, Priority.EXTERNAL_CHANGE,
            key=KEY, require_fresh=True,
        )

        release.set()

        with pytest.raises(ValueError, match="Invalid response"):
            await original

        assert await fresh == 35

        await queue.wait_idle(timeout=2)

        assert calls == ["original", "fresh"]
        assert queue.statistics.failed == 1
        assert queue.statistics.completed == 1
        assert not queue.contains_key(KEY)
        assert queue.is_running

    finally:
        release.set()


@pytest.mark.asyncio
async def test_active_read_timeout_preserves_fresh_read(queue):
    started = asyncio.Event()
    release = asyncio.Event()

    calls = []

    async def original_read():
        calls.append("original")
        started.set()
        await release.wait()
        return 30

    async def fresh_read():
        calls.append("fresh")
        return 35

    try:
        original = queue.submit(
            "Original read", original_read, Priority.MAIN_PARAMETERS,
            key=KEY, timeout=0.2,
        )

        await asyncio.wait_for(started.wait(), timeout=2)

        fresh = queue.submit(
            "Fresh read", fresh_read, Priority.EXTERNAL_CHANGE,
            key=KEY, require_fresh=True,
        )

        with pytest.raises(HeatmiRequestTimeoutError):
            await original

        assert await fresh == 35

        await queue.wait_idle(timeout=2)

        assert calls == ["original", "fresh"]
        assert queue.statistics.timed_out == 1
        assert queue.statistics.completed == 1
        assert not queue.contains_key(KEY)
        assert queue.is_running

    finally:
        release.set()


@pytest.mark.asyncio
async def test_cancelled_fresh_read_waiter_preserves_operation(queue):
    started = asyncio.Event()
    release = asyncio.Event()

    calls = []

    async def original_read():
        calls.append("original")
        started.set()
        await release.wait()
        return 30

    async def fresh_read():
        calls.append("fresh")
        return 35

    try:
        original = queue.submit(
            "Original read", original_read, Priority.MAIN_PARAMETERS, key=KEY,
        )

        await asyncio.wait_for(started.wait(), timeout=2)

        fresh = queue.submit(
            "Fresh read", fresh_read, Priority.EXTERNAL_CHANGE,
            key=KEY, require_fresh=True,
        )

        fresh.cancel()

        with pytest.raises(asyncio.CancelledError):
            await fresh

        await asyncio.sleep(0)

        assert queue.pending_count == 1
        assert queue.contains_key(KEY)

        replacement = queue.submit(
            "Replacement waiter", fresh_read, Priority.EXTERNAL_CHANGE,
            key=KEY, require_fresh=True,
        )

        assert queue.pending_count == 1

        release.set()

        assert await original == 30
        assert await replacement == 35

        await queue.wait_idle(timeout=2)

        assert calls == ["original", "fresh"]
        assert queue.statistics.completed == 2
        assert queue.statistics.cancelled == 0
        assert not queue.contains_key(KEY)

    finally:
        release.set()


@pytest.mark.asyncio
async def test_stop_cancels_active_and_pending_fresh_read(queue):
    started = asyncio.Event()
    release = asyncio.Event()

    calls = []

    async def original_read():
        calls.append("original")
        started.set()
        await release.wait()
        return 30

    async def fresh_read():
        calls.append("fresh")
        return 35

    try:
        original = queue.submit(
            "Original read", original_read, Priority.MAIN_PARAMETERS, key=KEY,
        )

        await asyncio.wait_for(started.wait(), timeout=2)

        fresh = queue.submit(
            "Fresh read", fresh_read, Priority.EXTERNAL_CHANGE,
            key=KEY, require_fresh=True,
        )

        await asyncio.wait_for(queue.stop(), timeout=2)

        with pytest.raises(HeatmiRequestCancelledError):
            await original

        with pytest.raises(HeatmiRequestCancelledError):
            await fresh

        assert calls == ["original"]
        assert queue.statistics.cancelled == 2
        assert queue.pending_count == 0
        assert queue.active_request is None
        assert not queue.contains_key(KEY)
        assert not queue.is_running
        assert queue.is_idle

    finally:
        release.set()


@pytest.mark.asyncio
async def test_restart_after_cancelled_fresh_read(queue):
    started = asyncio.Event()
    release = asyncio.Event()

    calls = []

    async def original_read():
        calls.append("original")
        started.set()
        await release.wait()
        return 30

    async def old_fresh_read():
        calls.append("old fresh")
        return 35

    async def new_fresh_read():
        calls.append("new fresh")
        return 40

    try:
        original = queue.submit(
            "Original read", original_read, Priority.MAIN_PARAMETERS, key=KEY,
        )

        await asyncio.wait_for(started.wait(), timeout=2)

        old_fresh = queue.submit(
            "Old fresh read", old_fresh_read, Priority.EXTERNAL_CHANGE,
            key=KEY, require_fresh=True,
        )

        await asyncio.wait_for(queue.stop(), timeout=2)

        with pytest.raises(HeatmiRequestCancelledError):
            await original

        with pytest.raises(HeatmiRequestCancelledError):
            await old_fresh

        assert not queue.contains_key(KEY)

        await queue.start()

        result = await asyncio.wait_for(
            queue.execute(
                "New fresh read", new_fresh_read, Priority.EXTERNAL_CHANGE,
                key=KEY, require_fresh=True,
            ),
            timeout=2,
        )

        assert result == 40

        await queue.wait_idle(timeout=2)

        assert calls == ["original", "new fresh"]
        assert queue.statistics.cancelled == 2
        assert queue.statistics.completed == 1
        assert not queue.contains_key(KEY)
        assert queue.is_running

    finally:
        release.set()