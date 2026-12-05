"""Tests for the Heatmi asynchronous request queue."""

import asyncio

import pytest
import pytest_asyncio

from custom_components.heatmi_local.heatmi.request_queue import (
    HeatmiRequestCancelledError,
    HeatmiRequestPriority,
    HeatmiRequestQueue,
    HeatmiRequestQueueError,
    HeatmiRequestQueueStoppedError,
    HeatmiRequestTimeoutError,
)


async def return_value(value):
    return value


async def raise_error():
    raise RuntimeError("Test operation failed.")


@pytest_asyncio.fixture
async def queue():

    result = HeatmiRequestQueue()

    await result.start()

    try:

        yield result

    finally:

        await result.stop()


def test_initial_state():

    queue = HeatmiRequestQueue()

    assert not queue.is_running
    assert not queue.is_busy
    assert queue.is_idle
    assert queue.pending_count == 0
    assert queue.active_request is None
    assert queue.pending_requests == ()

    assert queue.statistics.submitted == 0
    assert queue.statistics.completed == 0
    assert queue.statistics.failed == 0
    assert queue.statistics.cancelled == 0
    assert queue.statistics.timed_out == 0
    assert queue.statistics.deduplicated == 0


def test_priority_order():

    assert list(HeatmiRequestPriority) == [
        HeatmiRequestPriority.CONTROL,
        HeatmiRequestPriority.CONFIRMATION,
        HeatmiRequestPriority.EXTERNAL_CHANGE,
        HeatmiRequestPriority.MANUAL_REFRESH,
        HeatmiRequestPriority.SYSTEM_STATUS,
        HeatmiRequestPriority.MODULE_STATUS,
        HeatmiRequestPriority.MAIN_PARAMETERS,
        HeatmiRequestPriority.BACKGROUND,
    ]

    assert [
        int(priority)
        for priority in HeatmiRequestPriority
    ] == list(range(8))


@pytest.mark.asyncio
async def test_start_and_stop():

    queue = HeatmiRequestQueue()

    await queue.start()

    assert queue.is_running

    await queue.stop()

    assert not queue.is_running
    assert queue.is_idle


@pytest.mark.asyncio
async def test_start_twice(queue):

    await queue.start()

    assert queue.is_running

    result = await queue.execute(
        "Test",
        lambda: return_value(10),
    )

    assert result == 10


@pytest.mark.asyncio
async def test_stop_twice(queue):

    await queue.stop()
    await queue.stop()

    assert not queue.is_running
    assert queue.is_idle


@pytest.mark.asyncio
async def test_stop_before_start():

    queue = HeatmiRequestQueue()

    await queue.stop()

    assert not queue.is_running


@pytest.mark.asyncio
async def test_submit_when_stopped():

    queue = HeatmiRequestQueue()

    with pytest.raises(HeatmiRequestQueueStoppedError):

        queue.submit(
            "Test",
            lambda: return_value(10),
        )


@pytest.mark.asyncio
async def test_execute_when_stopped():

    queue = HeatmiRequestQueue()

    with pytest.raises(HeatmiRequestQueueStoppedError):

        await queue.execute(
            "Test",
            lambda: return_value(10),
        )


@pytest.mark.asyncio
async def test_submit_result(queue):

    future = queue.submit(
        "Test",
        lambda: return_value(42),
    )

    assert await future == 42

    assert queue.statistics.submitted == 1
    assert queue.statistics.completed == 1


@pytest.mark.asyncio
async def test_execute_result(queue):

    result = await queue.execute(
        "Test",
        lambda: return_value("OK"),
    )

    assert result == "OK"


@pytest.mark.asyncio
async def test_priority_execution(queue):

    order = []

    async def operation(value):

        order.append(value)

        return value

    futures = []

    for priority in reversed(list(HeatmiRequestPriority)):

        futures.append(
            queue.submit(
                priority.name,
                lambda p=priority: operation(p),
                priority,
            )
        )

    await asyncio.gather(*futures)

    assert order == list(HeatmiRequestPriority)


@pytest.mark.asyncio
async def test_fifo_for_same_priority(queue):

    order = []

    async def operation(value):

        order.append(value)

        return value

    futures = [
        queue.submit(
            f"Request {index}",
            lambda i=index: operation(i),
            HeatmiRequestPriority.SYSTEM_STATUS,
        )
        for index in range(10)
    ]

    await asyncio.gather(*futures)

    assert order == list(range(10))


@pytest.mark.asyncio
async def test_priority_and_fifo(queue):

    order = []

    async def operation(name):

        order.append(name)

    requests = [
        ("Background 1", HeatmiRequestPriority.BACKGROUND),
        ("Control 1", HeatmiRequestPriority.CONTROL),
        ("System 1", HeatmiRequestPriority.SYSTEM_STATUS),
        ("Control 2", HeatmiRequestPriority.CONTROL),
        ("Background 2", HeatmiRequestPriority.BACKGROUND),
        ("System 2", HeatmiRequestPriority.SYSTEM_STATUS),
    ]

    futures = [
        queue.submit(
            name,
            lambda n=name: operation(n),
            priority,
        )
        for name, priority in requests
    ]

    await asyncio.gather(*futures)

    assert order == [
        "Control 1",
        "Control 2",
        "System 1",
        "System 2",
        "Background 1",
        "Background 2",
    ]


@pytest.mark.asyncio
async def test_only_one_operation_at_a_time(queue):

    active = 0
    maximum_active = 0

    async def operation():

        nonlocal active, maximum_active

        active += 1

        maximum_active = max(maximum_active, active)

        try:

            await asyncio.sleep(0)

        finally:

            active -= 1

    futures = [
        queue.submit(
            f"Request {index}",
            operation,
        )
        for index in range(20)
    ]

    await asyncio.gather(*futures)

    assert maximum_active == 1


@pytest.mark.asyncio
async def test_active_request_not_preempted(queue):

    started = asyncio.Event()
    release = asyncio.Event()

    order = []

    async def background():

        order.append("Background started")

        started.set()

        await release.wait()

        order.append("Background completed")

    async def control():

        order.append("Control")

    background_future = queue.submit(
        "Background",
        background,
        HeatmiRequestPriority.BACKGROUND,
    )

    await started.wait()

    control_future = queue.submit(
        "Control",
        control,
        HeatmiRequestPriority.CONTROL,
    )

    await asyncio.sleep(0)

    assert order == ["Background started"]

    release.set()

    await asyncio.gather(
        background_future,
        control_future,
    )

    assert order == [
        "Background started",
        "Background completed",
        "Control",
    ]


@pytest.mark.asyncio
async def test_active_request_information(queue):

    started = asyncio.Event()
    release = asyncio.Event()

    async def operation():

        started.set()

        await release.wait()

    future = queue.submit(
        "System status",
        operation,
        HeatmiRequestPriority.SYSTEM_STATUS,
        key="system_status",
    )

    await started.wait()

    assert queue.is_busy
    assert not queue.is_idle

    info = queue.active_request

    assert info.name == "System status"
    assert info.key == "system_status"

    assert info.priority == (
        HeatmiRequestPriority.SYSTEM_STATUS
    )

    release.set()

    await future

    assert queue.active_request is None
    assert queue.is_idle


@pytest.mark.asyncio
async def test_pending_request_information(queue):

    first = queue.submit(
        "Background",
        lambda: return_value(1),
        HeatmiRequestPriority.BACKGROUND,
    )

    second = queue.submit(
        "Control",
        lambda: return_value(2),
        HeatmiRequestPriority.CONTROL,
    )

    assert queue.pending_count == 2

    assert [
        request.name
        for request in queue.pending_requests
    ] == ["Control", "Background"]

    await asyncio.gather(first, second)


@pytest.mark.asyncio
async def test_deduplicate_pending_requests(queue):

    calls = 0

    async def operation():

        nonlocal calls

        calls += 1

        return 42

    first = queue.submit(
        "System status",
        operation,
        key="system_status",
    )

    second = queue.submit(
        "System status duplicate",
        operation,
        key="system_status",
    )

    assert queue.pending_count == 1

    results = await asyncio.gather(first, second)

    assert results == [42, 42]
    assert calls == 1

    assert queue.statistics.submitted == 1
    assert queue.statistics.deduplicated == 1


@pytest.mark.asyncio
async def test_deduplicate_active_request(queue):

    started = asyncio.Event()
    release = asyncio.Event()

    calls = 0

    async def operation():

        nonlocal calls

        calls += 1

        started.set()

        await release.wait()

        return 10

    first = queue.submit(
        "System status",
        operation,
        key="system_status",
    )

    await started.wait()

    second = queue.submit(
        "Duplicate",
        operation,
        key="system_status",
    )

    assert queue.pending_count == 0
    assert queue.contains_key("system_status")

    release.set()

    assert await asyncio.gather(first, second) == [10, 10]

    assert calls == 1
    assert not queue.contains_key("system_status")


@pytest.mark.asyncio
async def test_key_reusable_after_completion(queue):

    for value in (10, 20, 30):

        result = await queue.execute(
            "System status",
            lambda v=value: return_value(v),
            key="system_status",
        )

        assert result == value

    assert queue.statistics.completed == 3
    assert queue.statistics.deduplicated == 0


@pytest.mark.asyncio
async def test_requests_without_key_not_deduplicated(queue):

    calls = 0

    async def operation():

        nonlocal calls

        calls += 1

    first = queue.submit("Control", operation)
    second = queue.submit("Control", operation)

    await asyncio.gather(first, second)

    assert calls == 2
    assert queue.statistics.deduplicated == 0


@pytest.mark.asyncio
async def test_different_keys_not_deduplicated(queue):

    first = queue.submit(
        "System",
        lambda: return_value(1),
        key="system",
    )

    second = queue.submit(
        "Module",
        lambda: return_value(2),
        key="module",
    )

    assert await asyncio.gather(first, second) == [1, 2]

    assert queue.statistics.completed == 2


@pytest.mark.asyncio
async def test_cancelled_waiter_does_not_cancel_shared_request(queue):

    started = asyncio.Event()
    release = asyncio.Event()

    async def operation():

        started.set()

        await release.wait()

        return 42

    first = queue.submit(
        "System",
        operation,
        key="system",
    )

    second = queue.submit(
        "System duplicate",
        operation,
        key="system",
    )

    await started.wait()

    first.cancel()

    with pytest.raises(asyncio.CancelledError):

        await first

    release.set()

    assert await second == 42

    assert queue.statistics.completed == 1
    assert queue.statistics.cancelled == 0


@pytest.mark.asyncio
async def test_operation_exception(queue):

    with pytest.raises(RuntimeError, match="Test operation failed"):

        await queue.execute(
            "Failing operation",
            raise_error,
        )

    assert queue.statistics.failed == 1
    assert queue.is_running


@pytest.mark.asyncio
async def test_worker_continues_after_failure(queue):

    failed = queue.submit(
        "Failing operation",
        raise_error,
    )

    successful = queue.submit(
        "Successful operation",
        lambda: return_value(42),
    )

    with pytest.raises(RuntimeError):

        await failed

    assert await successful == 42

    assert queue.statistics.failed == 1
    assert queue.statistics.completed == 1


@pytest.mark.asyncio
async def test_failed_request_key_released(queue):

    with pytest.raises(RuntimeError):

        await queue.execute(
            "Failing operation",
            raise_error,
            key="test",
        )

    assert not queue.contains_key("test")

    assert await queue.execute(
        "Successful operation",
        lambda: return_value(42),
        key="test",
    ) == 42


@pytest.mark.asyncio
async def test_request_timeout(queue):

    never = asyncio.Event()

    with pytest.raises(HeatmiRequestTimeoutError):

        await queue.execute(
            "Timeout operation",
            never.wait,
            timeout=0.01,
        )

    assert queue.statistics.timed_out == 1
    assert queue.statistics.failed == 0
    assert queue.is_running


@pytest.mark.asyncio
async def test_timeout_cancels_operation(queue):

    never = asyncio.Event()
    finished = asyncio.Event()

    async def operation():

        try:

            await never.wait()

        finally:

            finished.set()

    with pytest.raises(HeatmiRequestTimeoutError):

        await queue.execute(
            "Timeout operation",
            operation,
            timeout=0.01,
        )

    assert finished.is_set()


@pytest.mark.asyncio
async def test_operation_timeout_error_is_not_queue_timeout(queue):

    async def operation():

        raise TimeoutError("Device timeout")

    with pytest.raises(TimeoutError, match="Device timeout"):

        await queue.execute(
            "Device operation",
            operation,
            timeout=10,
        )

    assert queue.statistics.failed == 1
    assert queue.statistics.timed_out == 0


@pytest.mark.asyncio
async def test_worker_continues_after_timeout(queue):

    never = asyncio.Event()

    first = queue.submit(
        "Timeout operation",
        never.wait,
        timeout=0.01,
    )

    second = queue.submit(
        "Successful operation",
        lambda: return_value(42),
    )

    with pytest.raises(HeatmiRequestTimeoutError):

        await first

    assert await second == 42


@pytest.mark.asyncio
async def test_timeout_key_released(queue):

    never = asyncio.Event()

    with pytest.raises(HeatmiRequestTimeoutError):

        await queue.execute(
            "Timeout operation",
            never.wait,
            key="test",
            timeout=0.01,
        )

    assert not queue.contains_key("test")


@pytest.mark.asyncio
async def test_timeout_excludes_waiting_time(queue):

    started = asyncio.Event()
    release = asyncio.Event()

    async def blocking_operation():

        started.set()

        await release.wait()

    first = queue.submit(
        "Blocking operation",
        blocking_operation,
    )

    await started.wait()

    second = queue.submit(
        "Queued operation",
        lambda: return_value(42),
        timeout=0.01,
    )

    await asyncio.sleep(0.03)

    assert not second.done()

    release.set()

    await first

    assert await second == 42


@pytest.mark.asyncio
async def test_cancel_all_pending(queue):

    first = queue.submit(
        "Request 1",
        lambda: return_value(1),
        key="request1",
    )

    second = queue.submit(
        "Request 2",
        lambda: return_value(2),
        key="request2",
    )

    assert queue.cancel_pending() == 2

    with pytest.raises(HeatmiRequestCancelledError):

        await first

    with pytest.raises(HeatmiRequestCancelledError):

        await second

    assert queue.pending_count == 0
    assert queue.is_idle
    assert queue.is_running

    assert not queue.contains_key("request1")
    assert not queue.contains_key("request2")

    assert queue.statistics.cancelled == 2


@pytest.mark.asyncio
async def test_cancel_pending_preserves_active_request(queue):

    started = asyncio.Event()
    release = asyncio.Event()

    async def operation():

        started.set()

        await release.wait()

        return 42

    active = queue.submit(
        "Active operation",
        operation,
    )

    await started.wait()

    pending = queue.submit(
        "Pending operation",
        lambda: return_value(10),
    )

    assert queue.cancel_pending() == 1

    with pytest.raises(HeatmiRequestCancelledError):

        await pending

    assert not active.done()
    assert queue.is_busy

    release.set()

    assert await active == 42


@pytest.mark.asyncio
async def test_cancel_pending_by_key(queue):

    first = queue.submit(
        "First",
        lambda: return_value(1),
        key="first",
    )

    second = queue.submit(
        "Second",
        lambda: return_value(2),
        key="second",
    )

    assert queue.cancel_pending_by_key("first")

    with pytest.raises(HeatmiRequestCancelledError):

        await first

    assert await second == 2

    assert not queue.contains_key("first")


@pytest.mark.asyncio
async def test_cancel_unknown_key(queue):

    assert not queue.cancel_pending_by_key("unknown")


@pytest.mark.asyncio
async def test_cannot_cancel_active_by_key(queue):

    started = asyncio.Event()
    release = asyncio.Event()

    async def operation():

        started.set()

        await release.wait()

    future = queue.submit(
        "Active",
        operation,
        key="active",
    )

    await started.wait()

    assert not queue.cancel_pending_by_key("active")

    release.set()

    await future


@pytest.mark.asyncio
async def test_stop_cancels_active_request(queue):

    started = asyncio.Event()
    finished = asyncio.Event()

    never = asyncio.Event()

    async def operation():

        started.set()

        try:

            await never.wait()

        finally:

            finished.set()

    future = queue.submit(
        "Active operation",
        operation,
        key="active",
    )

    await started.wait()

    await queue.stop()

    with pytest.raises(HeatmiRequestCancelledError):

        await future

    assert finished.is_set()
    assert not queue.is_running
    assert queue.is_idle
    assert not queue.contains_key("active")


@pytest.mark.asyncio
async def test_stop_cancels_pending_requests(queue):

    first = queue.submit(
        "First",
        lambda: return_value(1),
    )

    second = queue.submit(
        "Second",
        lambda: return_value(2),
    )

    await queue.stop()

    with pytest.raises(HeatmiRequestCancelledError):

        await first

    with pytest.raises(HeatmiRequestCancelledError):

        await second

    assert queue.statistics.cancelled == 2


@pytest.mark.asyncio
async def test_restart_does_not_replay_control_requests(queue):

    calls = []

    async def control():

        calls.append("Control")

    future = queue.submit(
        "Control",
        control,
        HeatmiRequestPriority.CONTROL,
    )

    await queue.stop()

    with pytest.raises(HeatmiRequestCancelledError):

        await future

    await queue.start()

    await queue.execute(
        "New operation",
        lambda: return_value(42),
    )

    assert calls == []
    assert queue.is_running


@pytest.mark.asyncio
async def test_restart_allows_key_reuse(queue):

    future = queue.submit(
        "Old request",
        lambda: return_value(1),
        key="test",
    )

    await queue.stop()

    with pytest.raises(HeatmiRequestCancelledError):

        await future

    await queue.start()

    result = await queue.execute(
        "New request",
        lambda: return_value(2),
        key="test",
    )

    assert result == 2


@pytest.mark.asyncio
async def test_wait_idle_empty_queue(queue):

    await queue.wait_idle(timeout=1)

    assert queue.is_idle


@pytest.mark.asyncio
async def test_wait_idle_with_pending_requests(queue):

    futures = [
        queue.submit(
            f"Request {index}",
            lambda i=index: return_value(i),
        )
        for index in range(10)
    ]

    await queue.wait_idle(timeout=1)

    assert queue.is_idle

    assert all(future.done() for future in futures)

    assert await asyncio.gather(*futures) == list(range(10))


@pytest.mark.asyncio
async def test_wait_idle_timeout(queue):

    started = asyncio.Event()
    release = asyncio.Event()

    async def operation():

        started.set()

        await release.wait()

    future = queue.submit(
        "Blocking operation",
        operation,
    )

    await started.wait()

    with pytest.raises(TimeoutError):

        await queue.wait_idle(timeout=0.01)

    assert queue.is_busy

    release.set()

    await future


@pytest.mark.asyncio
async def test_nested_queue_operation_rejected(queue):

    async def operation():

        await queue.execute(
            "Nested operation",
            lambda: return_value(42),
        )

    with pytest.raises(HeatmiRequestQueueError):

        await queue.execute(
            "Outer operation",
            operation,
        )

    assert queue.is_running


@pytest.mark.asyncio
async def test_worker_cannot_stop_itself(queue):

    async def operation():

        await queue.stop()

    with pytest.raises(HeatmiRequestQueueError):

        await queue.execute(
            "Stop operation",
            operation,
        )

    assert queue.is_running


@pytest.mark.asyncio
async def test_worker_cannot_wait_for_itself(queue):

    async def operation():

        await queue.wait_idle()

    with pytest.raises(HeatmiRequestQueueError):

        await queue.execute(
            "Wait operation",
            operation,
        )

    assert queue.is_running


@pytest.mark.asyncio
async def test_control_and_confirmation_are_atomic(queue):

    order = []

    started = asyncio.Event()
    release = asyncio.Event()

    async def control_and_confirmation():

        order.append("Write")

        started.set()

        await release.wait()

        order.append("Confirmation")

        return True

    async def second_control():

        order.append("Second write")

    first = queue.submit(
        "Write and confirm",
        control_and_confirmation,
        HeatmiRequestPriority.CONTROL,
    )

    await started.wait()

    second = queue.submit(
        "Second control",
        second_control,
        HeatmiRequestPriority.CONTROL,
    )

    release.set()

    await asyncio.gather(first, second)

    assert order == [
        "Write",
        "Confirmation",
        "Second write",
    ]


@pytest.mark.asyncio
async def test_operation_cancelled_error(queue):

    async def operation():

        raise asyncio.CancelledError()

    with pytest.raises(HeatmiRequestCancelledError):

        await queue.execute(
            "Cancelled operation",
            operation,
        )

    assert queue.is_running
    assert queue.statistics.cancelled == 1


@pytest.mark.parametrize("name", ["", " ", None, 123])
@pytest.mark.asyncio
async def test_invalid_request_name(queue, name):

    with pytest.raises(ValueError):

        queue.submit(
            name,
            lambda: return_value(1),
        )


@pytest.mark.parametrize("key", ["", " ", 123])
@pytest.mark.asyncio
async def test_invalid_request_key(queue, key):

    with pytest.raises(ValueError):

        queue.submit(
            "Test",
            lambda: return_value(1),
            key=key,
        )


@pytest.mark.parametrize("priority", [-1, 8, 100, True])
@pytest.mark.asyncio
async def test_invalid_priority(queue, priority):

    with pytest.raises(ValueError):

        queue.submit(
            "Test",
            lambda: return_value(1),
            priority,
        )


@pytest.mark.parametrize(
    "timeout",
    [0, -1, float("inf"), float("nan")],
)
@pytest.mark.asyncio
async def test_invalid_timeout(queue, timeout):

    with pytest.raises(ValueError):

        queue.submit(
            "Test",
            lambda: return_value(1),
            timeout=timeout,
        )


@pytest.mark.asyncio
async def test_invalid_operation(queue):

    with pytest.raises(TypeError):

        queue.submit(
            "Test",
            None,
        )


@pytest.mark.asyncio
async def test_statistics(queue):

    first = queue.submit(
        "Successful",
        lambda: return_value(42),
        key="success",
    )

    duplicate = queue.submit(
        "Duplicate",
        lambda: return_value(100),
        key="success",
    )

    assert await asyncio.gather(first, duplicate) == [42, 42]

    with pytest.raises(RuntimeError):

        await queue.execute(
            "Failed",
            raise_error,
        )

    never = asyncio.Event()

    with pytest.raises(HeatmiRequestTimeoutError):

        await queue.execute(
            "Timed out",
            never.wait,
            timeout=0.01,
        )

    cancelled = queue.submit(
        "Cancelled",
        lambda: return_value(10),
    )

    queue.cancel_pending()

    with pytest.raises(HeatmiRequestCancelledError):

        await cancelled

    statistics = queue.statistics

    assert statistics.submitted == 4
    assert statistics.completed == 1
    assert statistics.failed == 1
    assert statistics.timed_out == 1
    assert statistics.cancelled == 1
    assert statistics.deduplicated == 1