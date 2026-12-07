"""Unit tests for Heatmi DHW control operations."""

import asyncio
import base64

from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

from custom_components.heatmi_local.heatmi.client import HeatmiClient
from custom_components.heatmi_local.heatmi.decoders.basic import (
    HeatPumpBasicState,
    HeatPumpDhwState,
)
from custom_components.heatmi_local.heatmi.exceptions import (
    HeatmiNotReadyError,
    HeatmiControlValidationError,
    HeatmiControlConfirmationError,
)


class FakeDevice:
    """Simulated Tuya device."""

    def __init__(self):

        self.set_dps = AsyncMock()


def create_client():
    """Create a synchronized client without network communication."""

    client = HeatmiClient(
        FakeDevice(),
        AsyncMock(),
        AsyncMock(),
    )

    client.DHW_CONFIRMATION_TIMEOUT = 0.05
    client.DHW_CONFIRMATION_CHECK_INTERVAL = 0.005

    session_id = client.state.start_session()

    dhw = HeatPumpDhwState(
        dps_id=110,
        enabled=True,
        target_temperature=45,
        min_temperature=30,
        max_temperature=60,
        current_temperature=42.5,
        heating_active=False,
        raw_data=bytes(244),
    )

    client.state.update_basic(
        HeatPumpBasicState(dhw=dhw),
        session_id,
    )

    client.state.set_ready(session_id)

    return client


def update_dhw(client, enabled, temperature):
    """Simulate a new DHW report."""

    dhw = replace(
        client.state.dhw.data,
        enabled=enabled,
        target_temperature=temperature,
    )

    client.state.update_basic(
        HeatPumpBasicState(dhw=dhw),
        client.state.session_id,
    )


def enable_automatic_confirmation(client):
    """Automatically confirm every DHW command."""

    async def set_dps(dps_id, payload):

        assert dps_id == 111

        data = base64.b64decode(payload)

        assert len(data) == 244
        assert data[0] == 0
        assert data[1] in (0, 1)
        assert data[4:] == bytes(240)

        enabled = data[1] == 1

        temperature = int.from_bytes(data[2:4], "big")

        update_dhw(client, enabled, temperature)

    client.device.set_dps.side_effect = set_dps


# ------------------------------------------------------------------
# Basic DHW control
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_set_dhw_enabled():

    client = create_client()

    enable_automatic_confirmation(client)

    await client.queue.start()

    try:

        await client.set_dhw_enabled(False)

        assert client.state.dhw.data.enabled is False
        assert client.state.dhw.data.target_temperature == 45

        client.device.set_dps.assert_awaited_once()

    finally:

        await client.queue.stop()


@pytest.mark.asyncio
async def test_enable_disabled_dhw():

    client = create_client()

    update_dhw(client, False, 45)

    enable_automatic_confirmation(client)

    await client.queue.start()

    try:

        await client.set_dhw_enabled(True)

        assert client.state.dhw.data.enabled is True
        assert client.state.dhw.data.target_temperature == 45

        client.device.set_dps.assert_awaited_once()

    finally:

        await client.queue.stop()


@pytest.mark.asyncio
async def test_set_dhw_temperature():

    client = create_client()

    enable_automatic_confirmation(client)

    await client.queue.start()

    try:

        await client.set_dhw_temperature(50)

        assert client.state.dhw.data.enabled is True
        assert client.state.dhw.data.target_temperature == 50

        client.device.set_dps.assert_awaited_once()

    finally:

        await client.queue.stop()


@pytest.mark.asyncio
async def test_set_dhw_both_values():

    client = create_client()

    enable_automatic_confirmation(client)

    await client.queue.start()

    try:

        await client.set_dhw(False, 50)

        assert client.state.dhw.data.enabled is False
        assert client.state.dhw.data.target_temperature == 50

        client.device.set_dps.assert_awaited_once()

    finally:

        await client.queue.stop()


@pytest.mark.asyncio
async def test_temperature_change_preserves_disabled_state():

    client = create_client()

    update_dhw(client, False, 45)

    enable_automatic_confirmation(client)

    await client.queue.start()

    try:

        await client.set_dhw_temperature(50)

        assert client.state.dhw.data.enabled is False
        assert client.state.dhw.data.target_temperature == 50

        client.device.set_dps.assert_awaited_once()

    finally:

        await client.queue.stop()


# ------------------------------------------------------------------
# Unchanged values
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_unchanged_values_do_not_send_command():

    client = create_client()

    await client.queue.start()

    try:

        await client.set_dhw(True, 45)

        client.device.set_dps.assert_not_awaited()

    finally:

        await client.queue.stop()


@pytest.mark.asyncio
async def test_unchanged_enabled_does_not_send_command():

    client = create_client()

    await client.queue.start()

    try:

        await client.set_dhw_enabled(True)

        client.device.set_dps.assert_not_awaited()

    finally:

        await client.queue.stop()


@pytest.mark.asyncio
async def test_unchanged_temperature_does_not_send_command():

    client = create_client()

    await client.queue.start()

    try:

        await client.set_dhw_temperature(45)

        client.device.set_dps.assert_not_awaited()

    finally:

        await client.queue.stop()


# ------------------------------------------------------------------
# Temperature validation
# ------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "temperature",
    [
        29,
        61,
        -1,
        65536,
        45.5,
        True,
        False,
        "45",
        None,
    ],
)
async def test_invalid_temperature(temperature):

    client = create_client()

    await client.queue.start()

    try:

        with pytest.raises(HeatmiControlValidationError):

            await client.set_dhw_temperature(temperature)

        client.device.set_dps.assert_not_awaited()

    finally:

        await client.queue.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("temperature", [30, 60])
async def test_temperature_limits(temperature):

    client = create_client()

    enable_automatic_confirmation(client)

    await client.queue.start()

    try:

        await client.set_dhw_temperature(temperature)

        assert client.state.dhw.data.target_temperature == temperature

        client.device.set_dps.assert_awaited_once()

    finally:

        await client.queue.stop()


@pytest.mark.asyncio
async def test_dynamic_temperature_limits():

    client = create_client()

    dhw = replace(
        client.state.dhw.data,
        min_temperature=40,
        max_temperature=55,
    )

    client.state.update_basic(
        HeatPumpBasicState(dhw=dhw),
        client.state.session_id,
    )

    enable_automatic_confirmation(client)

    await client.queue.start()

    try:

        with pytest.raises(HeatmiControlValidationError):

            await client.set_dhw_temperature(39)

        with pytest.raises(HeatmiControlValidationError):

            await client.set_dhw_temperature(56)

        client.device.set_dps.assert_not_awaited()

        await client.set_dhw_temperature(55)

        assert client.state.dhw.data.target_temperature == 55

        client.device.set_dps.assert_awaited_once()

    finally:

        await client.queue.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "minimum, maximum",
    [
        (60, 30),
        (-1, 60),
        (30, 65536),
    ],
)
async def test_invalid_reported_temperature_limits(minimum, maximum):

    client = create_client()

    dhw = replace(
        client.state.dhw.data,
        min_temperature=minimum,
        max_temperature=maximum,
    )

    client.state.update_basic(
        HeatPumpBasicState(dhw=dhw),
        client.state.session_id,
    )

    await client.queue.start()

    try:

        with pytest.raises(HeatmiControlValidationError):

            await client.set_dhw_temperature(50)

        client.device.set_dps.assert_not_awaited()

    finally:

        await client.queue.stop()


# ------------------------------------------------------------------
# Enabled state validation
# ------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "enabled",
    [0, 1, None, "true", "false"],
)
async def test_invalid_enabled_value(enabled):

    client = create_client()

    with pytest.raises(HeatmiControlValidationError):

        await client.set_dhw_enabled(enabled)

    client.device.set_dps.assert_not_awaited()


@pytest.mark.asyncio
async def test_unknown_enabled_state():

    client = create_client()

    update_dhw(client, None, 45)

    await client.queue.start()

    try:

        with pytest.raises(HeatmiControlValidationError):

            await client.set_dhw_temperature(50)

        client.device.set_dps.assert_not_awaited()

    finally:

        await client.queue.stop()


# ------------------------------------------------------------------
# Combined command validation
# ------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "enabled, temperature",
    [
        (None, 45),
        (1, 45),
        ("true", 45),
        (True, None),
        (True, 45.5),
        (True, True),
        (True, 29),
        (True, 61),
    ],
)
async def test_invalid_combined_command(enabled, temperature):

    client = create_client()

    await client.queue.start()

    try:

        with pytest.raises(HeatmiControlValidationError):

            await client.set_dhw(enabled, temperature)

        client.device.set_dps.assert_not_awaited()

    finally:

        await client.queue.stop()


# ------------------------------------------------------------------
# Connection and session validation
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_control_when_disconnected():

    client = create_client()

    client.state.set_disconnected(client.state.session_id)

    with pytest.raises(HeatmiNotReadyError):

        await client.set_dhw_temperature(50)

    client.device.set_dps.assert_not_awaited()


@pytest.mark.asyncio
async def test_control_during_synchronization():

    client = create_client()

    client.state.start_session()

    with pytest.raises(HeatmiNotReadyError):

        await client.set_dhw_temperature(50)

    client.device.set_dps.assert_not_awaited()


@pytest.mark.asyncio
async def test_control_when_dhw_unavailable():

    client = create_client()

    client.state.set_section_error(
        client.state.SECTION_DHW,
        "Simulated error",
        client.state.session_id,
    )

    await client.queue.start()

    try:

        with pytest.raises(HeatmiNotReadyError):

            await client.set_dhw_temperature(50)

        client.device.set_dps.assert_not_awaited()

    finally:

        await client.queue.stop()


@pytest.mark.asyncio
async def test_control_when_connection_lost():

    client = create_client()

    client._lost.set()

    with pytest.raises(HeatmiNotReadyError):

        await client.set_dhw_temperature(50)

    client.device.set_dps.assert_not_awaited()


@pytest.mark.asyncio
async def test_old_session_command_is_rejected():

    client = create_client()

    previous_session = client.state.session_id

    client.state.start_session()

    update_dhw(client, True, 45)

    client.state.set_ready(client.state.session_id)

    with pytest.raises(HeatmiNotReadyError):

        await client._execute_dhw_control(
            False,
            50,
            previous_session,
        )

    client.device.set_dps.assert_not_awaited()


# ------------------------------------------------------------------
# Confirmation and retries
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_confirmation_timeout():

    client = create_client()

    await client.queue.start()

    try:

        with pytest.raises(HeatmiControlConfirmationError):

            await client.set_dhw_temperature(50)

        assert client.device.set_dps.await_count == 3

        assert client.state.dhw.data.target_temperature == 45

    finally:

        await client.queue.stop()


@pytest.mark.asyncio
async def test_retry_success():

    client = create_client()

    async def set_dps(dps_id, payload):

        if client.device.set_dps.await_count == 2:

            update_dhw(client, True, 50)

    client.device.set_dps.side_effect = set_dps

    await client.queue.start()

    try:

        await client.set_dhw_temperature(50)

        assert client.device.set_dps.await_count == 2

        assert client.state.dhw.data.target_temperature == 50

    finally:

        await client.queue.stop()


@pytest.mark.asyncio
async def test_partial_confirmation_is_not_success():

    client = create_client()

    async def set_dps(dps_id, payload):

        update_dhw(client, True, 50)

    client.device.set_dps.side_effect = set_dps

    await client.queue.start()

    try:

        with pytest.raises(HeatmiControlConfirmationError):

            await client.set_dhw(False, 50)

        assert client.device.set_dps.await_count == 3

    finally:

        await client.queue.stop()


@pytest.mark.asyncio
async def test_unrelated_report_does_not_confirm_command():

    client = create_client()

    async def set_dps(dps_id, payload):

        dhw = replace(
            client.state.dhw.data,
            current_temperature=43.0,
        )

        client.state.update_basic(
            HeatPumpBasicState(dhw=dhw),
            client.state.session_id,
        )

    client.device.set_dps.side_effect = set_dps

    await client.queue.start()

    try:

        with pytest.raises(HeatmiControlConfirmationError):

            await client.set_dhw_temperature(50)

        assert client.device.set_dps.await_count == 3

        assert client.state.dhw.data.current_temperature == 43.0
        assert client.state.dhw.data.target_temperature == 45

    finally:

        await client.queue.stop()


@pytest.mark.asyncio
async def test_no_retry_after_disconnect():

    client = create_client()

    async def set_dps(dps_id, payload):

        client._lost.set()

        client.state.set_disconnected(
            client.state.session_id,
            "Simulated disconnect",
            True,
        )

    client.device.set_dps.side_effect = set_dps

    await client.queue.start()

    try:

        with pytest.raises(HeatmiNotReadyError):

            await client.set_dhw_temperature(50)

        client.device.set_dps.assert_awaited_once()

    finally:

        await client.queue.stop()


@pytest.mark.asyncio
async def test_send_error_is_not_retried():

    client = create_client()

    client.device.set_dps.side_effect = ConnectionError(
        "Simulated send error"
    )

    await client.queue.start()

    try:

        with pytest.raises(ConnectionError):

            await client.set_dhw_temperature(50)

        client.device.set_dps.assert_awaited_once()

        assert client.state.dhw.data.target_temperature == 45

    finally:

        await client.queue.stop()


# ------------------------------------------------------------------
# State consistency
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_no_optimistic_state_update():

    client = create_client()

    async def set_dps(dps_id, payload):

        assert client.state.dhw.data.target_temperature == 45

        await asyncio.sleep(0.01)

        assert client.state.dhw.data.target_temperature == 45

        update_dhw(client, True, 50)

    client.device.set_dps.side_effect = set_dps

    await client.queue.start()

    try:

        await client.set_dhw_temperature(50)

        assert client.state.dhw.data.target_temperature == 50

    finally:

        await client.queue.stop()


@pytest.mark.asyncio
async def test_concurrent_commands_preserve_latest_values():

    client = create_client()

    enable_automatic_confirmation(client)

    await client.queue.start()

    try:

        await asyncio.gather(
            client.set_dhw_enabled(False),
            client.set_dhw_temperature(50),
        )

        assert client.state.dhw.data.enabled is False
        assert client.state.dhw.data.target_temperature == 50

        assert client.device.set_dps.await_count == 2

        first_call = client.device.set_dps.await_args_list[0]
        second_call = client.device.set_dps.await_args_list[1]

        first_payload = base64.b64decode(first_call.args[1])
        second_payload = base64.b64decode(second_call.args[1])

        assert first_payload[1] == 0
        assert int.from_bytes(first_payload[2:4], "big") == 45

        assert second_payload[1] == 0
        assert int.from_bytes(second_payload[2:4], "big") == 50

    finally:

        await client.queue.stop()


@pytest.mark.asyncio
async def test_queue_continues_after_control_error():

    client = create_client()

    enable_automatic_confirmation(client)

    await client.queue.start()

    try:

        with pytest.raises(HeatmiControlValidationError):

            await client.set_dhw_temperature(70)

        client.device.set_dps.assert_not_awaited()

        await client.set_dhw_temperature(50)

        assert client.state.dhw.data.target_temperature == 50

        client.device.set_dps.assert_awaited_once()

    finally:

        await client.queue.stop()