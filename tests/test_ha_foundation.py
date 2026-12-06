
"""Tests for the Heatmi Local integration foundation."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.heatmi_local.coordinator import HeatmiCoordinator
from custom_components.heatmi_local.validation import is_valid_device_id


@pytest.mark.parametrize(
    "device_id",
    [
        "bf1234567890abcdef",
        "Heatmi-123_ABC",
        "Heatmi 01",
        "heatmi@123+ABC",
        "Pompa_ciepła.01",
        "Heatmi#01",
        "Heatmi$01",
        "Heatmi%01",
        "Heatmi&01",
        "Heatmi=01",
        "Heatmi(01)",
        "Heatmi[01]",
        "Heatmi{01}",
        ".heatmi",
        "a",
        "a" * 255,
        "ą" * 127,
        "😀" * 63,
    ],
)
def test_valid_device_id(device_id):
    assert is_valid_device_id(device_id)


@pytest.mark.parametrize(
    "device_id",
    [
        None,
        123,
        True,
        b"heatmi",
        "",
        " ",
        ".",
        "..",
        "../heatmi",
        "..\\heatmi",
        "heatmi/123",
        "heatmi\\123",
        "heatmi:123",
        'heatmi"123',
        "heatmi<123",
        "heatmi>123",
        "heatmi|123",
        "heatmi?123",
        "heatmi*123",
        "heatmi.",
        "heatmi ",
        "CON",
        "con",
        "CON.txt",
        "PRN",
        "AUX",
        "NUL",
        "NUL.json",
        "CONIN$",
        "CONOUT$",
        "COM1",
        "COM9",
        "COM¹",
        "COM²",
        "COM³",
        "LPT1",
        "LPT9",
        "LPT¹",
        "LPT²",
        "LPT³",
        "LPT1.txt",
        "a" * 256,
        "ą" * 128,
        "😀" * 64,
        "\ud800",
    ],
)
def test_invalid_device_id(device_id):
    assert not is_valid_device_id(device_id)


@pytest.mark.parametrize("character", range(32))
def test_control_characters(character):
    assert not is_valid_device_id(f"heatmi{chr(character)}123")


@pytest.fixture
def runtime():
    client = MagicMock()
    client.start = AsyncMock()
    client.stop = AsyncMock()
    client.state.is_ready = False

    scheduler = MagicMock()
    scheduler.start = AsyncMock()
    scheduler.stop = AsyncMock()

    coordinator = HeatmiCoordinator(client, scheduler)

    return coordinator, client, scheduler


def test_initial_state(runtime):
    coordinator, client, _ = runtime

    assert not coordinator.is_running
    assert not coordinator.available
    assert coordinator.state is client.state


@pytest.mark.asyncio
async def test_start(runtime):
    coordinator, client, scheduler = runtime

    await coordinator.async_start()

    assert coordinator.is_running

    client.start.assert_awaited_once()
    scheduler.start.assert_awaited_once()

    client.state.add_callback.assert_called_once_with(
        coordinator._on_state_changed
    )


@pytest.mark.asyncio
async def test_start_is_idempotent(runtime):
    coordinator, client, scheduler = runtime

    await coordinator.async_start()
    await coordinator.async_start()

    client.start.assert_awaited_once()
    scheduler.start.assert_awaited_once()
    client.state.add_callback.assert_called_once()


@pytest.mark.asyncio
async def test_stop(runtime):
    coordinator, client, scheduler = runtime

    await coordinator.async_start()
    await coordinator.async_stop()

    assert not coordinator.is_running

    scheduler.stop.assert_awaited_once()
    client.stop.assert_awaited_once()

    client.state.remove_callback.assert_called_once_with(
        coordinator._on_state_changed
    )


@pytest.mark.asyncio
async def test_stop_is_idempotent(runtime):
    coordinator, client, scheduler = runtime

    await coordinator.async_start()
    await coordinator.async_stop()
    await coordinator.async_stop()

    client.stop.assert_awaited_once()
    scheduler.stop.assert_awaited_once()


@pytest.mark.asyncio
async def test_stop_before_start(runtime):
    coordinator, client, scheduler = runtime

    await coordinator.async_stop()

    client.stop.assert_not_awaited()
    scheduler.stop.assert_not_awaited()


@pytest.mark.asyncio
async def test_restart(runtime):
    coordinator, client, scheduler = runtime

    await coordinator.async_start()
    await coordinator.async_stop()
    await coordinator.async_start()

    assert coordinator.is_running
    assert client.start.await_count == 2
    assert scheduler.start.await_count == 2

    await coordinator.async_stop()


@pytest.mark.asyncio
async def test_client_start_failure(runtime):
    coordinator, client, scheduler = runtime

    client.start.side_effect = RuntimeError("Client start failed")

    with pytest.raises(RuntimeError, match="Client start failed"):
        await coordinator.async_start()

    assert not coordinator.is_running

    scheduler.start.assert_not_awaited()
    scheduler.stop.assert_awaited_once()
    client.stop.assert_awaited_once()
    client.state.remove_callback.assert_called_once()


@pytest.mark.asyncio
async def test_scheduler_start_failure(runtime):
    coordinator, client, scheduler = runtime

    scheduler.start.side_effect = RuntimeError("Scheduler start failed")

    with pytest.raises(RuntimeError, match="Scheduler start failed"):
        await coordinator.async_start()

    assert not coordinator.is_running

    scheduler.stop.assert_awaited_once()
    client.stop.assert_awaited_once()
    client.state.remove_callback.assert_called_once()


@pytest.mark.asyncio
async def test_scheduler_stop_failure(runtime):
    coordinator, client, scheduler = runtime

    await coordinator.async_start()

    scheduler.stop.side_effect = RuntimeError("Scheduler stop failed")

    with pytest.raises(RuntimeError, match="Scheduler stop failed"):
        await coordinator.async_stop()

    assert not coordinator.is_running

    client.stop.assert_awaited_once()
    client.state.remove_callback.assert_called_once()


@pytest.mark.asyncio
async def test_client_stop_failure(runtime):
    coordinator, client, _ = runtime

    await coordinator.async_start()

    client.stop.side_effect = RuntimeError("Client stop failed")

    with pytest.raises(RuntimeError, match="Client stop failed"):
        await coordinator.async_stop()

    assert not coordinator.is_running
    client.state.remove_callback.assert_called_once()


def test_availability(runtime):
    coordinator, client, _ = runtime

    assert not coordinator.available

    client.state.is_ready = True
    assert coordinator.available

    client.state.is_ready = False
    assert not coordinator.available


def test_state_listener(runtime):
    coordinator, _, _ = runtime

    listener = MagicMock()

    coordinator.async_add_listener(listener)
    coordinator._on_state_changed(frozenset({"zone1"}))

    listener.assert_called_once_with()


def test_multiple_state_listeners(runtime):
    coordinator, _, _ = runtime

    first = MagicMock()
    second = MagicMock()

    coordinator.async_add_listener(first)
    coordinator.async_add_listener(second)

    coordinator._on_state_changed(frozenset({"dhw"}))

    first.assert_called_once_with()
    second.assert_called_once_with()


def test_remove_state_listener(runtime):
    coordinator, _, _ = runtime

    listener = MagicMock()

    remove = coordinator.async_add_listener(listener)
    remove()

    coordinator._on_state_changed(frozenset({"zone1"}))

    listener.assert_not_called()


def test_remove_listener_twice(runtime):
    coordinator, _, _ = runtime

    listener = MagicMock()

    remove = coordinator.async_add_listener(listener)

    remove()
    remove()

    coordinator._on_state_changed(frozenset({"zone1"}))

    listener.assert_not_called()


def test_listener_failure_does_not_block_others(runtime):
    coordinator, _, _ = runtime

    first = MagicMock(side_effect=RuntimeError("Listener failed"))
    second = MagicMock()

    coordinator.async_add_listener(first)
    coordinator.async_add_listener(second)

    coordinator._on_state_changed(frozenset({"zone1"}))

    first.assert_called_once()
    second.assert_called_once()


def test_listener_can_remove_itself(runtime):
    coordinator, _, _ = runtime

    calls = []

    def listener():
        calls.append(True)
        remove()

    remove = coordinator.async_add_listener(listener)

    coordinator._on_state_changed(frozenset({"zone1"}))
    coordinator._on_state_changed(frozenset({"zone1"}))

    assert len(calls) == 1
