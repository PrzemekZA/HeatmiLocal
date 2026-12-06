"""Tests for fresh reads in the Heatmi request queue."""

import asyncio

import pytest
import pytest_asyncio

from custom_components.heatmi_local.heatmi.request_queue import (
    HeatmiRequestPriority as Priority,
    HeatmiRequestQueue,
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
async def test_fresh_read_without_existing_request(queue):
    calls = []

    async def read():
        calls.append("read")
        return 35

    result = await queue.execute(
        "Fresh read", read, Priority.EXTERNAL_CHANGE,
        key=KEY, require_fresh=True,
    )

    assert result == 35
    assert calls == ["read"]
    assert queue.statistics.completed == 1


@pytest.mark.asyncio
async def test_fresh_read_deduplicates_pending_request(queue):
    started = asyncio.Event()
    release = asyncio.Event()

    calls = []

    async def blocker():
        started.set()
        await release.wait()

    async def read():
        calls.append("read")
        return 35

    try:
        blocking = queue.submit("Blocker", blocker, Priority.CONTROL)

        await started.wait()

        scheduled = queue.submit(
            "Scheduled read", read, Priority.MAIN_PARAMETERS, key=KEY,
        )

        fresh = queue.submit(
            "Fresh read", read, Priority.EXTERNAL_CHANGE,
            key=KEY, require_fresh=True,
        )

        assert queue.pending_count == 1
        assert queue.pending_requests[0].priority == Priority.EXTERNAL_CHANGE

        release.set()

        await blocking

        assert await scheduled == 35
        assert await fresh == 35

        assert calls == ["read"]
        assert queue.statistics.deduplicated == 1

    finally:
        release.set()


@pytest.mark.asyncio
async def test_fresh_read_does_not_join_active_request(queue):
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

        await started.wait()

        fresh = queue.submit(
            "Fresh read", fresh_read, Priority.EXTERNAL_CHANGE,
            key=KEY, require_fresh=True,
        )

        assert queue.pending_count == 1

        release.set()

        assert await original == 30
        assert await fresh == 35

        assert calls == ["original", "fresh"]

        await queue.wait_idle(timeout=1)

        assert not queue.contains_key(KEY)
        assert queue.statistics.completed == 2

    finally:
        release.set()


@pytest.mark.asyncio
async def test_multiple_fresh_reads_share_pending_request(queue):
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

        await started.wait()

        fresh_requests = [
            queue.submit(
                f"Fresh read {index}", fresh_read, Priority.EXTERNAL_CHANGE,
                key=KEY, require_fresh=True,
            )
            for index in range(10)
        ]

        assert queue.pending_count == 1

        release.set()

        assert await original == 30

        results = await asyncio.gather(*fresh_requests)

        assert results == [35] * 10
        assert calls == ["original", "fresh"]

        assert queue.statistics.completed == 2
        assert queue.statistics.deduplicated == 9

    finally:
        release.set()


@pytest.mark.asyncio
async def test_regular_read_still_joins_active_request(queue):
    started = asyncio.Event()
    release = asyncio.Event()

    calls = []

    async def read():
        calls.append("read")
        started.set()
        await release.wait()
        return 30

    try:
        original = queue.submit(
            "Original read", read, Priority.MAIN_PARAMETERS, key=KEY,
        )

        await started.wait()

        regular = queue.submit(
            "Regular read", read, Priority.MANUAL_REFRESH, key=KEY,
        )

        assert queue.pending_count == 0

        release.set()

        assert await original == 30
        assert await regular == 30

        assert calls == ["read"]
        assert queue.statistics.deduplicated == 1

    finally:
        release.set()


@pytest.mark.asyncio
async def test_regular_read_joins_pending_fresh_request(queue):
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

        await started.wait()

        fresh = queue.submit(
            "Fresh read", fresh_read, Priority.EXTERNAL_CHANGE,
            key=KEY, require_fresh=True,
        )

        regular = queue.submit(
            "Regular read", fresh_read, Priority.MANUAL_REFRESH, key=KEY,
        )

        assert queue.pending_count == 1

        release.set()

        assert await original == 30
        assert await fresh == 35
        assert await regular == 35

        assert calls == ["original", "fresh"]
        assert queue.statistics.deduplicated == 1

    finally:
        release.set()


@pytest.mark.asyncio
async def test_fresh_request_can_be_promoted(queue):
    started = asyncio.Event()
    release = asyncio.Event()

    async def original_read():
        started.set()
        await release.wait()
        return 30

    async def fresh_read():
        return 35

    try:
        original = queue.submit(
            "Original read", original_read, Priority.MAIN_PARAMETERS, key=KEY,
        )

        await started.wait()

        first = queue.submit(
            "Fresh background read", fresh_read, Priority.BACKGROUND,
            key=KEY, require_fresh=True,
        )

        second = queue.submit(
            "External change", fresh_read, Priority.EXTERNAL_CHANGE,
            key=KEY, require_fresh=True,
        )

        assert queue.pending_count == 1
        assert queue.pending_requests[0].priority == Priority.EXTERNAL_CHANGE

        release.set()

        assert await original == 30
        assert await first == 35
        assert await second == 35

    finally:
        release.set()


@pytest.mark.asyncio
async def test_control_precedes_pending_fresh_read(queue):
    started = asyncio.Event()
    release = asyncio.Event()

    calls = []

    async def original_read():
        calls.append("original")
        started.set()
        await release.wait()

    async def fresh_read():
        calls.append("fresh")

    async def control():
        calls.append("control")

    try:
        original = queue.submit(
            "Original read", original_read, Priority.MAIN_PARAMETERS, key=KEY,
        )

        await started.wait()

        fresh = queue.submit(
            "Fresh read", fresh_read, Priority.EXTERNAL_CHANGE,
            key=KEY, require_fresh=True,
        )

        command = queue.submit(
            "Control command", control, Priority.CONTROL,
        )

        assert queue.pending_count == 2

        release.set()

        await asyncio.gather(original, fresh, command)

        assert calls == ["original", "control", "fresh"]

    finally:
        release.set()


@pytest.mark.asyncio
async def test_new_fresh_read_during_active_fresh_read(queue):
    first_started = asyncio.Event()
    first_release = asyncio.Event()

    second_started = asyncio.Event()
    second_release = asyncio.Event()

    calls = []

    async def first_read():
        calls.append("first")
        first_started.set()
        await first_release.wait()
        return 30

    async def second_read():
        calls.append("second")
        second_started.set()
        await second_release.wait()
        return 35

    async def third_read():
        calls.append("third")
        return 40

    try:
        first = queue.submit(
            "First read", first_read, Priority.MAIN_PARAMETERS, key=KEY,
        )

        await first_started.wait()

        second = queue.submit(
            "Second read", second_read, Priority.EXTERNAL_CHANGE,
            key=KEY, require_fresh=True,
        )

        first_release.set()

        await second_started.wait()

        assert await first == 30
        assert queue.contains_key(KEY)

        third = queue.submit(
            "Third read", third_read, Priority.EXTERNAL_CHANGE,
            key=KEY, require_fresh=True,
        )

        assert queue.pending_count == 1

        second_release.set()

        assert await second == 35
        assert await third == 40

        assert calls == ["first", "second", "third"]

        await queue.wait_idle(timeout=1)

        assert not queue.contains_key(KEY)
        assert queue.statistics.completed == 3

    finally:
        first_release.set()
        second_release.set()