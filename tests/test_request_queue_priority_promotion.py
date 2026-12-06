"""Regression tests for deduplicated request priority promotion."""

import asyncio

import pytest

from custom_components.heatmi_local.heatmi.request_queue import (
    HeatmiRequestPriority as Priority,
    HeatmiRequestQueue,
)


@pytest.mark.asyncio
async def test_pending_priority_promotion():
    queue = HeatmiRequestQueue()
    await queue.start()
    started = asyncio.Event()
    release = asyncio.Event()
    order = []

    async def blocker():
        started.set()
        await release.wait()

    async def record(name):
        order.append(name)
        return name

    try:
        active = queue.submit("blocker", blocker, Priority.BACKGROUND)
        await asyncio.wait_for(started.wait(), 2)
        original = queue.submit("group", lambda: record("group"), Priority.BACKGROUND, key="group")
        peer = queue.submit("peer", lambda: record("peer"), Priority.MANUAL_REFRESH)
        system = queue.submit("system", lambda: record("system"), Priority.SYSTEM_STATUS)
        promoted = queue.submit("group", lambda: record("duplicate"), Priority.MANUAL_REFRESH, key="group")
        lower = queue.submit("group", lambda: record("duplicate"), Priority.BACKGROUND, key="group")

        assert queue.pending_count == 3
        assert [r.name for r in queue.pending_requests] == ["group", "peer", "system"]
        assert queue.pending_requests[0].priority == Priority.MANUAL_REFRESH
        release.set()
        results = await asyncio.wait_for(asyncio.gather(active, original, peer, system, promoted, lower), 2)
        assert results == [None, "group", "peer", "system", "group", "group"]
        assert order == ["group", "peer", "system"]
        assert queue.statistics.submitted == 4
        assert queue.statistics.completed == 4
        assert queue.statistics.deduplicated == 2
    finally:
        release.set()
        await queue.stop()


@pytest.mark.asyncio
async def test_active_request_priority_is_not_changed():
    queue = HeatmiRequestQueue()
    await queue.start()
    started = asyncio.Event()
    release = asyncio.Event()
    calls = []

    async def operation():
        calls.append("original")
        started.set()
        await release.wait()
        return 42

    try:
        original = queue.submit("group", operation, Priority.BACKGROUND, key="group")
        await asyncio.wait_for(started.wait(), 2)
        duplicate = queue.submit("group", operation, Priority.CONTROL, key="group")
        assert queue.active_request.priority == Priority.BACKGROUND
        assert queue.pending_count == 0
        release.set()
        assert await asyncio.wait_for(asyncio.gather(original, duplicate), 2) == [42, 42]
        assert calls == ["original"]
    finally:
        release.set()
        await queue.stop()
