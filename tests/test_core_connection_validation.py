"""Conservative connection rejection and private error reporting."""

import asyncio
import base64
import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.heatmi_local.heatmi.collector import HeatPumpResponseCollector
from custom_components.heatmi_local.heatmi.crypto import TuyaCrypto
from custom_components.heatmi_local.heatmi.device import TuyaDevice33
from custom_components.heatmi_local.heatmi.dictionary import HeatmiDictionary, HeatmiDictionaryVersionError
from custom_components.heatmi_local.heatmi.dictionary_overrides import HeatmiDictionaryOverrides
from custom_components.heatmi_local.heatmi.dictionary_overrides_storage import HeatmiJsonDictionaryOverridesStorage
from custom_components.heatmi_local.heatmi.dictionary_storage import HeatmiDictionaryDeviceMismatchError, HeatmiJsonDictionaryStorage
from custom_components.heatmi_local.heatmi.error_messages import safe_error_message
from custom_components.heatmi_local.heatmi.exceptions import HeatmiAuthenticationError, HeatmiNotReadyError, HeatmiUnsupportedDeviceError
from custom_components.heatmi_local.heatmi.packet import TuyaPacket33
from custom_components.heatmi_local.heatmi.state import HeatmiConnectionStatus, HeatmiState
from tests.test_client import make_client
from tests.test_client_control_recovery import running_pump, wait_until

KEY = "0123456789abcdef"
IDENTITY = "configured-device"
PRIVATE = "private-device-or-key"
BASIC = base64.b64encode(bytes(244)).decode()


def response_packet(sequence, response, *, encrypted=True, command=0x0A, key=KEY, return_code=0, header=False):
    body = json.dumps(response).encode()
    if encrypted:
        body = TuyaCrypto.encrypt_ecb(key.encode(), body)
    if header:
        body = TuyaDevice33.VERSION_HEADER + body
    return TuyaPacket33.build(sequence, command, return_code.to_bytes(4, "big") + body)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response,options,expected",
    [
        ({"devId": PRIVATE, "gwId": PRIVATE, "dps": {"1": True}}, {}, HeatmiAuthenticationError),
        ({"devId": PRIVATE, "gwId": PRIVATE, "dps": {"1": True}}, {"header": True}, HeatmiAuthenticationError),
        ({"devId": PRIVATE, "gwId": IDENTITY, "dps": {"1": True}}, {}, None),
        ({"devId": PRIVATE, "gwId": PRIVATE, "cid": "subdevice", "dps": {"1": True}}, {}, None),
        ({"devId": PRIVATE, "dps": {"1": True}}, {}, None),
        ({"devId": IDENTITY, "gwId": IDENTITY, "dps": {"106": BASIC, "110": BASIC}}, {}, None),
        ({"dps": {"106": False, "110": 20}}, {}, HeatmiUnsupportedDeviceError),
        ({"dps": {"106": 2.5, "110": True}}, {}, HeatmiUnsupportedDeviceError),
        ({"dps": {"106": False, "110": BASIC}}, {}, None),
        ({"dps": {"106": "invalid", "110": "invalid"}}, {}, None),
        ({"dps": {"106": False}}, {}, None),
        ({"dps": {"1": True, "2": 10}}, {}, None),
        ({"dps": {"106": None, "110": False}}, {}, None),
        ({"dps": {"106": False, "110": 20}}, {"encrypted": False}, None),
        ({"dps": {"106": False, "110": 20}}, {"command": 0x08}, None),
        ({"dps": {"106": False, "110": 20}}, {"sequence_delta": 1}, None),
        ({"dps": {"106": False, "110": 20}}, {"key": "fedcba9876543210"}, None),
        ({"dps": {"106": False, "110": 20}}, {"return_code": 1}, None),
    ],
)
async def test_query_evidence_requires_matching_encrypted_response(response, options, expected, caplog):
    device = TuyaDevice33("127.0.0.1", IDENTITY, KEY)
    device._reader = asyncio.StreamReader()
    device._writer = MagicMock()
    device._writer.is_closing.return_value = False
    device._writer.drain = AsyncMock()
    device._writer.wait_closed = AsyncMock()
    done = asyncio.Event()
    def on_report(report):
        if report["dps"].get("2") == "marker":
            done.set()
    device.add_dps_callback(on_report)
    caplog.set_level("DEBUG")
    try:
        await device.start_communication()
        sequence = await device.get_dps()
        options = dict(options)
        sequence += options.pop("sequence_delta", 0)
        device._reader.feed_data(response_packet(sequence, response, **options))
        device._reader.feed_data(response_packet(99, {"dps": {"2": "marker"}}, command=0x08))
        await asyncio.wait_for(done.wait(), 1)
        if expected is None:
            assert device.query_rejection is None
        else:
            assert isinstance(device.query_rejection, expected)
            assert PRIVATE not in str(device.query_rejection)
        assert PRIVATE not in caplog.text
        assert KEY not in caplog.text
    finally:
        await device.disconnect()


@pytest.mark.asyncio
@pytest.mark.parametrize("error_type,status", [
    (HeatmiAuthenticationError, HeatmiConnectionStatus.AUTHENTICATION_FAILED),
    (HeatmiUnsupportedDeviceError, HeatmiConnectionStatus.UNSUPPORTED_DEVICE),
])
async def test_terminal_failure_stops_reconnect_and_cleans_up(error_type, status, caplog):
    client = make_client()
    client.RECONNECT_DELAYS = (0.001,)
    client.BASIC_SYNC_TIMEOUT = 0.01
    client.device.query_rejection = error_type(PRIVATE)
    async def get_dps():
        client._on_dps({"dps": {"106": False, "110": 20}})
    client.device.get_dps = AsyncMock(side_effect=get_dps)
    try:
        await client.start()
        await asyncio.wait_for(asyncio.shield(client._task), 2)
        assert client.state.connection_status == status
        assert not client.state.is_ready
        assert not client.queue.is_running
        assert not client._recovery_enabled
        assert client.device.connect.await_count == 1
        client.device.disconnect.assert_awaited_once()
        assert PRIVATE not in client.state.last_connection_error
        assert PRIVATE not in caplog.text
        with pytest.raises(HeatmiNotReadyError):
            await client.set_dhw_temperature(50)
        client.device.set_dps.assert_not_awaited()
    finally:
        await client.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [TimeoutError(PRIVATE), OSError(PRIVATE), ValueError(PRIVATE)])
async def test_ambiguous_failures_keep_reconnecting(failure, caplog):
    client = make_client()
    client.RECONNECT_DELAYS = (0.001,)
    client.device.connect.side_effect = [failure, None]
    client._synchronize = AsyncMock()
    try:
        await client.start()
        await wait_until(lambda: client.state.is_ready)
        assert client.device.connect.await_count == 2
        assert PRIVATE not in caplog.text
    finally:
        await client.stop()


@pytest.mark.asyncio
async def test_incompatible_report_is_not_terminal_if_valid_basic_follows():
    client = make_client()
    client.BASIC_SYNC_TIMEOUT = 0.1
    client.device.query_rejection = HeatmiUnsupportedDeviceError(PRIVATE)
    client._read = AsyncMock()
    client.read_system_status = AsyncMock()
    client.read_module_status = AsyncMock()
    async def get_dps():
        client._on_dps({"dps": {"106": False, "110": 20}})
        client._on_dps({"dps": {"106": BASIC, "110": BASIC}})
    client.device.get_dps = AsyncMock(side_effect=get_dps)
    try:
        await client.start()
        await wait_until(lambda: client.state.is_ready)
        assert client.device.connect.await_count == 1
    finally:
        await client.stop()


@pytest.mark.asyncio
async def test_missing_dps_does_not_prove_unsupported_device():
    client = make_client()
    client.BASIC_SYNC_TIMEOUT = 0.01
    client.RECONNECT_DELAYS = (0.001,)
    client.device.query_rejection = None
    client.device.get_dps = AsyncMock()
    try:
        await client.start()
        await wait_until(lambda: client.device.connect.await_count >= 2)
        assert client._terminal_error is None
        assert not client.state.is_ready
    finally:
        await client.stop()


@pytest.mark.asyncio
async def test_terminal_rejection_prevents_suspended_write_replay():
    async with running_pump() as pump:
        pump.disconnect_writes = {1}
        pump.reconnect_gate.clear()
        control = asyncio.create_task(pump.control("dhw"))
        try:
            await wait_until(lambda: pump.session_count == 2)
            pump.client._on_error(HeatmiAuthenticationError(PRIVATE))
            with pytest.raises(HeatmiAuthenticationError) as caught:
                await asyncio.wait_for(control, 1)
            assert PRIVATE not in str(caught.value)
            await wait_until(lambda: pump.client._task.done())
            assert len(pump.writes) == 1
            assert pump.client.state.connection_status == HeatmiConnectionStatus.AUTHENTICATION_FAILED
            assert pump.client._active_control is None
        finally:
            if not control.done():
                control.cancel()
            await asyncio.gather(control, return_exceptions=True)


def test_terminal_state_rejects_stale_session():
    state = HeatmiState()
    old = state.start_session()
    current = state.start_session()
    assert not state.set_connection_failure(old, HeatmiConnectionStatus.UNSUPPORTED_DEVICE, "Rejected.")
    assert state.set_ready(current)
    assert state.set_connection_failure(current, HeatmiConnectionStatus.UNSUPPORTED_DEVICE, "Rejected.")
    assert not state.is_connected
    assert not state.is_ready
    with pytest.raises(ValueError):
        state.set_connection_failure(current, HeatmiConnectionStatus.CONNECTED, "Rejected.")


@pytest.mark.parametrize("error", [ValueError(PRIVATE), TimeoutError(PRIVATE), RuntimeError(PRIVATE), OSError(PRIVATE), HeatmiAuthenticationError(PRIVATE), HeatmiUnsupportedDeviceError(PRIVATE)])
def test_safe_error_message_never_copies_external_text(error):
    assert PRIVATE not in safe_error_message(error)


def test_callbacks_do_not_log_private_traceback(caplog):
    state = HeatmiState()
    collector = HeatPumpResponseCollector()
    def failed(*args):
        raise ValueError(PRIVATE)
    state.add_callback(failed)
    collector.add_page_callback(failed)
    collector.add_completed_callback(failed)
    state.start_session()
    collector.process_page(118, bytes.fromhex("00000001010004") + bytes(237))
    assert PRIVATE not in caplog.text
    assert "callback failed" in caplog.text


@pytest.mark.asyncio
async def test_dictionary_private_paths_and_ids_not_logged(tmp_path, caplog):
    path = tmp_path / PRIVATE / "dictionary.json"
    path.parent.mkdir()
    storage = HeatmiJsonDictionaryStorage(path, IDENTITY)
    path.write_text("{invalid", encoding="utf-8")
    await storage.load()
    assert PRIVATE not in caplog.text
    with pytest.raises(HeatmiDictionaryDeviceMismatchError) as caught:
        await storage.save(HeatmiDictionary(device_id=PRIVATE))
    assert PRIVATE not in str(caught.value)
    assert IDENTITY not in str(caught.value)


@pytest.mark.asyncio
async def test_override_private_ids_not_in_errors(tmp_path):
    storage = HeatmiJsonDictionaryOverridesStorage(tmp_path / PRIVATE / "overrides.json", IDENTITY)
    with pytest.raises(HeatmiDictionaryDeviceMismatchError) as caught:
        await storage.save(HeatmiDictionaryOverrides(device_id=PRIVATE))
    assert PRIVATE not in str(caught.value)
    assert IDENTITY not in str(caught.value)


@pytest.mark.parametrize("dictionary_class", [HeatmiDictionary, HeatmiDictionaryOverrides])
def test_invalid_schema_does_not_expose_input(dictionary_class):
    with pytest.raises(HeatmiDictionaryVersionError) as caught:
        dictionary_class.from_json(json.dumps({"schema_version": PRIVATE}))
    assert PRIVATE not in str(caught.value)
