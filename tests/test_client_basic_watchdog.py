"""Freshness watchdog for spontaneous DPS reports without a real pump."""

import asyncio
import base64
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from custom_components.heatmi_local.heatmi import client as client_module
from custom_components.heatmi_local.heatmi.client import HeatmiClient
from custom_components.heatmi_local.heatmi.dictionary import HeatmiDictionary
from custom_components.heatmi_local.heatmi.dictionary_overrides import HeatmiDictionaryOverrides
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
    client.device.get_dps.assert_not_awaited()
    client.device.set_dps.assert_not_awaited()

    client._on_dps(report(dps))
    restored = getattr(client.state, section)
    assert restored.available and not restored.is_stale and restored.last_error is None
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
        client._on_dps(report(106, 108, 110))

    monkeypatch.setattr(client, "_synchronize", synchronize)
    await client.start()
    try:
        async with asyncio.timeout(2):
            while not client.state.is_ready or not client.state.zone1.is_stale:
                await asyncio.sleep(0.005)
        assert client.state.is_ready
        assert all(getattr(client.state, section).is_stale for _, section in SECTIONS)
        assert any(t.get_name() == "heatmi-basic-watchdog" for t in asyncio.all_tasks())
    finally:
        await client.stop()
    assert not any(t.get_name() == "heatmi-basic-watchdog" for t in asyncio.all_tasks())
    client.device.get_dps.assert_not_awaited()
    client.device.set_dps.assert_not_awaited()
