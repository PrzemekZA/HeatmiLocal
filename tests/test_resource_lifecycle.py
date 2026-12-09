"""C.7.2: bounded resources under repeated TCP sessions and read load.

Use the existing wire-level pump with in-memory storage that does not retain
mock call arguments. Only the unrelated initial configuration read is skipped.
The memory budget measures retained Python allocations in Heatmi source files,
not RSS, native allocations, or an entire Home Assistant process.
"""

import asyncio
import gc
import sys
import tracemalloc
import weakref
from contextlib import asynccontextmanager

import pytest

from custom_components.heatmi_local.coordinator import HeatmiCoordinator
from custom_components.heatmi_local.heatmi.client import HeatmiClient
from custom_components.heatmi_local.heatmi.decoders.configuration import (
    HeatPumpConfiguration,
    HeatPumpConfigurationParameter,
    HeatPumpEnumItem,
    HeatPumpParameterGroup,
)
from custom_components.heatmi_local.heatmi.device import TuyaDevice33
from custom_components.heatmi_local.heatmi.dictionary import HeatmiDictionary
from custom_components.heatmi_local.heatmi.dictionary_overrides import HeatmiDictionaryOverrides
from custom_components.heatmi_local.heatmi.request_queue import (
    HeatmiRequestCancelledError,
    HeatmiRequestPriority,
    HeatmiRequestQueue,
)
from custom_components.heatmi_local.heatmi.scheduler import HeatmiScheduler, HeatmiSchedulerConfig
from test_tcp_fault_simulation import KEY, LoopbackPump, page, wait_until


class MemoryStorage:
    def __init__(self, value):
        self.value = value

    async def load(self):
        return self.value

    async def save(self, value):
        self.value = value


class ResourcePump(LoopbackPump):
    """Keep simulator bookkeeping bounded; optionally send foreign pages."""

    def __init__(self):
        super().__init__()
        self.foreign_reports = 0
        self.emit_foreign = False

    async def module(self, writer, tx, values_only):
        if self.emit_foreign:
            self.foreign_reports += 1
            # Configuration transaction prefix, parameter definition page.
            # This must be remembered as external, but must not trigger a read.
            await self.send_report(writer, page(0x01000000 + self.foreign_reports, 0x04))
        await super().module(writer, tx, values_only)
        self.seen_transactions.clear()


@asynccontextmanager
async def resource_client(dictionary=None):
    pump = ResourcePump()
    server = await asyncio.start_server(pump.handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    device = TuyaDevice33("127.0.0.1", "resource-test", KEY.decode(), port=port, heartbeat_interval=0.1, receive_timeout=3)
    client = HeatmiClient(device, MemoryStorage(dictionary if dictionary is not None else HeatmiDictionary(device_id="resource-test")), MemoryStorage(HeatmiDictionaryOverrides(device_id="resource-test")))
    client.RECONNECT_DELAYS = (0.01,)
    client.BASIC_REPORT_CHECK_INTERVAL = 0.02

    async def synchronize():
        await device.get_dps()
        await asyncio.wait_for(client._basic.wait(), 2)
        await client.read_system_status()
        await client.read_module_status()

    client._synchronize = synchronize
    async with server:
        try:
            yield client, pump
        finally:
            await client.stop()
            server.close()
            await server.wait_closed()
            await wait_until(lambda: not pump.handlers)
    assert not pump.errors, pump.errors


async def settle():
    # Let queued Future callbacks and socket-close callbacks finish before GC.
    for _ in range(3):
        await asyncio.sleep(0)
    gc.collect()


async def assert_released(references):
    # Windows proactor socket-close callbacks can settle on a later loop turn.
    deadline = asyncio.get_running_loop().time() + 2
    while True:
        await settle()
        remaining = sum(ref() is not None for ref in references)
        if remaining == 0:
            return
        if asyncio.get_running_loop().time() >= deadline:
            pytest.fail(f"{remaining} detached resources remain reachable")
        await asyncio.sleep(0.02)


def assert_no_client_tasks(baseline):
    """An open loopback listener owns one replaceable accept task on Windows."""
    remaining = asyncio.all_tasks() - baseline
    if sys.platform == "win32":
        accept_tasks = {
            task for task in remaining
            if getattr(task.get_coro(), "__qualname__", "") == "IocpProactor.accept.<locals>.accept_coro"
        }
        assert len(accept_tasks) <= 1, accept_tasks
        remaining -= accept_tasks
    assert not remaining, remaining


def assert_idle(client):
    assert client.queue.is_idle
    assert not client.queue._requests_by_key
    assert not client.collector._transactions
    assert not client.collector._waiters
    assert client._active_tx is None
    assert client._active_control is None
    assert client._executing_control is None
    assert not client._external


def assert_stopped(client, scheduler):
    assert_idle(client)
    assert client._task is None
    assert client._external_task is None
    assert client.queue._worker_task is None
    assert not client.queue.is_running
    assert not client.device.is_connected
    assert client.device._reader is None and client.device._writer is None
    assert client.device._receive_task is None and client.device._heartbeat_task is None
    assert not client.device._dps_callbacks and not client.device._error_callbacks
    assert not client.state._callbacks
    assert scheduler._task is None and not scheduler.is_running
    assert all(refresh.task is None for refresh in scheduler._refreshes.values())


def weak_session_resources(client):
    device = client.device
    return [weakref.ref(resource) for resource in (device._reader, device._writer, device._receive_task, device._heartbeat_task, client.queue._worker_task)]


@pytest.mark.asyncio
async def test_repeated_start_stop_releases_tcp_tasks_and_callbacks():
    baseline = asyncio.all_tasks()
    references = []
    async with resource_client() as (client, pump):
        scheduler = HeatmiScheduler(client, HeatmiSchedulerConfig(0.03, 0.03, 0))
        for cycle in range(10):
            previous_reads = client.communication_details["read_operations"]["module_status"]["completed"]
            await client.start()
            try:
                await scheduler.start()
                await wait_until(lambda: client.state.is_ready)
                await wait_until(lambda: client.communication_details["read_operations"]["module_status"]["completed"] >= previous_reads + 2)
                assert len(client.device._dps_callbacks) == 1
                assert len(client.device._error_callbacks) == 1
                assert len(client.state._callbacks) == 1
                assert pump.connections == cycle + 1
                references.extend(weak_session_resources(client))
                references.extend((weakref.ref(client._task), weakref.ref(scheduler._task)))
            finally:
                await scheduler.stop()
                await client.stop()
            await wait_until(lambda: not pump.handlers)
            await settle()
            assert_stopped(client, scheduler)
            assert_no_client_tasks(baseline)
            await assert_released(references)
        assert client.connection_statistics["successful_sessions"] == 10
    # The listener is closed now: no tasks, including its Windows accept task, may remain.
    await wait_until(lambda: not (asyncio.all_tasks() - baseline), timeout=2)
    assert not asyncio.all_tasks() - baseline
    print("10 start/stop cycles: all 70 weak references released")


@pytest.mark.asyncio
async def test_reconnect_storm_releases_previous_sessions():
    baseline = asyncio.all_tasks()
    references = []
    async with resource_client() as (client, pump):
        scheduler = HeatmiScheduler(client, HeatmiSchedulerConfig(0, 0, 0))
        await client.start()
        try:
            await scheduler.start()
            await wait_until(lambda: client.state.is_ready)
            for cycle in range(12):
                session = client.state.session_id
                references.extend(weak_session_resources(client))
                pump.system_fault = "disconnect"
                with pytest.raises((ConnectionError, HeatmiRequestCancelledError)):
                    await asyncio.wait_for(client.read_system_status(), 3)
                await wait_until(lambda: client.state.is_ready and client.state.session_id != session)
                await wait_until(lambda: len(pump.handlers) == 1)
                await client.queue.wait_idle(timeout=2)
                await settle()
                assert_idle(client)
                assert pump.connections == cycle + 2
                assert len(client.device._dps_callbacks) == 1
                assert len(client.device._error_callbacks) == 1
                assert len(client.state._callbacks) == 1
                # The worker may retain bounded locals from its latest cleanup;
                # no transport/queue objects from older sessions may accumulate.
                await assert_released(references[:-5])
            assert client.connection_statistics["successful_sessions"] == 13
            assert client.connection_statistics["ended_sessions"] == 12
        finally:
            await scheduler.stop()
            await client.stop()
        await wait_until(lambda: not pump.handlers)
        await settle()
        assert_stopped(client, scheduler)
        await assert_released(references)
        assert_no_client_tasks(baseline)
    # Check again without the listener exception after server.wait_closed().
    await wait_until(lambda: not (asyncio.all_tasks() - baseline), timeout=2)
    assert not asyncio.all_tasks() - baseline
    print("12 reconnects: all 60 weak references released")


async def retained_heatmi_bytes():
    await settle()
    snapshot = tracemalloc.take_snapshot()
    # Normalize Windows and POSIX path separators explicitly.
    return sum(trace.size for trace in snapshot.traces if "/custom_components/heatmi_local/" in ("/" + trace.traceback[-1].filename.replace("\\", "/")))


@pytest.mark.asyncio
async def test_retained_memory_after_transaction_histories_saturate():
    async with resource_client() as (client, pump):
        await client.start()
        await wait_until(lambda: client.state.is_ready)
        pump.emit_foreign = True
        tracing_already_active = tracemalloc.is_tracing()
        if not tracing_already_active:
            tracemalloc.start(1)
        try:
            samples = []
            for batch in (2048, 512, 512):
                for _ in range(batch):
                    await client.read_module_status()
                await client.queue.wait_idle(timeout=2)
                assert_idle(client)
                assert len(client._recent) == len(client._recent_external) == 1024
                assert not client._external_task
                samples.append(await retained_heatmi_bytes())
            assert all(sample > 0 for sample in samples)
            assert pump.foreign_reports == 3072
            assert list(client._recent_external) == list(range(0x01000000 + 3072 - 1024 + 1, 0x01000000 + 3072 + 1))
            assert client.communication_details["read_operations"]["module_status"]["completed"] == 3073
            assert client.communication_details["module_values_only_fallbacks"] == 0
            assert client.operation_statistics["failed_reads"] == 0
            assert pump.connections == 1
            print(f"Retained Heatmi Python bytes after saturation: {samples}; final delta: {samples[-1] - samples[0]:+d}")
            # Generous cross-platform budget for allocator/cache fluctuations;
            # deterministic history/collector/queue bounds are asserted above.
            assert max(samples[1:]) - samples[0] <= 256 * 1024, samples
        finally:
            if not tracing_already_active:
                tracemalloc.stop()


class Payload:
    pass


@pytest.mark.asyncio
async def test_queue_bursts_release_cancelled_controls_and_deduplicate_reads():
    queue = HeatmiRequestQueue()
    await queue.start()
    calls = 0
    try:
        for cycle in range(5):
            started, release = asyncio.Event(), asyncio.Event()

            async def block():
                started.set()
                await release.wait()

            async def read():
                nonlocal calls
                calls += 1
                return cycle

            active = queue.submit("block", block, key="block")
            await asyncio.wait_for(started.wait(), 2)
            references, controls = [], []
            for index in range(128):
                payload = Payload()
                references.append(weakref.ref(payload))

                async def control(value=payload):
                    pytest.fail(f"Cancelled control executed: {value}")

                controls.append(queue.submit("control", control, HeatmiRequestPriority.CONTROL, key=f"control:{index}"))
            del payload, control
            reads = [queue.submit("read", read, key="read") for _ in range(256)]
            assert queue.pending_count == 129
            for waiter in controls + reads[:128]:
                waiter.cancel()
            del waiter
            await wait_until(lambda: queue.pending_count == 1)
            assert all(waiter.cancelled() for waiter in controls)
            controls.clear()
            await settle()
            await assert_released(references)
            release.set()
            await active
            assert await asyncio.gather(*reads[128:]) == [cycle] * 128
            await queue.wait_idle(timeout=2)
            assert queue.is_idle and not queue._requests_by_key
        assert calls == 5
        assert queue.statistics.deduplicated == 5 * 255
        assert queue.statistics.cancelled == 5 * 128
        assert queue.statistics.max_pending_count == 129
        print("5 bursts: 640 cancelled controls released, 1280 read callers coalesced to 5 executions")
    finally:
        await queue.stop()
    assert queue._worker_task is None and not queue._requests_by_key


@pytest.mark.asyncio
async def test_stopped_coordinator_and_runtime_are_collectable():
    """Keep state and device alive to detect forgotten bound-method callbacks."""
    async with resource_client() as (client, pump):
        scheduler = HeatmiScheduler(client, HeatmiSchedulerConfig(0.03, 0.03, 0))
        coordinator = HeatmiCoordinator(client, scheduler)
        notifications = []
        remove = coordinator.async_add_listener(lambda: notifications.append(True))
        try:
            await coordinator.async_start()
            await wait_until(lambda coordinator=coordinator: coordinator.available)
            assert notifications
            assert len(client.state._callbacks) == 2
            before = len(notifications)
            remove()
            await client.read_system_status()
            assert len(notifications) == before
        finally:
            remove()
            await coordinator.async_stop()
        assert_stopped(client, scheduler)
        assert not coordinator._listeners
        assert not coordinator.is_running
        device, state = client.device, client.state
        refs = tuple(weakref.ref(item) for item in (client, scheduler, coordinator))
    # The detached transport and state are deliberately kept alive.
    del client, scheduler, coordinator, remove, pump
    await settle()
    await assert_released(refs)
    assert not device._dps_callbacks and not device._error_callbacks
    assert not state._callbacks


def synthetic_dictionary():
    """Representative configuration size, without any real device data."""
    dictionary = HeatmiDictionary(device_id="resource-test")
    dictionary.update_configuration_definitions(HeatPumpConfiguration(
        groups=[HeatPumpParameterGroup(i, 0x1000 + i, f"Group {i}") for i in range(15)],
        enum_dictionaries={group: [HeatPumpEnumItem(0x2000 + group * 5 + i, group, i, f"Option {i}") for i in range(5 if group < 27 else 4)] for group in range(45)},
    ))
    parameter_id = 0x3000
    for group in range(15):
        count = 42 if group < 10 else 41
        dictionary.update_parameter_group(group, [HeatPumpConfigurationParameter(group, i, parameter_id + i, f"Parameter {parameter_id + i}") for i in range(count)])
        parameter_id += count
    assert dictionary.parameter_count == 625
    assert dictionary.enum_item_count == 207
    return dictionary


def dictionary_instances():
    return sum(isinstance(item, HeatmiDictionary) and item.device_id == "resource-test" for item in gc.get_objects())


@pytest.mark.asyncio
async def test_large_dictionary_clones_do_not_accumulate_during_values_only_reads():
    async with resource_client(synthetic_dictionary()) as (client, pump):
        await client.start()
        await wait_until(lambda: client.state.is_ready)
        await client.queue.wait_idle(timeout=2)
        await settle()
        baseline = dictionary_instances()
        original = client.resolver.dictionary.to_dict()
        for _ in range(256):
            await client.read_module_status()
        await client.queue.wait_idle(timeout=2)
        await settle()
        assert_idle(client)
        assert client.resolver.dictionary.to_dict() == original
        assert client.resolver.dictionary.parameter_count == 625
        assert client.communication_details["read_operations"]["module_status"]["completed"] == 257
        assert client.communication_details["module_values_only_fallbacks"] == 0
        assert pump.connections == 1
        assert dictionary_instances() == baseline
        print(f"256 reads with 625 parameters / 207 ENUM items: live dictionary objects {baseline} -> {dictionary_instances()}")
