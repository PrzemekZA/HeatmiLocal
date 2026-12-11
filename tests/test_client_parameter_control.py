"""Unit tests for Heatmi configuration parameter control operations."""

import asyncio
import base64

from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, call

import pytest

from custom_components.heatmi_local.heatmi.client import HeatmiClient
from custom_components.heatmi_local.heatmi.exceptions import (
    HeatmiNotReadyError,
    HeatmiControlValidationError,
    HeatmiControlConfirmationError,
)
from custom_components.heatmi_local.heatmi.request_queue import (
    HeatmiRequestPriority as Priority,
)

from tests.test_parameter_write_policy import (
    create_state,
    change_parameter,
    FLOOR_CURVES,
    RADIATOR_CURVES,
)


PARAMETER_ID = 0x01B5
GROUP_INDEX = 0
PARAMETER_INDEX = 26

ORIGINAL_VALUE = 4
REQUESTED_VALUE = 5


class FakeDevice:
    """Simulated Tuya device without network communication."""

    def __init__(self):

        self.set_dps = AsyncMock()


def update_parameter(client, raw_value, **changes):
    """Simulate a freshly received parameter value."""

    names = {
        0: "OFF",
        **{i: f"L{i}" for i in range(1, 9)},
        **{i + 8: f"H{i}" for i in range(1, 9)},
        17: "#9",
    }

    parameter = change_parameter(
        client.state,
        raw_value=raw_value,
        value=names.get(raw_value, str(raw_value)),
        **changes,
    )

    section = client.state.get_parameter_group.return_value

    section.available = True
    section.session_id = client.state.session_id

    return parameter


def create_client():
    """Create a synchronized client without network communication."""

    client = HeatmiClient(
        FakeDevice(),
        AsyncMock(),
        AsyncMock(),
    )

    client.PARAMETER_CONFIRMATION_DELAY = 0

    client.state = create_state()

    update_parameter(client, ORIGINAL_VALUE)

    def set_section_error(section_name, error, session_id):

        if session_id != client.state.session_id:
            return

        if section_name == client.state.parameter_group_section(GROUP_INDEX):

            section = client.state.get_parameter_group.return_value

            section.available = False
            section.last_error = error

    client.state.parameter_group_section.side_effect = (
        lambda index: f"parameter_group:{index}"
    )

    client.state.set_section_error.side_effect = set_section_error

    client._group = AsyncMock()

    return client


@asynccontextmanager
async def running_client():
    """Start and stop the actual request queue."""

    client = create_client()

    await client.queue.start()

    try:

        yield client

    finally:

        await client.queue.stop()


def enable_confirmation(client, confirmed_value=REQUESTED_VALUE):
    """Simulate pre-write and post-write parameter group reads."""

    async def read_group(index, force_full=False):

        assert index == GROUP_INDEX

        if client.device.set_dps.await_count == 0:

            parameter = update_parameter(client, ORIGINAL_VALUE)

        else:

            parameter = update_parameter(client, confirmed_value)

        return (parameter,)

    client._group.side_effect = read_group


def get_write_data(client):
    """Return and validate the generated parameter write payload."""

    client.device.set_dps.assert_awaited_once()

    args = client.device.set_dps.await_args.args

    dps_id = args[0]
    payload = args[1]

    assert dps_id == 140

    data = base64.b64decode(payload, validate=True)

    assert len(data) == 244

    return data


# ------------------------------------------------------------------
# Successful parameter writes
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_set_parameter():

    async with running_client() as client:

        enable_confirmation(client)

        await client.set_parameter(PARAMETER_ID, REQUESTED_VALUE)

        parameter = client.state.get_parameter.return_value

        assert parameter.raw_value == REQUESTED_VALUE
        assert parameter.value == "L5"

        client.device.set_dps.assert_awaited_once()

        assert client._group.await_args_list == [
            call(GROUP_INDEX, force_full=True),
            call(GROUP_INDEX, force_full=False),
        ]


@pytest.mark.asyncio
async def test_set_heating_curve():

    async with running_client() as client:

        enable_confirmation(client)

        await client.set_heating_curve(1, REQUESTED_VALUE)

        assert client.state.get_parameter.return_value.raw_value == 5

        client.device.set_dps.assert_awaited_once()


@pytest.mark.asyncio
async def test_parameter_write_payload():

    async with running_client() as client:

        enable_confirmation(client)

        await client.set_heating_curve(1, REQUESTED_VALUE)

        data = get_write_data(client)

        assert data[0] == 0x01

        assert data[4] == 0x04
        assert data[5] == 0x00
        assert data[6] == 0x00

        assert data[7] == GROUP_INDEX
        assert data[8] == PARAMETER_INDEX

        assert data[9:11] == bytes.fromhex("00 05")

        assert data[11:] == bytes(233)


@pytest.mark.asyncio
async def test_write_transaction_is_remembered():

    async with running_client() as client:

        enable_confirmation(client)

        await client.set_heating_curve(1, REQUESTED_VALUE)

        data = get_write_data(client)

        transaction_id = int.from_bytes(data[:4], "big")

        assert transaction_id in client._recent


@pytest.mark.asyncio
async def test_transaction_is_remembered_before_sending():

    async with running_client() as client:

        enable_confirmation(client)

        async def send(dps_id, payload):

            data = base64.b64decode(payload)

            transaction_id = int.from_bytes(data[:4], "big")

            assert transaction_id in client._recent

        client.device.set_dps.side_effect = send

        await client.set_heating_curve(1, REQUESTED_VALUE)

        client.device.set_dps.assert_awaited_once()


# ------------------------------------------------------------------
# Unchanged parameter values
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_unchanged_parameter_does_not_send_write():

    async with running_client() as client:

        enable_confirmation(client)

        await client.set_heating_curve(1, ORIGINAL_VALUE)

        client.device.set_dps.assert_not_awaited()

        client._group.assert_awaited_once_with(
            GROUP_INDEX,
            force_full=True,
        )


@pytest.mark.asyncio
async def test_fresh_value_already_matches_request():

    async with running_client() as client:

        async def read_group(index, force_full=False):

            parameter = update_parameter(client, REQUESTED_VALUE)

            return (parameter,)

        client._group.side_effect = read_group

        await client.set_heating_curve(1, REQUESTED_VALUE)

        client.device.set_dps.assert_not_awaited()

        client._group.assert_awaited_once_with(
            GROUP_INDEX,
            force_full=True,
        )

        assert client.state.get_parameter.return_value.raw_value == 5


# ------------------------------------------------------------------
# Unsupported parameters and zones
# ------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "parameter_id",
    [
        0x01B4,
        0x01B6,
        0x01B8,
        0x041D,
        0x0000,
        0xFFFF,
        -1,
        True,
        None,
        "0x01B5",
    ],
)
async def test_unsupported_parameter(parameter_id):

    async with running_client() as client:

        with pytest.raises(HeatmiControlValidationError):

            await client.set_parameter(parameter_id, REQUESTED_VALUE)

        client.device.set_dps.assert_not_awaited()
        client._group.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "zone_number",
    [
        0,
        3,
        4,
        -1,
        True,
        False,
        None,
        "1",
        1.0,
    ],
)
async def test_unsupported_heating_zone(zone_number):

    async with running_client() as client:

        with pytest.raises(HeatmiControlValidationError):

            await client.set_heating_curve(zone_number, REQUESTED_VALUE)

        client.device.set_dps.assert_not_awaited()
        client._group.assert_not_awaited()


# ------------------------------------------------------------------
# Invalid values
# ------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "raw_value",
    [
        -1,
        18,
        65536,
        True,
        False,
        None,
        "5",
        5.0,
        5.5,
    ],
)
async def test_invalid_raw_value(raw_value):

    async with running_client() as client:

        with pytest.raises(HeatmiControlValidationError):

            await client.set_heating_curve(1, raw_value)

        client.device.set_dps.assert_not_awaited()
        client._group.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("raw_value", range(9, 17))
async def test_floor_heating_rejects_radiator_curves(raw_value):

    async with running_client() as client:

        client.state.get_allowed_heating_curves.return_value = FLOOR_CURVES

        with pytest.raises(HeatmiControlValidationError):

            await client.set_heating_curve(1, raw_value)

        client.device.set_dps.assert_not_awaited()
        client._group.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("raw_value", range(1, 9))
async def test_radiator_rejects_floor_heating_curves(raw_value):

    async with running_client() as client:

        client.state.get_allowed_heating_curves.return_value = RADIATOR_CURVES

        with pytest.raises(HeatmiControlValidationError):

            await client.set_heating_curve(1, raw_value)

        client.device.set_dps.assert_not_awaited()
        client._group.assert_not_awaited()


@pytest.mark.asyncio
async def test_unknown_emitter_rejects_write():

    async with running_client() as client:

        client.state.get_allowed_heating_curves.return_value = ()

        with pytest.raises(HeatmiControlValidationError):

            await client.set_heating_curve(1, REQUESTED_VALUE)

        client.device.set_dps.assert_not_awaited()
        client._group.assert_not_awaited()


# ------------------------------------------------------------------
# Connection and session validation
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_client_not_ready():

    async with running_client() as client:

        client.state.is_ready = False

        with pytest.raises(HeatmiNotReadyError):

            await client.set_heating_curve(1, REQUESTED_VALUE)

        client.device.set_dps.assert_not_awaited()
        client._group.assert_not_awaited()


@pytest.mark.asyncio
async def test_connection_lost():

    async with running_client() as client:

        client._lost.set()

        with pytest.raises(HeatmiNotReadyError):

            await client.set_heating_curve(1, REQUESTED_VALUE)

        client.device.set_dps.assert_not_awaited()
        client._group.assert_not_awaited()


@pytest.mark.asyncio
async def test_previous_session_rejected():

    async with running_client() as client:

        previous_session = client.state.session_id

        client.state.session_id += 1

        with pytest.raises(HeatmiNotReadyError):

            await client._execute_parameter_control(
                PARAMETER_ID,
                REQUESTED_VALUE,
                previous_session,
            )

        client.device.set_dps.assert_not_awaited()
        client._group.assert_not_awaited()


@pytest.mark.asyncio
async def test_parameter_group_unavailable():

    async with running_client() as client:

        client.state.get_parameter_group.return_value.available = False

        with pytest.raises(HeatmiNotReadyError):

            await client.set_heating_curve(1, REQUESTED_VALUE)

        client.device.set_dps.assert_not_awaited()
        client._group.assert_not_awaited()


# ------------------------------------------------------------------
# Pre-write group refresh
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_pre_write_refresh_failure():

    async with running_client() as client:

        client._group.side_effect = TimeoutError(
            "Simulated group read timeout"
        )

        with pytest.raises(TimeoutError):

            await client.set_heating_curve(1, REQUESTED_VALUE)

        client.device.set_dps.assert_not_awaited()

        client._group.assert_awaited_once_with(
            GROUP_INDEX,
            force_full=True,
        )

        assert not client.state.get_parameter_group.return_value.available


@pytest.mark.asyncio
async def test_group_unavailable_after_refresh():

    async with running_client() as client:

        async def read_group(index, force_full=False):

            client.state.get_parameter_group.return_value.available = False

            return ()

        client._group.side_effect = read_group

        with pytest.raises(HeatmiNotReadyError):

            await client.set_heating_curve(1, REQUESTED_VALUE)

        client.device.set_dps.assert_not_awaited()


@pytest.mark.asyncio
async def test_disconnect_during_pre_write_refresh():

    async with running_client() as client:

        async def read_group(index, force_full=False):

            client._lost.set()

            client.state.is_ready = False

            return ()

        client._group.side_effect = read_group

        with pytest.raises(HeatmiNotReadyError):

            await client.set_heating_curve(1, REQUESTED_VALUE)

        client.device.set_dps.assert_not_awaited()


@pytest.mark.asyncio
async def test_session_change_during_pre_write_refresh():

    async with running_client() as client:

        async def read_group(index, force_full=False):

            client.state.session_id += 1

            parameter = update_parameter(client, ORIGINAL_VALUE)

            return (parameter,)

        client._group.side_effect = read_group

        with pytest.raises(HeatmiNotReadyError):

            await client.set_heating_curve(1, REQUESTED_VALUE)

        client.device.set_dps.assert_not_awaited()

        assert client.state.get_parameter_group.return_value.available


# ------------------------------------------------------------------
# Revalidation after pre-write refresh
# ------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "changes",
    [
        {"id": 0x01B7},
        {"index": 25},
        {"group_index": 1},
        {"format": 0x0037},
        {"format": 0x0443},
        {"format": 0x0843},
        {"raw_max_value": 4},
        {"raw_min_value": 6},
    ],
)
async def test_changed_parameter_definition_blocks_write(changes):

    async with running_client() as client:

        async def read_group(index, force_full=False):

            parameter = update_parameter(
                client,
                ORIGINAL_VALUE,
                **changes,
            )

            return (parameter,)

        client._group.side_effect = read_group

        with pytest.raises(HeatmiControlValidationError):

            await client.set_heating_curve(1, REQUESTED_VALUE)

        client.device.set_dps.assert_not_awaited()

        client._group.assert_awaited_once_with(
            GROUP_INDEX,
            force_full=True,
        )


@pytest.mark.asyncio
async def test_emitter_change_during_refresh_blocks_write():

    async with running_client() as client:

        async def read_group(index, force_full=False):

            client.state.get_allowed_heating_curves.return_value = (
                RADIATOR_CURVES
            )

            parameter = update_parameter(client, ORIGINAL_VALUE)

            return (parameter,)

        client._group.side_effect = read_group

        with pytest.raises(HeatmiControlValidationError):

            await client.set_heating_curve(1, REQUESTED_VALUE)

        client.device.set_dps.assert_not_awaited()


@pytest.mark.asyncio
async def test_group_becomes_hidden_during_refresh():

    async with running_client() as client:

        async def read_group(index, force_full=False):

            client.state.is_parameter_group_visible.return_value = False

            parameter = update_parameter(client, ORIGINAL_VALUE)

            return (parameter,)

        client._group.side_effect = read_group

        with pytest.raises(HeatmiControlValidationError):

            await client.set_heating_curve(1, REQUESTED_VALUE)

        client.device.set_dps.assert_not_awaited()


# ------------------------------------------------------------------
# Transmission failures
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_send_failure_is_not_retried():

    async with running_client() as client:

        enable_confirmation(client)

        client.device.set_dps.side_effect = ConnectionError(
            "Simulated send error"
        )

        with pytest.raises(HeatmiControlConfirmationError):

            await client.set_heating_curve(1, REQUESTED_VALUE)

        client.device.set_dps.assert_awaited_once()

        client._group.assert_awaited_once_with(
            GROUP_INDEX,
            force_full=True,
        )

        section = client.state.get_parameter_group.return_value

        assert not section.available

        assert client.state.get_parameter.return_value.raw_value == 4


@pytest.mark.asyncio
async def test_disconnect_after_write():

    async with running_client() as client:

        enable_confirmation(client)

        async def send(dps_id, payload):

            client._lost.set()

            client.state.is_ready = False

        client.device.set_dps.side_effect = send

        with pytest.raises(HeatmiControlConfirmationError):

            await client.set_heating_curve(1, REQUESTED_VALUE)

        client.device.set_dps.assert_awaited_once()

        client._group.assert_awaited_once_with(
            GROUP_INDEX,
            force_full=True,
        )


# ------------------------------------------------------------------
# Readback confirmation
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_confirmation_read_failure():

    async with running_client() as client:

        async def read_group(index, force_full=False):

            if client.device.set_dps.await_count:

                raise TimeoutError("Simulated confirmation timeout")

            parameter = update_parameter(client, ORIGINAL_VALUE)

            return (parameter,)

        client._group.side_effect = read_group

        with pytest.raises(HeatmiControlConfirmationError):

            await client.set_heating_curve(1, REQUESTED_VALUE)

        client.device.set_dps.assert_awaited_once()

        assert client._group.await_count == 2

        assert not client.state.get_parameter_group.return_value.available

        assert client.state.get_parameter.return_value.raw_value == 4


@pytest.mark.asyncio
async def test_confirmation_value_unchanged():

    async with running_client() as client:

        enable_confirmation(client, confirmed_value=4)

        with pytest.raises(HeatmiControlConfirmationError):

            await client.set_heating_curve(1, REQUESTED_VALUE)

        assert client.device.set_dps.await_count == 3

        assert client._group.await_count == 6

        assert client.state.get_parameter.return_value.raw_value == 4

        assert client.state.get_parameter_group.return_value.available


@pytest.mark.asyncio
async def test_confirmation_returns_different_value():

    async with running_client() as client:

        enable_confirmation(client, confirmed_value=6)

        with pytest.raises(HeatmiControlConfirmationError):

            await client.set_heating_curve(1, REQUESTED_VALUE)

        assert client.device.set_dps.await_count == 3

        assert client.state.get_parameter.return_value.raw_value == 6

        assert client.state.get_parameter_group.return_value.available


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "changes",
    [
        {"id": 0x01B7},
        {"index": 27},
        {"group_index": 1},
    ],
)
async def test_confirmation_parameter_identity_mismatch(changes):

    async with running_client() as client:

        async def read_group(index, force_full=False):

            if client.device.set_dps.await_count:

                parameter = update_parameter(
                    client,
                    REQUESTED_VALUE,
                    **changes,
                )

            else:

                parameter = update_parameter(client, ORIGINAL_VALUE)

            return (parameter,)

        client._group.side_effect = read_group

        with pytest.raises(HeatmiControlConfirmationError):

            await client.set_heating_curve(1, REQUESTED_VALUE)

        client.device.set_dps.assert_awaited_once()

        assert not client.state.get_parameter_group.return_value.available


@pytest.mark.asyncio
async def test_confirmation_parameter_missing():

    async with running_client() as client:

        async def read_group(index, force_full=False):

            if client.device.set_dps.await_count:

                client.state.get_parameter.return_value = None

                return ()

            parameter = update_parameter(client, ORIGINAL_VALUE)

            return (parameter,)

        client._group.side_effect = read_group

        with pytest.raises(HeatmiControlConfirmationError):

            await client.set_heating_curve(1, REQUESTED_VALUE)

        client.device.set_dps.assert_awaited_once()

        assert not client.state.get_parameter_group.return_value.available


@pytest.mark.asyncio
async def test_confirmation_parameter_without_value():

    async with running_client() as client:

        async def read_group(index, force_full=False):

            if client.device.set_dps.await_count:

                update_parameter(client, REQUESTED_VALUE)

                parameter = change_parameter(client.state, value=None)

            else:

                parameter = update_parameter(client, ORIGINAL_VALUE)

            return (parameter,)

        client._group.side_effect = read_group

        with pytest.raises(HeatmiControlConfirmationError):

            await client.set_heating_curve(1, REQUESTED_VALUE)

        client.device.set_dps.assert_awaited_once()

        assert not client.state.get_parameter_group.return_value.available


# ------------------------------------------------------------------
# State consistency
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_no_optimistic_state_update():

    async with running_client() as client:

        async def send(dps_id, payload):

            assert client.state.get_parameter.return_value.raw_value == 4

        async def read_group(index, force_full=False):

            if client.device.set_dps.await_count:

                assert client.state.get_parameter.return_value.raw_value == 4

                assert not client.state.get_parameter_group.return_value.available

                parameter = update_parameter(client, REQUESTED_VALUE)

            else:

                parameter = update_parameter(client, ORIGINAL_VALUE)

            return (parameter,)

        client.device.set_dps.side_effect = send
        client._group.side_effect = read_group

        await client.set_heating_curve(1, REQUESTED_VALUE)

        assert client.state.get_parameter.return_value.raw_value == 5

        assert client.state.get_parameter_group.return_value.available


@pytest.mark.asyncio
async def test_no_automatic_rollback():

    async with running_client() as client:

        enable_confirmation(client, confirmed_value=6)

        with pytest.raises(HeatmiControlConfirmationError):

            await client.set_heating_curve(1, REQUESTED_VALUE)

        await client.queue.wait_idle()

        assert client.device.set_dps.await_count == 3

        for dps_call in client.device.set_dps.await_args_list:
            data = base64.b64decode(dps_call.args[1])
            assert int.from_bytes(data[9:11], "big") == 5

        assert client.state.get_parameter.return_value.raw_value == 6


# ------------------------------------------------------------------
# Request queue integration
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_control_uses_control_priority():

    async with running_client() as client:

        enable_confirmation(client)

        async def send(dps_id, payload):

            active = client.queue.active_request

            assert active is not None
            assert active.priority == Priority.CONTROL
            assert active.name == "control:parameter:01B5"

        client.device.set_dps.side_effect = send

        await client.set_heating_curve(1, REQUESTED_VALUE)


@pytest.mark.asyncio
async def test_background_read_cannot_interrupt_control():

    async with running_client() as client:

        events = []

        write_started = asyncio.Event()
        background_submitted = asyncio.Event()

        async def read_group(index, force_full=False):

            if force_full:

                events.append("pre_write_read")

                parameter = update_parameter(client, ORIGINAL_VALUE)

            else:

                events.append("confirmation_read")

                parameter = update_parameter(client, REQUESTED_VALUE)

            return (parameter,)

        async def background_operation():

            events.append("background_read")

        async def background_scheduler():

            await write_started.wait()

            future = client.queue.submit(
                "background_test",
                background_operation,
                Priority.BACKGROUND,
            )

            background_submitted.set()

            await future

        async def send(dps_id, payload):

            events.append("write")
            write_started.set()
            await asyncio.wait_for(background_submitted.wait(), timeout=2)
            assert client.queue.pending_count == 1
            assert events == ["pre_write_read", "write"]

        client._group.side_effect = read_group
        client.device.set_dps.side_effect = send

        background_task = asyncio.create_task(background_scheduler())

        try:
            await client.set_heating_curve(1, REQUESTED_VALUE)
            await asyncio.wait_for(background_task, timeout=2)
            await client.queue.wait_idle()

            assert events == [
                "pre_write_read",
                "write",
                "confirmation_read",
                "background_read",
            ]
            client.device.set_dps.assert_awaited_once()
        finally:
            if not background_task.done():
                background_task.cancel()
            await asyncio.gather(background_task, return_exceptions=True)


@pytest.mark.asyncio
async def test_concurrent_parameter_commands_are_serialized():

    async with running_client() as client:

        events = []

        actual_value = ORIGINAL_VALUE

        async def read_group(index, force_full=False):

            events.append(("read", actual_value))

            parameter = update_parameter(client, actual_value)

            return (parameter,)

        async def send(dps_id, payload):

            nonlocal actual_value

            data = base64.b64decode(payload)

            actual_value = int.from_bytes(data[9:11], "big")

            events.append(("write", actual_value))

        client._group.side_effect = read_group
        client.device.set_dps.side_effect = send

        await asyncio.gather(
            client.set_heating_curve(1, 5),
            client.set_heating_curve(1, 6),
        )

        assert events == [
            ("read", 4),
            ("write", 5),
            ("read", 5),
            ("read", 5),
            ("write", 6),
            ("read", 6),
        ]

        assert client.device.set_dps.await_count == 2

        assert client.state.get_parameter.return_value.raw_value == 6


@pytest.mark.asyncio
async def test_queue_continues_after_confirmation_error():

    async with running_client() as client:

        enable_confirmation(client, confirmed_value=4)

        with pytest.raises(HeatmiControlConfirmationError):

            await client.set_heating_curve(1, REQUESTED_VALUE)

        async def read_group(index, force_full=False):

            if force_full:

                parameter = update_parameter(client, ORIGINAL_VALUE)

            else:

                parameter = update_parameter(client, 6)

            return (parameter,)

        client._group.side_effect = read_group

        await client.set_heating_curve(1, 6)

        assert client.device.set_dps.await_count == 4

        assert client.state.get_parameter.return_value.raw_value == 6