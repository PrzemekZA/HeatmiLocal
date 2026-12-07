"""Exercise logical controls across real queue and client session lifecycles."""

import asyncio
import base64
from contextlib import asynccontextmanager
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

from custom_components.heatmi_local.heatmi.decoders.basic import (
    HeatPumpBasicState, HeatPumpDhwState, HeatPumpZoneState, HeatingEmitterType,
)
from custom_components.heatmi_local.heatmi.decoders.configuration import (
    HeatPumpConfiguration, HeatPumpConfigurationParameter, HeatPumpEnumItem,
    HeatPumpParameterGroup,
)
from custom_components.heatmi_local.heatmi.device import TuyaConnectionError
from custom_components.heatmi_local.heatmi.dictionary_resolver import HeatmiDictionaryResolver
from custom_components.heatmi_local.heatmi.exceptions import (
    HeatmiControlConfirmationError, HeatmiControlValidationError, HeatmiNotReadyError,
)
from custom_components.heatmi_local.heatmi.request_queue import (
    HeatmiRequestCancelledError, HeatmiRequestPriority as Priority, HeatmiRequestTimeoutError,
)
from tests.test_client import make_client


async def wait_until(predicate):
    async with asyncio.timeout(3):
        while not predicate():
            await asyncio.sleep(0.001)


class Pump:
    """Simulated device with independent persistent values and fresh reports."""

    def __init__(self):
        self.client = make_client()
        self.client.RECONNECT_DELAYS = (0.005,)
        self.client.CONTROL_OPERATION_TIMEOUT = 2.0
        self.client.DHW_CONFIRMATION_TIMEOUT = 0.1
        self.client.ZONE_CONFIRMATION_TIMEOUT = 0.1
        self.client.DHW_CONFIRMATION_CHECK_INTERVAL = 0.001
        self.client.ZONE_CONFIRMATION_CHECK_INTERVAL = 0.001
        self.client.PARAMETER_CONFIRMATION_DELAY = 0
        zone = HeatPumpZoneState(
            dps_id=106, zone_number=1, enabled=True, target_temperature=30,
            min_temperature=20, max_temperature=45, measured_temperature=27.0,
            heating_emitter_type=HeatingEmitterType.FLOOR_HEATING, heating_active=False,
            raw_data=bytes(244),
        )
        self.zones = {1: zone, 2: replace(zone, dps_id=108, zone_number=2)}
        self.dhw = HeatPumpDhwState(
            dps_id=110, enabled=True, target_temperature=45, min_temperature=30,
            max_temperature=60, current_temperature=42.0, heating_active=False,
            raw_data=bytes(244),
        )
        self.parameters = tuple(
            HeatPumpConfigurationParameter(
                group_index=0, index=index, id={26: 0x01B5, 28: 0x01B7}.get(index, 0x3000 + index),
                name=f"Parameter {index}", format=0x43 if index in (26, 28) else 0,
                raw_value=4 if index in (26, 28) else 0, raw_min_value=0, raw_max_value=17,
                value="4" if index in (26, 28) else 0,
            )
            for index in range(29)
        )
        dictionary = self.client.dictionary_storage.load.return_value
        dictionary.update_configuration_definitions(HeatPumpConfiguration(
            groups=[HeatPumpParameterGroup(0, 1, "Main parameters")],
            enum_dictionaries={0x23: [HeatPumpEnumItem(0x2300 + i, 0x23, i, str(i)) for i in range(18)]},
        ))
        dictionary.update_parameter_group(0, self.parameters)
        self.client._synchronize = self.synchronize
        self.client._group = AsyncMock(side_effect=self.read_group)
        self.client.device.set_dps.side_effect = self.send
        self.session_count = 0
        self.events = []
        self.writes = []
        self.disconnect_writes = set()
        self.apply_interrupted = False
        self.reconnect_gate = asyncio.Event()
        self.reconnect_gate.set()
        self.write_gate = None
        self.block_write_number = None
        self.cancelled_write = asyncio.Event()
        self.on_interrupted = None
        self.fail_group_read = False

    def publish_basic(self):
        self.client.state.update_basic(HeatPumpBasicState(zone1=self.zones[1], zone2=self.zones[2], dhw=self.dhw), self.client.state.session_id)

    async def synchronize(self):
        self.session_count += 1
        if self.session_count > 1:
            await self.reconnect_gate.wait()
        self.publish_basic()
        self.client.state.update_parameter_group(0, self.parameters, self.client.state.session_id)
        self.events.append(("sync", self.client.state.session_id))

    async def read_group(self, index, force_full=False):
        assert index == 0
        self.events.append(("read", self.client.state.session_id, force_full))
        if self.fail_group_read:
            raise TimeoutError("Simulated group read failure")
        self.client.state.update_parameter_group(0, self.parameters, self.client.state.session_id)
        return self.parameters

    def apply(self, dps, payload):
        data = base64.b64decode(payload)
        if dps == 111:
            self.dhw = replace(self.dhw, enabled=bool(data[1]), target_temperature=int.from_bytes(data[2:4], "big"))
        elif dps in (107, 109):
            zone = (dps - 105) // 2
            self.zones[zone] = replace(self.zones[zone], enabled=bool(data[1]), target_temperature=int.from_bytes(data[2:4], "big", signed=True))
        elif dps == 140:
            index = data[8]
            raw = int.from_bytes(data[9:11], "big")
            self.parameters = tuple(replace(p, raw_value=raw, value=str(raw)) if p.index == index else p for p in self.parameters)
        else:
            raise AssertionError(f"Unexpected control DPS {dps}")

    async def send(self, dps, payload):
        self.writes.append((self.client.state.session_id, dps, payload))
        self.events.append(("write", self.client.state.session_id, dps))
        number = len(self.writes)
        if number in self.disconnect_writes:
            if self.apply_interrupted:
                self.apply(dps, payload)
            if self.on_interrupted is not None:
                self.on_interrupted(number)
            self.client._on_error(ConnectionError("Simulated connection loss"))
            # Simulate a transmission interrupted after the bytes may have arrived.
            await asyncio.Event().wait()
        if number == self.block_write_number:
            try:
                await self.write_gate.wait()
            finally:
                self.cancelled_write.set()
        self.apply(dps, payload)
        self.publish_basic()

    async def control(self, kind):
        if kind == "dhw":
            await self.client.set_dhw_temperature(50)
        elif kind == "zone1":
            await self.client.set_zone_temperature(1, 35)
        elif kind == "zone2":
            await self.client.set_zone_temperature(2, 35)
        elif kind == "parameter1":
            await self.client.set_heating_curve(1, 5)
        elif kind == "parameter2":
            await self.client.set_heating_curve(2, 5)
        else:
            raise AssertionError(f"Unexpected control kind {kind}")

    def confirmed(self, kind):
        if kind == "dhw":
            return self.client.state.dhw.data.target_temperature == 50
        if kind.startswith("zone"):
            return self.client.state.get_zone(int(kind[-1])).data.target_temperature == 35
        return self.client.state.get_parameter(0, 26 if kind == "parameter1" else 28).raw_value == 5


@asynccontextmanager
async def running_pump():
    pump = Pump()
    await pump.client.start()
    try:
        await wait_until(lambda: pump.client.state.is_ready)
        yield pump
    finally:
        await pump.client.stop()


KINDS = ["dhw", "zone1", "zone2", "parameter1", "parameter2"]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("applied", [False, True])
async def test_reconnect_verifies_before_resending(kind, applied):
    async with running_pump() as pump:
        pump.disconnect_writes = {1}
        pump.apply_interrupted = applied
        await pump.control(kind)
        assert pump.session_count == 2
        assert pump.confirmed(kind)
        assert len(pump.writes) == (1 if applied else 2)
        assert pump.client.operation_statistics["write_attempts"] == len(pump.writes)
        assert pump.client.operation_statistics["write_retries"] == len(pump.writes) - 1
        assert pump.client.operation_statistics["failed_controls"] == 0
        assert pump.client._active_control is None
        if not applied:
            assert pump.writes[0][0] != pump.writes[1][0]
        if kind.startswith("parameter"):
            sync = pump.events.index(("sync", pump.client.state.session_id))
            assert pump.events[sync + 1] == ("read", pump.client.state.session_id, True)
            if not applied:
                first, second = [base64.b64decode(payload) for _, _, payload in pump.writes]
                assert first[:4] != second[:4]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("last_applied", [False, True])
async def test_three_attempts_across_sessions_and_final_readback(kind, last_applied):
    async with running_pump() as pump:
        pump.disconnect_writes = {1, 2, 3}

        def interrupted(number):
            if number == 3 and last_applied:
                _, dps, payload = pump.writes[-1]
                pump.apply(dps, payload)

        pump.on_interrupted = interrupted
        if last_applied:
            await pump.control(kind)
            assert pump.confirmed(kind)
        else:
            with pytest.raises(HeatmiControlConfirmationError):
                await pump.control(kind)
            assert not pump.confirmed(kind)
        assert pump.session_count == 4
        assert len(pump.writes) == 3
        assert pump.client.operation_statistics["write_attempts"] == 3
        assert pump.client.operation_statistics["write_retries"] == 2
        assert pump.client.operation_statistics["failed_controls"] == (0 if last_applied else 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", KINDS)
async def test_reconnect_revalidates_current_limits_or_emitter(kind):
    async with running_pump() as pump:
        pump.disconnect_writes = {1}

        def interrupted(_):
            if kind == "dhw":
                pump.dhw = replace(pump.dhw, max_temperature=48)
            elif kind.startswith("zone"):
                zone = int(kind[-1])
                pump.zones[zone] = replace(pump.zones[zone], max_temperature=32)
            else:
                zone = int(kind[-1])
                pump.zones[zone] = replace(pump.zones[zone], heating_emitter_type=HeatingEmitterType.RADIATOR)

        pump.on_interrupted = interrupted
        with pytest.raises(HeatmiControlValidationError):
            await pump.control(kind)
        assert pump.session_count == 2
        assert len(pump.writes) == 1
        assert pump.client.operation_statistics["failed_controls"] == 1


@pytest.mark.asyncio
async def test_resume_uses_fresh_unrequested_enabled_value():
    async with running_pump() as pump:
        pump.disconnect_writes = {1}
        pump.on_interrupted = lambda _: setattr(pump, "dhw", replace(pump.dhw, enabled=False))
        await pump.control("dhw")
        assert not pump.dhw.enabled
        assert pump.dhw.target_temperature == 50
        assert len(pump.writes) == 2


@pytest.mark.asyncio
async def test_resume_parameter_without_verified_group_does_not_write():
    async with running_pump() as pump:
        pump.disconnect_writes = {1}
        pump.on_interrupted = lambda _: setattr(pump, "fail_group_read", True)
        with pytest.raises(TimeoutError):
            await pump.control("parameter1")
        assert len(pump.writes) == 1
        assert not pump.client.state.get_parameter_group(0).available


@pytest.mark.asyncio
async def test_recovered_control_precedes_new_controls():
    async with running_pump() as pump:
        pump.disconnect_writes = {1}
        pump.reconnect_gate.clear()
        pump.block_write_number = 2
        pump.write_gate = asyncio.Event()
        first = asyncio.create_task(pump.control("zone1"))
        second = None
        try:
            await wait_until(lambda: pump.session_count == 2)
            assert not first.done()
            with pytest.raises(HeatmiNotReadyError):
                await pump.control("dhw")
            pump.reconnect_gate.set()
            await wait_until(lambda: len(pump.writes) == 2)
            second = asyncio.create_task(pump.control("dhw"))
            await wait_until(lambda: pump.client.queue.pending_count == 1)
            assert not second.done()
            assert [dps for _, dps, _ in pump.writes] == [107, 107]
            pump.write_gate.set()
            await asyncio.gather(first, second)
            assert [dps for _, dps, _ in pump.writes] == [107, 107, 111]
        finally:
            pump.reconnect_gate.set()
            pump.write_gate.set()
            for task in (first, second):
                if task is not None and not task.done():
                    task.cancel()
            await asyncio.gather(*(task for task in (first, second) if task is not None), return_exceptions=True)


@pytest.mark.asyncio
async def test_expiry_while_disconnected_prevents_later_replay():
    async with running_pump() as pump:
        pump.client.CONTROL_OPERATION_TIMEOUT = 0.05
        pump.reconnect_gate.clear()
        pump.disconnect_writes = {1}
        with pytest.raises(HeatmiRequestTimeoutError):
            await pump.control("dhw")
        assert pump.client._active_control is None
        assert len(pump.writes) == 1
        pump.reconnect_gate.set()
        await wait_until(lambda: pump.client.state.is_ready)
        await pump.client.queue.wait_idle()
        assert len(pump.writes) == 1
        await pump.control("zone1")
        assert [dps for _, dps, _ in pump.writes] == [111, 107]
        assert pump.client.operation_statistics["failed_controls"] == 1


@pytest.mark.asyncio
async def test_deadline_is_not_reset_after_reconnect():
    async with running_pump() as pump:
        pump.client.CONTROL_OPERATION_TIMEOUT = 0.35
        pump.disconnect_writes = {1}
        pump.reconnect_gate.clear()
        task = asyncio.create_task(pump.control("dhw"))
        try:
            await wait_until(lambda: pump.session_count == 2)
            deadline = pump.client._active_control.deadline
            await asyncio.sleep(0.02)
            pump.block_write_number = 2
            pump.write_gate = asyncio.Event()
            pump.reconnect_gate.set()
            await wait_until(lambda: len(pump.writes) == 2)
            assert pump.client._active_control.deadline == deadline
            with pytest.raises(HeatmiRequestTimeoutError):
                await task
            assert pump.cancelled_write.is_set()
            assert pump.client._active_control is None
            await wait_until(lambda: pump.session_count >= 3 and pump.client.state.is_ready)
            assert len(pump.writes) == 2
        finally:
            pump.reconnect_gate.set()
            if pump.write_gate is not None:
                pump.write_gate.set()
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_queue_wait_does_not_consume_control_deadline():
    async with running_pump() as pump:
        pump.client.CONTROL_OPERATION_TIMEOUT = 0.15
        release = asyncio.Event()
        blocker = pump.client.queue.submit("blocker", release.wait, Priority.BACKGROUND)
        await wait_until(lambda: pump.client.queue.is_busy)
        task = asyncio.create_task(pump.control("dhw"))
        try:
            await wait_until(lambda: pump.client.queue.pending_count == 1)
            await asyncio.sleep(0.2)
            assert not task.done()
            assert pump.client._active_control is None
            release.set()
            await blocker
            await task
            assert pump.confirmed("dhw")
        finally:
            release.set()
            if not task.done():
                task.cancel()
            await asyncio.gather(task, blocker, return_exceptions=True)


@pytest.mark.asyncio
async def test_stop_cancels_suspended_control_without_replay_on_start():
    async with running_pump() as pump:
        pump.disconnect_writes = {1}
        pump.reconnect_gate.clear()
        task = asyncio.create_task(pump.control("dhw"))
        try:
            await wait_until(lambda: pump.session_count == 2)
            await pump.client.stop()
            with pytest.raises(HeatmiRequestCancelledError):
                await task
            assert pump.client._active_control is None
            assert not pump.client.queue.is_running
            pump.reconnect_gate.set()
            await pump.client.start()
            await wait_until(lambda: pump.client.state.is_ready)
            assert len(pump.writes) == 1
        finally:
            pump.reconnect_gate.set()
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_cancelling_pending_caller_prevents_write():
    async with running_pump() as pump:
        release = asyncio.Event()
        blocker = pump.client.queue.submit("blocker", release.wait, Priority.BACKGROUND)
        await wait_until(lambda: pump.client.queue.is_busy)
        task = asyncio.create_task(pump.control("dhw"))
        try:
            await wait_until(lambda: pump.client.queue.pending_count == 1)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            release.set()
            await blocker
            await pump.client.queue.wait_idle()
            assert not pump.writes
        finally:
            release.set()
            await asyncio.gather(task, blocker, return_exceptions=True)


@pytest.mark.asyncio
async def test_cancelling_active_caller_preserves_existing_active_policy():
    async with running_pump() as pump:
        pump.disconnect_writes = {1}
        pump.reconnect_gate.clear()
        task = asyncio.create_task(pump.control("dhw"))
        try:
            await wait_until(lambda: pump.session_count == 2)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            pump.reconnect_gate.set()
            await wait_until(lambda: pump.client.state.is_ready and pump.client._active_control is None)
            assert pump.confirmed("dhw")
            assert len(pump.writes) == 2
            assert pump.client.operation_statistics["failed_controls"] == 0
        finally:
            pump.reconnect_gate.set()
            await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_cleanup_failure_prevents_reconnect():
    pump = Pump()
    await pump.client.start()
    try:
        await wait_until(lambda: pump.client.state.is_ready)
        pump.client.device.disconnect.side_effect = RuntimeError("Simulated cleanup failure")
        pump.disconnect_writes = {1}
        with pytest.raises(HeatmiRequestCancelledError):
            await pump.control("dhw")
        await wait_until(lambda: pump.client._task.done())
        assert not pump.client.queue.is_running
        assert pump.client._active_control is None
        assert pump.session_count == 1
        assert pump.client.device.connect.await_count == 1
        assert len(pump.writes) == 1
    finally:
        with pytest.raises(RuntimeError, match="Unable to verify previous Heatmi session shutdown"):
            await pump.client.stop()


@pytest.mark.asyncio
async def test_pending_cancellation_wins_when_queue_is_released_in_same_turn():
    async with running_pump() as pump:
        release = asyncio.Event()
        blocker = pump.client.queue.submit("blocker", release.wait, Priority.BACKGROUND)
        await wait_until(lambda: pump.client.queue.is_busy)
        task = asyncio.create_task(pump.control("dhw"))
        try:
            await wait_until(lambda: pump.client.queue.pending_count == 1)
            # Schedule the worker first, cancel the caller before it can run.
            release.set()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            await blocker
            await pump.client.queue.wait_idle()
            assert not pump.writes
        finally:
            release.set()
            await asyncio.gather(task, blocker, return_exceptions=True)


@pytest.mark.asyncio
async def test_cancelling_caller_during_active_send_does_not_clear_operation():
    async with running_pump() as pump:
        pump.block_write_number = 1
        pump.write_gate = asyncio.Event()
        task = asyncio.create_task(pump.control("dhw"))
        try:
            await wait_until(lambda: len(pump.writes) == 1)
            context = pump.client._active_control
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert pump.client._active_control is context
            pump.client._on_error(ConnectionError("Connection lost after caller cancellation"))
            await wait_until(lambda: pump.client.state.is_ready and pump.client._active_control is None)
            assert pump.confirmed("dhw")
            assert len(pump.writes) == 2
            assert pump.client.operation_statistics["failed_controls"] == 0
        finally:
            pump.write_gate.set()
            await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("applied", [False, True])
async def test_failed_configuration_sync_allows_verification_but_not_rewrite(applied):
    async with running_pump() as pump:
        pump.disconnect_writes = {1}
        pump.apply_interrupted = applied
        synchronize = pump.client._synchronize

        async def partial_sync():
            await synchronize()
            pump.client._configuration_failed_session = pump.client.state.session_id

        pump.client._synchronize = partial_sync
        if applied:
            await pump.control("parameter1")
            assert pump.confirmed("parameter1")
        else:
            with pytest.raises(HeatmiNotReadyError, match="configuration definitions"):
                await pump.control("parameter1")
        assert len(pump.writes) == 1
        with pytest.raises(HeatmiNotReadyError, match="configuration definitions"):
            await pump.control("parameter2")
        await pump.control("dhw")
        assert pump.confirmed("dhw")


@pytest.mark.asyncio
async def test_optional_configuration_failure_marks_current_session():
    client = make_client()
    client.device.get_dps = AsyncMock()
    # No parameter groups need refreshing in this dictionary.
    dictionary = await client.dictionary_storage.load()
    client.resolver = HeatmiDictionaryResolver(dictionary, await client.overrides_storage.load())
    session = client.state.start_session()
    client._basic.set()
    client._read = AsyncMock(side_effect=TimeoutError)
    client.read_system_status = AsyncMock()
    client.read_module_status = AsyncMock()
    await client._synchronize()
    assert client._configuration_failed_session == session
    client.state.set_ready(session)
    with pytest.raises(HeatmiNotReadyError, match="configuration definitions"):
        await client.set_parameter(0x01B5, 5)
    # A later session that reads the definitions may control again.
    session = client.state.start_session()
    client._read = AsyncMock()
    await client._synchronize()
    assert client._configuration_failed_session is None


@pytest.mark.asyncio
async def test_recovered_curve_requires_mode_consistent_current_limits():
    async with running_pump() as pump:
        pump.disconnect_writes = {1}
        pump.apply_interrupted = True
        await pump.control("parameter1")
        # The fresh basic report still carries inconsistent manual limits
        # even though readback verified that the curve is enabled.
        pump.client.ZONE_LIMITS_TIMEOUT = 0.02
        pump.client.ZONE_LIMITS_CHECK_INTERVAL = 0.001
        assert pump.client._zone_limits_transitions[1][2] is True
        with pytest.raises(HeatmiControlConfirmationError, match="limits not confirmed"):
            await pump.control("zone1")
        assert len(pump.writes) == 1
        pump.zones[1] = replace(pump.zones[1], min_temperature=30, max_temperature=30)
        pump.publish_basic()
        with pytest.raises(HeatmiControlValidationError, match="not writable"):
            await pump.control("zone1")
        assert len(pump.writes) == 1


@pytest.mark.asyncio
async def test_cleanup_failure_blocks_restart_of_same_client():
    pump = Pump()
    await pump.client.start()
    try:
        await wait_until(lambda: pump.client.state.is_ready)
        pump.client.device.disconnect.side_effect = RuntimeError("Simulated cleanup failure")
        pump.client._on_error(ConnectionError("Lost"))
        await wait_until(lambda: pump.client._task.done())
        with pytest.raises(RuntimeError, match="shutdown could not be verified"):
            await pump.client.start()
        assert pump.client.device.connect.await_count == 1
    finally:
        with pytest.raises(RuntimeError, match="Unable to verify previous Heatmi session shutdown"):
            await pump.client.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["dhw", "zone1", "zone2"])
async def test_loss_while_waiting_for_basic_confirmation(kind):
    async with running_pump() as pump:
        sent = asyncio.Event()
        original_send = pump.send

        async def send_without_report(dps, payload):
            pump.writes.append((pump.client.state.session_id, dps, payload))
            pump.apply(dps, payload)
            sent.set()

        pump.client.device.set_dps.side_effect = send_without_report
        task = asyncio.create_task(pump.control(kind))
        try:
            await asyncio.wait_for(sent.wait(), 2)
            assert not task.done()
            assert not pump.confirmed(kind)
            pump.client.device.set_dps.side_effect = original_send
            pump.client._on_error(ConnectionError("Lost during confirmation"))
            await task
            assert pump.confirmed(kind)
            assert len(pump.writes) == 1
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["parameter1", "parameter2"])
async def test_loss_during_parameter_readback(kind):
    async with running_pump() as pump:
        reading = asyncio.Event()

        async def group(index, force_full=False):
            if not force_full and pump.session_count == 1:
                reading.set()
                await asyncio.Event().wait()
            return await pump.read_group(index, force_full)

        pump.client._group.side_effect = group
        task = asyncio.create_task(pump.control(kind))
        try:
            await asyncio.wait_for(reading.wait(), 2)
            assert len(pump.writes) == 1
            pump.client._on_error(ConnectionError("Lost during parameter readback"))
            await task
            assert pump.confirmed(kind)
            assert len(pump.writes) == 1
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_loss_during_prewrite_read_does_not_count_as_write_attempt():
    async with running_pump() as pump:
        reading = asyncio.Event()

        async def group(index, force_full=False):
            if pump.session_count == 1:
                reading.set()
                await asyncio.Event().wait()
            return await pump.read_group(index, force_full)

        pump.client._group.side_effect = group
        task = asyncio.create_task(pump.control("parameter1"))
        try:
            await asyncio.wait_for(reading.wait(), 2)
            assert not pump.writes
            pump.client._on_error(ConnectionError("Lost during prewrite read"))
            await task
            assert pump.confirmed("parameter1")
            assert len(pump.writes) == 1
            assert pump.client.operation_statistics["write_retries"] == 0
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_send_detects_closed_transport_even_without_error_callback():
    async with running_pump() as pump:
        original_send = pump.send

        async def send(dps, payload):
            if not pump.writes:
                pump.writes.append((pump.client.state.session_id, dps, payload))
                raise TuyaConnectionError("Transport closed before notification")
            await original_send(dps, payload)

        pump.client.device.set_dps.side_effect = send
        await pump.control("dhw")
        assert pump.confirmed("dhw")
        assert len(pump.writes) == 2
        assert pump.session_count == 2


@pytest.mark.asyncio
async def test_recovery_waits_for_successful_synchronization():
    async with running_pump() as pump:
        original_synchronize = pump.synchronize

        async def synchronize():
            if pump.session_count == 1:
                pump.session_count += 1
                assert len(pump.writes) == 1
                raise ConnectionError("Reconnect synchronization failed")
            await original_synchronize()

        pump.client._synchronize = synchronize
        pump.disconnect_writes = {1}
        await pump.control("dhw")
        assert pump.confirmed("dhw")
        assert pump.session_count == 3
        assert [session for session, _, _ in pump.writes] == [1, 3]
