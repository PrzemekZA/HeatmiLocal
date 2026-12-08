"""Freshness watchdog for spontaneous DPS reports without a real pump."""

import asyncio
import base64
import json
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from custom_components.heatmi_local.heatmi import client as client_module
from custom_components.heatmi_local.heatmi.client import HeatmiClient
from custom_components.heatmi_local.heatmi.crypto import TuyaCrypto
from custom_components.heatmi_local.heatmi.device import TuyaDevice33, TuyaSendLockTimeoutError
from custom_components.heatmi_local.heatmi.dictionary import HeatmiDictionary
from custom_components.heatmi_local.heatmi.dictionary_overrides import HeatmiDictionaryOverrides
from custom_components.heatmi_local.heatmi.packet import TuyaPacket33
from custom_components.heatmi_local.heatmi.request_queue import HeatmiRequestPriority as Priority
from custom_components.heatmi_local.heatmi.state import HeatmiConnectionStatus


SECTIONS = ((106, "zone1"), (108, "zone2"), (110, "dhw"))


def report(*dps_ids):
    data = bytearray(244)
    data[0x05] = data[0x51] = data[0x57] = 1
    return {"dps": {str(dps): base64.b64encode(data).decode("ascii") for dps in dps_ids}}


@pytest.fixture
def client():
    device = Mock()
    for name in ("connect", "disconnect", "start_communication", "set_dps", "get_dps"):
        setattr(device, name, AsyncMock())
    storage = Mock(load=AsyncMock(return_value=HeatmiDictionary(device_id="test")), save=AsyncMock())
    overrides = Mock(load=AsyncMock(return_value=HeatmiDictionaryOverrides(device_id="test")))
    return HeatmiClient(device, storage, overrides)


@pytest.fixture
def clock(monkeypatch):
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(client_module, "time", SimpleNamespace(monotonic=lambda: clock.now))
    return clock


@pytest.mark.parametrize("dps,section", SECTIONS)
def test_only_stale_section_invalidated_and_restored(client, clock, caplog, dps, section):
    session = client.state.start_session()
    client._on_dps(report(106, 108, 110))
    client.state.set_ready(session)
    old = getattr(client.state, section)
    clock.now += 59
    client._on_dps(report(*(other for other, _ in SECTIONS if other != dps)))
    client._expire_basic_reports(session)
    assert all(getattr(client.state, name).available for _, name in SECTIONS)

    clock.now += 1
    with caplog.at_level(logging.WARNING):
        client._expire_basic_reports(session)
        client._expire_basic_reports(session)
    stale = getattr(client.state, section)
    assert not stale.available and stale.is_stale
    assert stale.data is old.data and stale.last_updated == old.last_updated
    assert stale.data.defrost_active is True
    assert stale.last_error == "Basic DPS report timeout."
    assert client.state.connection_status is HeatmiConnectionStatus.CONNECTED
    assert all(getattr(client.state, name).available for _, name in SECTIONS if name != section)
    assert sum(f"Basic DPS {dps} report timeout" in rec.message for rec in caplog.records) == 1
    details = client.communication_details["basic_reports"]
    assert details[section] == {"dps_id": dps, "reports_received": 1, "watchdog_timeouts": 1, "last_report_age_seconds": 60}
    for _, name in SECTIONS:
        if name != section:
            assert details[name]["watchdog_timeouts"] == 0
            assert details[name]["last_report_age_seconds"] == 1
    client.device.get_dps.assert_not_awaited()
    client.device.set_dps.assert_not_awaited()

    client._on_dps(report(dps))
    restored = getattr(client.state, section)
    assert restored.available and not restored.is_stale and restored.last_error is None
    details = client.communication_details["basic_reports"][section]
    assert details["reports_received"] == 2
    assert details["watchdog_timeouts"] == 1
    assert details["last_report_age_seconds"] == 0
    # An identical valid report still refreshes the deadline.
    clock.now += 59
    client._on_dps(report(dps))
    clock.now += 1
    client._expire_basic_reports(session)
    assert getattr(client.state, section).available


def test_invalid_reports_do_not_refresh_deadline(client, clock):
    session = client.state.start_session()
    client._on_dps(report(106))
    client.state.set_ready(session)
    clock.now += 59
    client._on_dps({"dps": {"106": "invalid base64!"}})
    client._on_dps({"dps": {"106": "AA=="}})
    client._on_dps({"dps": {"117": "AA=="}})
    clock.now += 1
    client._expire_basic_reports(session)
    assert client.state.zone1.is_stale
    assert not client.state.zone2.has_data and not client.state.dhw.has_data


def test_sync_and_old_session_do_not_invalidate_current_data(client, clock):
    old_session = client.state.start_session()
    client._on_dps(report(106))
    clock.now += 60
    client._expire_basic_reports(old_session)
    assert client.state.zone1.available  # no expiry during initial synchronization
    client.state.set_disconnected(old_session)
    session = client.state.start_session()
    client._on_dps(report(106))
    client.state.set_ready(session)
    clock.now += 60
    client._expire_basic_reports(old_session)
    assert client.state.zone1.available
    client._expire_basic_reports(session)
    assert client.state.zone1.is_stale


def test_all_reports_missing_does_not_reconnect_in_passive_watchdog(client, clock):
    session = client.state.start_session()
    client._on_dps(report(106, 108, 110))
    client.state.set_ready(session)
    clock.now += 60
    client._expire_basic_reports(session)
    assert all(getattr(client.state, section).is_stale for _, section in SECTIONS)
    assert client.state.is_ready and not client._lost.is_set()
    client.device.get_dps.assert_not_awaited()


@pytest.mark.asyncio
async def test_watchdog_runs_and_stops_with_client(client, monkeypatch):
    monkeypatch.setattr(client, "BASIC_REPORT_TIMEOUT", 0.02)
    monkeypatch.setattr(client, "BASIC_REPORT_CHECK_INTERVAL", 0.005)

    async def synchronize():
        client._on_dps(report(106))

    monkeypatch.setattr(client, "_synchronize", synchronize)
    await client.start()
    try:
        async with asyncio.timeout(2):
            while not client.state.is_ready or not client.state.zone1.is_stale:
                await asyncio.sleep(0.005)
        assert client.state.is_ready
        assert client.state.zone1.is_stale
        assert not client.state.zone2.has_data and not client.state.dhw.has_data
        assert any(t.get_name() == "heatmi-basic-watchdog" for t in asyncio.all_tasks())
    finally:
        await client.stop()
    assert not any(t.get_name() == "heatmi-basic-watchdog" for t in asyncio.all_tasks())
    client.device.get_dps.assert_not_awaited()
    client.device.set_dps.assert_not_awaited()


async def ready_and_stale(client, clock, *dps_ids):
    session = client.state.start_session()
    client._on_dps(report(*dps_ids))
    client.state.set_ready(session)
    clock.now += client.BASIC_REPORT_TIMEOUT
    client._expire_basic_reports(session)
    await client.queue.start()
    return session


@pytest.mark.asyncio
@pytest.mark.parametrize("fresh_dps", (106, 108, 110))
async def test_recovery_not_triggered_when_any_section_fresh(client, clock, fresh_dps):
    session = await ready_and_stale(client, clock, 106, 108, 110)
    try:
        client._on_dps(report(fresh_dps))
        await client._recover_basic_reports(session)
        client.device.get_dps.assert_not_awaited()
        assert client.state.is_ready and not client._lost.is_set()
    finally:
        await client.queue.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("received", ((106, 108, 110), (106, 110), (108,)))
async def test_recovery_query_restores_reports_without_reconnect(client, clock, received):
    session = await ready_and_stale(client, clock, 106, 108, 110)

    async def answer():
        client._on_dps(report(*received))

    client.device.get_dps.side_effect = answer
    try:
        await client._recover_basic_reports(session)
        client.device.get_dps.assert_awaited_once_with()
        client.device.set_dps.assert_not_awaited()
        assert client.state.is_ready and not client._lost.is_set()
        for dps, section in SECTIONS:
            assert getattr(client.state, section).available == (dps in received)
        assert client._basic_recovery_not_before == clock.now + 60
        assert client.communication_details["basic_recovery"] == {
            "attempts": 1, "restored": 1, "send_lock_timeouts": 0, "interrupted": 0, "reconnect_requests": 0,
        }
    finally:
        await client.queue.stop()


@pytest.mark.asyncio
async def test_optional_zone2_not_required_for_recovery(client, clock):
    session = await ready_and_stale(client, clock, 106, 110)
    client.device.get_dps.side_effect = lambda: client._on_dps(report(106, 110))
    try:
        await client._recover_basic_reports(session)
        client.device.get_dps.assert_awaited_once()
        assert client.state.zone1.available and client.state.dhw.available
        assert not client.state.zone2.has_data and not client._lost.is_set()
    finally:
        await client.queue.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", (None, {"dps": {"106": "invalid"}}, {"dps": {"117": "AA=="}}))
async def test_recovery_timeout_requests_reconnect(client, clock, monkeypatch, caplog, answer):
    session = await ready_and_stale(client, clock, 106, 108, 110)
    monkeypatch.setattr(client, "BASIC_RECOVERY_RESPONSE_TIMEOUT", 0.01)
    if answer is not None:
        client.device.get_dps.side_effect = lambda: client._on_dps(answer)
    try:
        with caplog.at_level(logging.WARNING):
            await client._recover_basic_reports(session)
        client.device.get_dps.assert_awaited_once()
        client.device.set_dps.assert_not_awaited()
        assert client._lost.is_set()
        assert client.state.connection_status is HeatmiConnectionStatus.RECONNECTING
        assert client._basic_recovery_not_before == clock.now + 300
        assert sum("Basic DPS recovery failed" in r.message for r in caplog.records) == 1
        details = client.communication_details
        assert details["basic_recovery"]["attempts"] == 1
        assert details["basic_recovery"]["reconnect_requests"] == 1
        assert details["basic_recovery"]["restored"] == 0
        assert details["basic_recovery_cooldown_remaining_seconds"] == 300
        assert details["basic_reports"]["zone1"]["last_report_age_seconds"] is None
    finally:
        await client.queue.stop()


@pytest.mark.asyncio
async def test_queued_recovery_skips_if_report_returns(client, clock):
    session = await ready_and_stale(client, clock, 106, 108, 110)
    started = asyncio.Event()
    release = asyncio.Event()

    async def control():
        started.set()
        await release.wait()

    active = client.queue.submit("control", control, Priority.CONTROL)
    recovery = None
    try:
        await asyncio.wait_for(started.wait(), 1)
        recovery = asyncio.create_task(client._recover_basic_reports(session))
        async with asyncio.timeout(1):
            while not client.queue.contains_key("basic_dps_recovery"):
                await asyncio.sleep(0)
        client.device.get_dps.assert_not_awaited()
        client._on_dps(report(110))
        release.set()
        await asyncio.wait_for(recovery, 1)
        client.device.get_dps.assert_not_awaited()
        assert not client._lost.is_set()
    finally:
        release.set()
        if recovery is not None:
            recovery.cancel()
            await asyncio.gather(recovery, return_exceptions=True)
        await client.queue.stop()
        await asyncio.gather(active, return_exceptions=True)


@pytest.mark.asyncio
async def test_recovery_waits_for_delayed_valid_report(client, clock, monkeypatch):
    session = await ready_and_stale(client, clock, 106, 110)
    sent = asyncio.Event()
    monkeypatch.setattr(client, "BASIC_RECOVERY_RESPONSE_TIMEOUT", 1)
    client.device.get_dps.side_effect = lambda: sent.set()
    recovery = asyncio.create_task(client._recover_basic_reports(session))
    try:
        await asyncio.wait_for(sent.wait(), 1)
        assert not recovery.done()
        client._on_dps(report(110))
        await asyncio.wait_for(recovery, 1)
        assert client.state.dhw.available and not client.state.zone1.available
        assert not client._lost.is_set()
    finally:
        recovery.cancel()
        await asyncio.gather(recovery, return_exceptions=True)
        await client.queue.stop()


@pytest.mark.asyncio
async def test_recovery_send_lock_timeout_is_not_connection_loss(client, clock):
    session = await ready_and_stale(client, clock, 106, 110)
    client.device.get_dps.side_effect = TuyaSendLockTimeoutError("busy")
    try:
        await client._recover_basic_reports(session)
        await client._recover_basic_reports(session)
        client.device.get_dps.assert_awaited_once()
        assert client.state.is_ready and not client._lost.is_set()
        assert client._basic_recovery_not_before == clock.now + 60
        assert client.communication_details["basic_recovery"]["send_lock_timeouts"] == 1
        assert client.communication_details["basic_recovery"]["attempts"] == 1
        assert client.communication_details["basic_recovery"]["reconnect_requests"] == 0
    finally:
        await client.queue.stop()


@pytest.mark.asyncio
async def test_recovery_respects_cooldown_across_sessions(client, clock, monkeypatch):
    old_session = await ready_and_stale(client, clock, 106, 110)
    monkeypatch.setattr(client, "BASIC_RECOVERY_RESPONSE_TIMEOUT", 0.01)
    try:
        await client._recover_basic_reports(old_session)
        assert client._lost.is_set()
        deadline = client._basic_recovery_not_before
        client._lost.clear()
        client._basic_report_times.clear()
        session = client.state.start_session()
        client._on_dps(report(106, 110))
        client.state.set_ready(session)
        clock.now = deadline - 1
        client._expire_basic_reports(session)
        await client._recover_basic_reports(old_session)
        await client._recover_basic_reports(session)
        client.device.get_dps.assert_awaited_once()
        assert not client._lost.is_set()
        clock.now = deadline
        await client._recover_basic_reports(session)
        assert client.device.get_dps.await_count == 2
        assert client._lost.is_set()
    finally:
        await client.queue.stop()


@pytest.mark.asyncio
async def test_recovery_reconnects_actual_client_lifecycle(client, monkeypatch):
    monkeypatch.setattr(client, "BASIC_REPORT_TIMEOUT", 0.03)
    monkeypatch.setattr(client, "BASIC_REPORT_CHECK_INTERVAL", 0.005)
    monkeypatch.setattr(client, "BASIC_RECOVERY_RESPONSE_TIMEOUT", 0.015)
    monkeypatch.setattr(client, "RECONNECT_DELAYS", (0.001,))
    sessions = []

    async def synchronize():
        sessions.append(client.state.session_id)
        client._on_dps(report(106, 110))

    monkeypatch.setattr(client, "_synchronize", synchronize)
    await client.start()
    try:
        async with asyncio.timeout(2):
            while len(sessions) < 2 or not client.state.is_ready:
                await asyncio.sleep(0.005)
        assert len(set(sessions)) == 2
        assert client.device.connect.await_count == 2
        client.device.get_dps.assert_awaited_once()
        assert client.device.disconnect.await_count == 1
        details = client.communication_details
        assert details["last_session_failure_reason"] == "basic_dps_recovery_failed"
        assert details["session_failures_by_reason"] == {"basic_dps_recovery_failed": 1}
        # A second stalled session must not cause another forced reconnect.
        async with asyncio.timeout(2):
            while not client.state.zone1.is_stale:
                await asyncio.sleep(0.005)
        assert client.state.is_ready and len(sessions) == 2
        client.device.get_dps.assert_awaited_once()
    finally:
        await client.stop()
    assert not client.queue.is_running
    assert not any(t.get_name() in ("heatmi-basic-watchdog", "heatmi-basic-recovery") for t in asyncio.all_tasks())


@pytest.mark.asyncio
async def test_stop_cancels_pending_recovery(client, monkeypatch):
    monkeypatch.setattr(client, "BASIC_REPORT_TIMEOUT", 0.02)
    monkeypatch.setattr(client, "BASIC_REPORT_CHECK_INTERVAL", 0.005)
    sent = asyncio.Event()

    async def synchronize():
        client._on_dps(report(106, 110))

    monkeypatch.setattr(client, "_synchronize", synchronize)
    client.device.get_dps.side_effect = lambda: sent.set()
    await client.start()
    try:
        await asyncio.wait_for(sent.wait(), 2)
    finally:
        await client.stop()
    assert client.device.connect.await_count == 1
    assert not client.queue.is_running
    assert not any(t.get_name() in ("heatmi-basic-watchdog", "heatmi-basic-recovery") for t in asyncio.all_tasks())


@pytest.mark.asyncio
@pytest.mark.parametrize("respond_to_recovery", (True, False))
async def test_tcp_heartbeat_continues_when_basic_reports_stop(client, clock, monkeypatch, respond_to_recovery):
    """Use a loopback Tuya server, including real TCP and heartbeat handling."""
    key = "0123456789abcdef"
    commands = []
    connections = []
    handlers = set()

    async def emulate_pump(reader, writer):
        task = asyncio.current_task()
        handlers.add(task)
        connection = len(connections) + 1
        connections.append(connection)
        queries = 0
        try:
            while True:
                packet = await TuyaPacket33.read_async(reader)
                commands.append((connection, packet.command))
                if packet.command == TuyaDevice33.CMD_HEARTBEAT:
                    payload = bytes(4)
                elif packet.command == TuyaDevice33.CMD_DP_QUERY:
                    queries += 1
                    if queries > 1 and not respond_to_recovery:
                        continue
                    payload = bytes(4) + TuyaCrypto.encrypt_ecb(key.encode(), json.dumps(report(106, 110)).encode())
                else:
                    continue
                writer.write(TuyaPacket33.build(packet.sequence, packet.command, payload))
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except ConnectionError:
                pass
            handlers.discard(task)

    server = await asyncio.start_server(emulate_pump, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    device = TuyaDevice33("127.0.0.1", "test", key, port=port, heartbeat_interval=0.01, receive_timeout=2)
    client.device = device
    monkeypatch.setattr(client, "BASIC_REPORT_CHECK_INTERVAL", 0.005)
    monkeypatch.setattr(client, "BASIC_RECOVERY_RESPONSE_TIMEOUT", 0.10)
    monkeypatch.setattr(client, "RECONNECT_DELAYS", (0.001,))

    async def synchronize():
        # Full configuration synchronization is covered elsewhere. Perform the
        # real initial DPS query and wait for its valid binary basic reports.
        await device.get_dps()
        await asyncio.wait_for(client._basic.wait(), 1)

    monkeypatch.setattr(client, "_synchronize", synchronize)

    async def wait_until(predicate):
        async with asyncio.timeout(3):
            while not predicate():
                await asyncio.sleep(0.005)

    async with server:
        try:
            await client.start()
            await wait_until(lambda: client.state.is_ready and commands.count((1, device.CMD_HEARTBEAT)) >= 2)
            session = client.state.session_id
            assert device.is_communication_running
            assert device.missed_heartbeat_count == 0
            clock.now += client.BASIC_REPORT_TIMEOUT
            await wait_until(lambda: commands.count((1, device.CMD_DP_QUERY)) == 2)
            if respond_to_recovery:
                await wait_until(lambda: client.state.zone1.available and client.state.dhw.available and client._basic_report_times["zone1"][1] == clock.now)
                assert client.state.session_id == session
                assert connections == [1]
            else:
                await wait_until(lambda: client.state.is_ready and client.state.session_id != session)
                assert connections == [1, 2]
                assert commands.count((1, device.CMD_HEARTBEAT)) > 2
                assert client._basic_recovery_not_before == clock.now + 300
            assert device.missed_heartbeat_count == 0
            assert not any(command == device.CMD_CONTROL for _, command in commands)
        finally:
            await client.stop()
            server.close()
            await server.wait_closed()
            await asyncio.gather(*handlers)
    assert not device.is_connected
    assert not client.queue.is_running
