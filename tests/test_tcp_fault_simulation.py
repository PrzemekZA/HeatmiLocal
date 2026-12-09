"""C.6.6: wire-level fault simulations using a loopback-only Tuya 3.3 peer.

The real transport, collector, decoders, queue, scheduler and client lifecycle
are exercised. Initial synchronization is shortened to basic, system and module
reads; the unrelated configuration download is covered by existing tests.
"""

import asyncio
import base64
import json
import logging
import struct
from collections import Counter
from unittest.mock import AsyncMock, Mock

import pytest
import pytest_asyncio

from custom_components.heatmi_local.heatmi.client import HeatmiClient
from custom_components.heatmi_local.heatmi.crypto import TuyaCrypto
from custom_components.heatmi_local.heatmi.decoders.configuration import (
    HeatPumpConfiguration,
    HeatPumpConfigurationParameter,
    HeatPumpEnumItem,
    HeatPumpParameterGroup,
)
from custom_components.heatmi_local.heatmi.device import TuyaDevice33
from custom_components.heatmi_local.heatmi.dictionary import HeatmiDictionary
from custom_components.heatmi_local.heatmi.dictionary_overrides import HeatmiDictionaryOverrides
from custom_components.heatmi_local.heatmi.packet import TuyaPacket33
from custom_components.heatmi_local.heatmi.request_queue import HeatmiRequestCancelledError
from custom_components.heatmi_local.heatmi.requests import HeatmiRequestBuilder as Builder
from custom_components.heatmi_local.heatmi.scheduler import HeatmiScheduler, HeatmiSchedulerConfig


KEY = b"0123456789abcdef"


def encoded(data):
    return base64.b64encode(data).decode("ascii")


def basic_report(temperature):
    data = bytearray(244)
    data[5] = 1
    struct.pack_into(">HHH", data, 14, temperature, 60, 20)
    struct.pack_into(">h", data, 28, 250)
    data[0x45] = 2
    return {"dps": {str(dps): encoded(data) for dps in (106, 108, 110)}}


def page(tx, kind, records=b"", total=1, index=0, group=0, count=0):
    data = struct.pack(">IBBBBB", tx, total, index, kind, group, count) + records
    return {"dps": {"118": encoded(data.ljust(244, b"\x00"))}}


def system_definition(name):
    name = name.encode("utf-16-be")
    return struct.pack(">HHH", 0x0101, 0, len(name)) + name


def system_pages(tx, raw=215):
    return [
        page(tx, 0x0D),
        page(tx, 0x0B, system_definition("TR"), 2, 0),
        page(tx, 0x0B, system_definition("TA"), 2, 1),
        page(tx, 0x0C, struct.pack(">HHHH", 0x0101, raw, 0x0101, 30)),
    ]


def group_page(tx, raw):
    return page(tx, 0x05, struct.pack(">HHHHH", 0x019B, 0x0000, raw, 60, 20), count=1)


async def wait_until(predicate, timeout=5):
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.005)


class LoopbackPump:
    """Independent periodic reports and scripted failures on real TCP sockets."""

    def __init__(self):
        self.connections = 0
        self.handlers = set()
        self.errors = []
        self.commands = Counter()
        self.system_fault = None
        self.control_fault = None
        self.heartbeat_loss_session = None
        self.ignored_heartbeats = 0
        self.basic_sent = Counter()
        self.late_pages = []
        self.failed_tx = None
        self.failed_sequence = None
        self.failed_reports_before = None
        self.failed_heartbeats_before = None
        self.external_tx = None
        self.seen_transactions = set()
        self.group_reads = []
        self.group_value = 30
        self.dhw_target = 45
        self.control_writes = []

    @staticmethod
    async def send(writer, command, sequence=0, report=None):
        payload = bytes(4)
        if report is not None:
            payload += TuyaCrypto.encrypt_ecb(KEY, json.dumps(report).encode())
        writer.write(TuyaPacket33.build(sequence, command, payload))
        await writer.drain()

    async def send_report(self, writer, report):
        await self.send(writer, TuyaDevice33.CMD_STATUS, report=report)

    async def spontaneous(self, writer, connection):
        while True:
            await asyncio.sleep(0.025)
            await self.send_report(writer, basic_report(self.dhw_target))
            self.basic_sent[connection] += 1

    def foreign_transaction(self, prefix):
        tx = prefix << 24
        while tx in self.seen_transactions:
            tx += 1
        self.seen_transactions.add(tx)
        self.external_tx = tx
        return tx

    async def system(self, writer, tx):
        fault, self.system_fault = self.system_fault, None
        if fault == "disconnect":
            writer.close()
            return
        if fault in ("no_response", "partial"):
            self.failed_tx = tx
            self.late_pages = system_pages(tx, 990)
            if fault == "partial":
                # Only one of two definition pages, plus complete ENUM and values.
                for report in (self.late_pages[0], self.late_pages[1], self.late_pages[3]):
                    await self.send_report(writer, report)
            return
        if self.late_pages:
            for report in self.late_pages:
                await self.send_report(writer, report)
            self.late_pages.clear()
        reports = system_pages(tx)
        if fault == "collision_duplicate":
            self.foreign_transaction(Builder.TRANSACTION_STATUS)
            # Wrong transaction with matching type; same transaction with wrong
            # response type; reordered and duplicated pages of the valid reply.
            await self.send_report(writer, system_pages(self.external_tx, 990)[3])
            await self.send_report(writer, page(tx, 0x07))
            reports = [reports[2], reports[2], reports[0], reports[3], reports[1]]
        if fault == "external_group":
            await self.send_report(writer, reports[0])
            self.foreign_transaction(Builder.TRANSACTION_CONFIGURATION)
            self.group_value = 35
            # External reports are a notification, not authoritative readback.
            await self.send_report(writer, group_page(self.external_tx, 59))
            reports = reports[1:]
        for report in reports:
            await self.send_report(writer, report)

    async def module(self, writer, tx, values_only):
        if not values_only:
            name = "TF".encode("utf-16-be")
            await self.send_report(writer, page(tx, 0x06, struct.pack(">HH", 0x0148, len(name)) + name))
        await self.send_report(writer, page(tx, 0x07, struct.pack(">HHBBH", 0x0148, 0, 1, 1, 50)))

    async def handle(self, reader, writer):
        task = asyncio.current_task()
        self.handlers.add(task)
        self.connections += 1
        connection = self.connections
        reports = asyncio.create_task(self.spontaneous(writer, connection))
        try:
            while True:
                packet = await TuyaPacket33.read_async(reader)
                self.commands[connection, packet.command] += 1
                if packet.command == TuyaDevice33.CMD_HEARTBEAT:
                    if connection == self.heartbeat_loss_session:
                        self.ignored_heartbeats += 1
                    else:
                        await self.send(writer, packet.command, packet.sequence)
                elif packet.command == TuyaDevice33.CMD_DP_QUERY:
                    await self.send(writer, packet.command, packet.sequence, basic_report(self.dhw_target))
                elif packet.command == TuyaDevice33.CMD_CONTROL:
                    assert packet.payload.startswith(TuyaDevice33.VERSION_HEADER)
                    request = json.loads(TuyaCrypto.decrypt_ecb(KEY, packet.payload[15:]))
                    [(dps, payload)] = request["dps"].items()
                    data = base64.b64decode(payload, validate=True)
                    # CMD 0x07 acknowledgment is distinct from application data.
                    await self.send(writer, packet.command, packet.sequence)
                    if int(dps) in (Builder.DPS_SYSTEM_STATUS, Builder.DPS_MODULE_STATUS, Builder.DPS_PARAMETER_COMMAND):
                        tx = int.from_bytes(data[:4], "big")
                        self.seen_transactions.add(tx)
                    if int(dps) == Builder.DPS_SYSTEM_STATUS:
                        if self.system_fault in ("no_response", "partial"):
                            self.failed_sequence = packet.sequence
                            self.failed_reports_before = self.basic_sent[connection]
                            self.failed_heartbeats_before = self.commands[connection, TuyaDevice33.CMD_HEARTBEAT]
                        await self.system(writer, tx)
                    elif int(dps) == Builder.DPS_MODULE_STATUS:
                        await self.module(writer, tx, data[5] == 4)
                    elif int(dps) == Builder.DPS_PARAMETER_COMMAND:
                        assert data[4] == Builder.COMMAND_READ_PARAMETER_GROUP
                        assert data[5] == 4 and data[7] == 0
                        self.group_reads.append((connection, tx))
                        await self.send_report(writer, group_page(tx, self.group_value))
                    elif int(dps) == Builder.DPS_DHW_COMMAND:
                        target = int.from_bytes(data[2:4], "big")
                        self.control_writes.append((connection, target))
                        fault, self.control_fault = self.control_fault, None
                        if fault != "not_applied":
                            self.dhw_target = target
                        if fault is not None:
                            writer.close()
                        else:
                            await self.send_report(writer, basic_report(self.dhw_target))
                    else:
                        raise AssertionError(f"Unexpected DPS: {dps}")
                    if writer.is_closing():
                        break
                else:
                    raise AssertionError(f"Unexpected command: {packet.command}")
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        except Exception as error:
            self.errors.append(error)
        finally:
            reports.cancel()
            result = (await asyncio.gather(reports, return_exceptions=True))[0]
            if isinstance(result, Exception) and not isinstance(result, ConnectionError):
                self.errors.append(result)
            writer.close()
            try:
                await writer.wait_closed()
            except ConnectionError:
                pass
            self.handlers.discard(task)


@pytest_asyncio.fixture
async def simulation(monkeypatch):
    pump = LoopbackPump()
    server = await asyncio.start_server(pump.handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    device = TuyaDevice33("127.0.0.1", "simulation", KEY.decode(), port=port, heartbeat_interval=0.1, receive_timeout=3)
    dictionary = HeatmiDictionary(device_id="simulation")
    dictionary.update_configuration_definitions(HeatPumpConfiguration(
        groups=[HeatPumpParameterGroup(0, 0x018C, "Test group")],
        enum_dictionaries={0: [HeatPumpEnumItem(0x0174, 0, 0, "ON")]},
    ))
    dictionary.update_parameter_group(0, [HeatPumpConfigurationParameter(0, 0, 0x019B, "Test parameter")])
    storage = Mock(load=AsyncMock(return_value=dictionary), save=AsyncMock())
    overrides = Mock(load=AsyncMock(return_value=HeatmiDictionaryOverrides(device_id="simulation")))
    client = HeatmiClient(device, storage, overrides)
    monkeypatch.setattr(client, "RECONNECT_DELAYS", (0.01,))
    monkeypatch.setattr(client, "BASIC_REPORT_CHECK_INTERVAL", 0.02)

    # Accelerate only the deadline, not the collector's actual wait/cleanup.
    original_wait = client.collector.wait_for_responses

    async def fast_wait(transaction_id, response_types, timeout=30):
        assert timeout == 30
        await original_wait(transaction_id, response_types, timeout=0.6)

    monkeypatch.setattr(client.collector, "wait_for_responses", fast_wait)

    async def synchronize():
        await device.get_dps()
        await asyncio.wait_for(client._basic.wait(), 2)
        await client.read_system_status()
        await client.read_module_status()

    monkeypatch.setattr(client, "_synchronize", synchronize)
    async with server:
        try:
            await client.start()
            await wait_until(lambda: client.state.is_ready)
            yield client, pump
        finally:
            await client.stop()
            server.close()
            await server.wait_closed()
            await asyncio.wait_for(asyncio.gather(*tuple(pump.handlers)), 3)
    assert not pump.errors, pump.errors
    assert not device.is_connected
    assert not client.queue.is_running
    assert not client.collector._transactions
    assert not client.collector._waiters


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ("no_response", "partial"))
async def test_scheduled_timeout_does_not_break_tcp_or_queue(simulation, caplog, fault):
    """Reproduce the observed ACK-only timeout, and its partial-page variant."""
    client, pump = simulation
    session = client.state.session_id
    old_system = client.state.system_status
    initial_reports = client.communication_details["basic_reports"]["zone1"]["reports_received"]
    pump.system_fault = fault
    scheduler = HeatmiScheduler(client, HeatmiSchedulerConfig(0.5, 0.12, 0))
    try:
        with caplog.at_level(logging.DEBUG):
            await scheduler.start()
            await wait_until(lambda: scheduler.get_refresh_info(scheduler.SYSTEM_STATUS).last_error is not None)
            assert scheduler.get_refresh_info(scheduler.SYSTEM_STATUS).last_error == "Operation timed out."
            assert client.state.system_status.is_stale
            assert client.state.system_status.data == old_system.data
            assert client.state.system_status.last_updated == old_system.last_updated
            assert client.state.is_ready and client.state.session_id == session
            assert client.state.zone1.available and client.state.zone2.available and client.state.dhw.available
            assert client.state.module_status.available
            assert pump.basic_sent[1] > pump.failed_reports_before
            assert pump.commands[1, TuyaDevice33.CMD_HEARTBEAT] > pump.failed_heartbeats_before
            ack = f"RX CMD: 0x07, SEQ: {pump.failed_sequence}, LEN: 4"
            assert any(record.message == ack for record in caplog.records)
            stats = client.communication_details
            assert stats["basic_reports"]["zone1"]["reports_received"] > initial_reports
            assert stats["response_timeouts"] == 1
            assert stats["partial_response_timeouts"] == int(fault == "partial")
            expected = {"0x0B": 1} if fault == "partial" else {"0x0B": 1, "0x0C": 1, "0x0D": 1}
            assert stats["missing_response_types"] == expected
            assert client.operation_statistics["failed_reads"] == 1
            assert stats["read_operations"]["system_status"]["failed"] == 1
            assert stats["basic_recovery"]["attempts"] == 0
            assert client.device.missed_heartbeat_count == 0
            assert pump.failed_tx in client._recent
            assert pump.failed_tx not in client.collector._transactions
            assert pump.failed_tx not in client.collector._waiters
            assert client.queue.statistics.failed == 1
            assert client.queue.statistics.timed_out == 0
            assert stats["module_values_only_fallbacks"] == 0
            module_reads_at_failure = client.communication_details["read_operations"]["module_status"]["completed"]
            await wait_until(lambda: client.communication_details["read_operations"]["module_status"]["completed"] > module_reads_at_failure)
            assert client.state.system_status.is_stale
            # The next scheduled system query receives the late pages from the
            # failed transaction followed by its own valid response.
            await wait_until(lambda: client.state.system_status.available and scheduler.get_refresh_info(scheduler.SYSTEM_STATUS).last_error is None)
            assert client.state.system_status.data[0].raw_value == 215
            assert client.state.system_status.last_updated > old_system.last_updated
            assert client.state.module_status.available
            assert pump.connections == 1
            assert client.state.session_id == session
            assert pump.failed_tx not in client._recent_external
            assert pump.commands[1, TuyaDevice33.CMD_HEARTBEAT] > 3
            assert not pump.control_writes
            assert sum("Scheduled refresh failed for system_status" in record.message for record in caplog.records) == 1
    finally:
        await scheduler.stop()
    await asyncio.wait_for(client.queue.wait_idle(), 2)
    assert not client.collector._transactions and not client.collector._waiters


@pytest.mark.asyncio
async def test_duplicate_reordered_and_foreign_pages_over_tcp(simulation, caplog):
    client, pump = simulation
    session = client.state.session_id
    pump.system_fault = "collision_duplicate"
    with caplog.at_level(logging.WARNING):
        values = await client.read_system_status()
    assert [value.raw_value for value in values] == [215, 30]
    assert client.state.system_status.available
    assert client.state.session_id == session
    assert pump.external_tx in client._recent_external
    assert any("Possible transaction collision" in record.message for record in caplog.records)
    assert client.communication_details["response_timeouts"] == 0
    assert not client.collector._transactions and not client.collector._waiters
    assert pump.connections == 1


@pytest.mark.asyncio
async def test_missing_heartbeats_with_continuing_basic_reports_reconnects(simulation):
    client, pump = simulation
    session = client.state.session_id
    initial_reports = pump.basic_sent[1]
    pump.heartbeat_loss_session = 1
    await wait_until(lambda: client.state.is_ready and client.state.session_id != session)
    assert pump.connections == 2
    assert pump.ignored_heartbeats == 3
    assert pump.basic_sent[1] > initial_reports
    assert client.device.missed_heartbeat_count == 3
    assert client.state.zone1.available and client.state.dhw.available
    assert client.communication_details["basic_recovery"]["attempts"] == 0
    assert client.connection_statistics["ended_sessions"] == 1
    assert client.communication_details["last_session_failure_reason"] == "connection_io"
    assert not pump.control_writes


@pytest.mark.asyncio
async def test_socket_closes_during_system_read_recovers_on_new_session(simulation):
    client, pump = simulation
    session = client.state.session_id
    pump.system_fault = "disconnect"
    with pytest.raises((ConnectionError, HeatmiRequestCancelledError)):
        await asyncio.wait_for(client.read_system_status(), 3)
    await wait_until(lambda: client.state.is_ready and client.state.session_id != session)
    assert pump.connections == 2
    assert client.state.system_status.available and client.state.system_status.session_id != session
    assert client.state.module_status.available
    assert client.communication_details["response_timeouts"] == 0
    # TCP FIN and RST may surface as EOF or an I/O error on different OSes.
    assert client.communication_details["last_session_failure_reason"] in ("connection_eof", "connection_io")
    assert not client.collector._transactions and not client.collector._waiters
    assert not pump.control_writes
    values = await client.read_system_status()
    assert values[0].raw_value == 215


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ("applied", "not_applied"))
async def test_socket_closes_after_control_ack_verifies_before_replay(simulation, fault):
    client, pump = simulation
    session = client.state.session_id
    pump.control_fault = fault
    await asyncio.wait_for(client.set_dhw_temperature(49), 5)
    assert client.state.is_ready and client.state.session_id != session
    assert pump.connections == 2
    assert client.state.dhw.data.target_temperature == 49
    assert pump.dhw_target == 49
    expected_writes = [(1, 49)] if fault == "applied" else [(1, 49), (2, 49)]
    assert pump.control_writes == expected_writes
    assert client.operation_statistics["write_attempts"] == len(expected_writes)
    assert client.operation_statistics["write_retries"] == len(expected_writes) - 1
    assert client.operation_statistics["failed_controls"] == 0
    assert client._active_control is None
    await asyncio.wait_for(client.queue.wait_idle(), 2)


@pytest.mark.asyncio
async def test_external_parameter_report_during_system_read_triggers_fresh_group_read(simulation):
    client, pump = simulation
    session = client.state.session_id
    await client.read_parameter_group(0)
    assert client.state.get_parameter_group(0).data[0].raw_value == 30
    pump.system_fault = "external_group"
    values = await client.read_system_status()
    assert values[0].raw_value == 215
    await wait_until(lambda: client.state.get_parameter_group(0).data[0].raw_value == 35)
    await asyncio.wait_for(client.queue.wait_idle(), 2)
    assert len(pump.group_reads) == 2
    assert all(connection == 1 for connection, _ in pump.group_reads)
    assert pump.external_tx in client._recent_external
    assert client.state.session_id == session
    assert pump.connections == 1
    assert client.operation_statistics["failed_reads"] == 0
    assert not pump.control_writes
    assert not client.collector._transactions and not client.collector._waiters
