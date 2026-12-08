"""Module status optimization, compatibility fallback and optional response handling."""

import asyncio
import base64
import struct
from unittest.mock import AsyncMock, Mock

import pytest
import pytest_asyncio

from custom_components.heatmi_local.heatmi.client import HeatmiClient
from custom_components.heatmi_local.heatmi.collector import HeatPumpResponseTimeout
from custom_components.heatmi_local.heatmi.dictionary import HeatmiDictionary
from custom_components.heatmi_local.heatmi.dictionary_overrides import HeatmiDictionaryOverrides
from custom_components.heatmi_local.heatmi.dictionary_resolver import HeatmiDictionaryResolver
from custom_components.heatmi_local.heatmi.requests import HeatmiRequestBuilder as Builder


def definition(parameter_id, name):
    data = name.encode("utf-16-be")
    return struct.pack(">HH", parameter_id, len(data)) + data


def value(parameter_id, raw=200, precision=1, unit=1, flags=0):
    return struct.pack(">HHBBH", parameter_id, flags, precision, unit, raw)


DEFINITIONS = definition(0x145, "BAK") + definition(0x146, "Temperature") + definition(0x148, "Pressure")
VALUES = value(0x146) + value(0x148, raw=235, precision=2, unit=5)


def report(client, tx, response_type, records=b"", total=1, page=0):
    header = tx + bytes((total, page, response_type, 0, 0))
    payload = (header + records).ljust(244, b"\x00")
    client._on_dps({"dps": {"118": base64.b64encode(payload).decode("ascii")}})


class Pump:
    def __init__(self, client):
        self.client = client
        self.sent = []
        self.fast_values = VALUES
        self.fast_timeout = False
        self.fast_returns_full = False
        self.fast_error = None
        self.full_values = VALUES
        self.definitions = DEFINITIONS

    async def send(self, dps, payload):
        data = base64.b64decode(payload)
        assert dps == 117
        assert data[4] == 5
        assert data[6:] == bytes(238)
        tx = data[:4]
        self.sent.append((data[5], tx))
        if data[5] == 4:
            if self.fast_error is not None:
                raise self.fast_error
            if self.fast_returns_full:
                report(self.client, tx, 14)
                report(self.client, tx, 6, self.definitions)
            if not self.fast_timeout:
                report(self.client, tx, 7, self.fast_values)
            return
        report(self.client, tx, 14)
        report(self.client, tx, 6, self.definitions)
        report(self.client, tx, 7, self.full_values)

    @property
    def modes(self):
        return [mode for mode, _ in self.sent]


@pytest_asyncio.fixture
async def environment():
    device = Mock()
    storage = Mock(save=AsyncMock())
    client = HeatmiClient(device, storage, Mock())
    dictionary = HeatmiDictionary(device_id="test")
    # Even an existing on-disk dictionary must not bypass full startup sync.
    dictionary.update_module_status_definitions({0x145: "BAK", 0x146: "Old name"})
    client.resolver = HeatmiDictionaryResolver(dictionary, HeatmiDictionaryOverrides(device_id="test"))
    session = client.state.start_session()
    client.state.set_ready(session)
    pump = Pump(client)
    device.set_dps = AsyncMock(side_effect=pump.send)
    await client.queue.start()
    try:
        yield client, pump, storage
    finally:
        await client.queue.stop()
        client.collector.clear()


def test_values_only_request_wire_format():
    tx = 0x02A1B2C3
    full = Builder.module_status(tx)
    fast = Builder.module_status(tx, values_only=True)
    assert full.data == bytes.fromhex("02 A1 B2 C3 05 00") + bytes(238)
    assert fast.data == bytes.fromhex("02 A1 B2 C3 05 04") + bytes(238)
    assert full.dps_id == fast.dps_id == 117
    assert full.response_types == (6, 7)
    assert fast.response_types == (7,)
    assert Builder.RESPONSE_MODULE_ADDITIONAL == 14
    with pytest.raises(TypeError):
        Builder.module_status(tx, values_only=1)


@pytest.mark.asyncio
async def test_full_then_fast_without_dictionary_write(environment, caplog):
    client, pump, storage = environment
    full = await client.read_module_status()
    assert len(full) == 2  # BAK definition has no value record.
    assert client.resolver.dictionary.module_status.definitions[0x145] == "BAK"
    storage.save.assert_awaited_once()
    dictionary = client.resolver.dictionary
    pump.fast_values = value(0x148, 236, 2, 5) + value(0x146, 215, flags=1)
    fast = await client.read_module_status()
    assert {item.id: item.numeric_value for item in fast} == {0x146: 21.5, 0x148: 2.36}
    assert {item.id: item.name for item in fast} == {0x146: "Temperature", 0x148: "Pressure"}
    assert client.state.module_status.available
    assert client.state.module_status.data == tuple(sorted(fast, key=lambda x: x.id))
    assert client.resolver.dictionary is dictionary
    storage.save.assert_awaited_once()
    assert pump.modes == [0, 4]
    assert len({tx for _, tx in pump.sent}) == 2
    assert not client._recent_external
    assert "collision" not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_values", [b"", value(0x146), VALUES + value(0x149), value(0x146, precision=2) + value(0x148, 235, 2, 5), value(0x146, precision=7), VALUES + value(0x146, raw=300)])
async def test_invalid_fast_read_falls_back_and_stays_full(environment, bad_values):
    client, pump, storage = environment
    await client.read_module_status()
    pump.fast_values = bad_values
    pump.full_values = value(0x146, 230) + value(0x148, 250, 2, 5)
    result = await client.read_module_status()
    assert [item.raw_value for item in result] == [230, 250]
    assert client.state.module_status.available
    assert client.operation_statistics["failed_reads"] == 0
    assert pump.modes == [0, 4, 0]
    await client.read_module_status()
    assert pump.modes == [0, 4, 0, 0]
    assert len({tx for _, tx in pump.sent}) == 4
    storage.save.assert_awaited_once()


@pytest.mark.asyncio
async def test_timeout_falls_back_and_late_page_is_ignored(environment, monkeypatch):
    client, pump, _ = environment
    await client.read_module_status()
    pump.fast_timeout = True
    original = client.collector.wait_for_responses

    async def wait(tx, types, timeout):
        assert timeout == 30
        await original(tx, types, timeout=0.01)

    monkeypatch.setattr(client.collector, "wait_for_responses", wait)
    await client.read_module_status()
    assert pump.modes == [0, 4, 0]
    old_tx = pump.sent[1][1]
    section = client.state.module_status
    report(client, old_tx, 7, value(0x146, 999))
    assert client.state.module_status is section
    assert client.collector.get_pages(int.from_bytes(old_tx, "big"), 7) == []
    await client.read_module_status()
    assert pump.modes == [0, 4, 0, 0]


@pytest.mark.asyncio
async def test_reconnect_requires_full_and_reenables_fast(environment):
    client, pump, _ = environment
    await client.read_module_status()
    pump.fast_values = b""
    await client.read_module_status()
    session = client.state.start_session()
    client.state.set_ready(session)
    pump.fast_values = VALUES
    await client.read_module_status()
    await client.read_module_status()
    assert pump.modes == [0, 4, 0, 0, 4]


@pytest.mark.asyncio
async def test_connection_error_does_not_retry(environment):
    client, pump, _ = environment
    await client.read_module_status()
    pump.fast_error = ConnectionError("Disconnected")
    with pytest.raises(ConnectionError):
        await client.read_module_status()
    assert pump.modes == [0, 4]


@pytest.mark.asyncio
async def test_cancellation_does_not_retry(environment):
    client, pump, _ = environment
    await client.read_module_status()
    pump.fast_error = asyncio.CancelledError()
    # Exercise the operation directly, rather than cancelling a queue waiter.
    with pytest.raises(asyncio.CancelledError):
        await client._module()
    assert pump.modes == [0, 4]
    assert client._active_tx is None


@pytest.mark.asyncio
async def test_optional_response_alone_cannot_complete_exchange(environment, monkeypatch, caplog):
    client, pump, _ = environment
    original = client.collector.wait_for_responses

    async def wait(tx, types, timeout):
        await original(tx, types, timeout=0.01)

    async def send(dps, payload):
        tx = base64.b64decode(payload)[:4]
        report(client, tx, 14)
        report(client, tx, 14, b"\x01\x02")
        report(client, b"\x02\xaa\xbb\xcc", 14)

    monkeypatch.setattr(client.collector, "wait_for_responses", wait)
    client.device.set_dps.side_effect = send
    with pytest.raises(HeatPumpResponseTimeout) as exc:
        await client.read_module_status()
    assert exc.value.missing_types == (6, 7)
    assert not client._recent_external
    assert not client.state.module_status.available
    assert "collision" not in caplog.text
    assert pump.modes == []


@pytest.mark.asyncio
async def test_other_wrong_response_still_warns(environment, caplog):
    client, pump, _ = environment

    async def send(dps, payload):
        tx = base64.b64decode(payload)[:4]
        report(client, tx, 12)
        await pump.send(dps, payload)
        report(client, tx, 14, b"\x01")

    client.device.set_dps.side_effect = send
    await client.read_module_status()
    assert "Possible transaction collision" in caplog.text
    assert sum("Possible transaction collision" in r.message for r in caplog.records) == 1
    assert client.state.module_status.available


@pytest.mark.asyncio
async def test_firmware_ignores_fast_flag(environment, caplog):
    client, pump, _ = environment
    await client.read_module_status()
    pump.fast_returns_full = True
    await client.read_module_status()
    await client.read_module_status()
    assert pump.modes == [0, 4, 0, 0]
    assert not client._active_module_full_response
    assert not client._recent_external
    assert "collision" not in caplog.text


@pytest.mark.asyncio
async def test_fallback_failure_preserves_previous_values_as_stale(environment):
    client, pump, _ = environment
    await client.read_module_status()
    previous = client.state.module_status.data
    pump.fast_values = b""
    pump.full_values = b""
    with pytest.raises(ValueError, match="Empty module status"):
        await client.read_module_status()
    assert pump.modes == [0, 4, 0]
    assert not client.state.module_status.available
    assert client.state.module_status.data == previous
    assert client.operation_statistics["failed_reads"] == 1
    pump.full_values = VALUES
    await client.read_module_status()
    assert pump.modes == [0, 4, 0, 0]
    assert client.state.module_status.available
