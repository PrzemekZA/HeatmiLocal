"""Tests for matching response pages to active Heatmi requests."""

import asyncio
import base64
import struct
from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio

from custom_components.heatmi_local.heatmi.client import HeatmiClient
from custom_components.heatmi_local.heatmi.requests import (
    HeatmiRequestBuilder as Builder,
)


CONFIG_TX = 0x01000001
STATUS_TX = 0x02000001

PARAMETER_NAMES = Builder.RESPONSE_PARAMETER_NAMES
PARAMETER_VALUES = Builder.RESPONSE_PARAMETER_VALUES

MODULE_DEFINITIONS = Builder.RESPONSE_MODULE_DEFINITIONS
MODULE_VALUES = Builder.RESPONSE_MODULE_VALUES

SYSTEM_DEFINITIONS = Builder.RESPONSE_SYSTEM_DEFINITIONS
SYSTEM_VALUES = Builder.RESPONSE_SYSTEM_VALUES
SYSTEM_ENUMS = Builder.RESPONSE_SYSTEM_ENUMS


def create_report(
    transaction_id,
    response_type,
    group_index=0,
    total_pages=1,
    page_index=0,
):
    data = struct.pack(
        ">IBBBBB",
        transaction_id,
        total_pages,
        page_index,
        response_type,
        group_index,
        0,
    )

    data = data.ljust(244, b"\x00")

    return {
        "dps": {
            "118": base64.b64encode(data).decode("ascii"),
        }
    }


def send_report(
    client,
    transaction_id,
    response_type,
    group_index=0,
    total_pages=1,
    page_index=0,
):
    client._on_dps(
        create_report(
            transaction_id,
            response_type,
            group_index,
            total_pages,
            page_index,
        )
    )


@pytest_asyncio.fixture
async def client():
    device = MagicMock()
    device.set_dps = AsyncMock()

    client = HeatmiClient(device, AsyncMock(), AsyncMock())
    client.resolver = MagicMock()

    session = client.state.start_session()
    client.state.set_ready(session)

    client._refresh_external = AsyncMock()

    try:
        yield client

    finally:
        if client._external_task is not None:
            client._external_task.cancel()

            await asyncio.gather(
                client._external_task,
                return_exceptions=True,
            )

        await client.queue.stop()
        client.collector.clear()


async def run_exchange(client, requests, send_callback):
    client.device.set_dps.side_effect = send_callback

    return await asyncio.wait_for(
        client._exchange(requests, lambda tx: tx),
        timeout=3,
    )


@pytest.mark.asyncio
async def test_matching_parameter_values_are_accepted(client):
    request = Builder.parameter_group(
        0,
        True,
        transaction_id=CONFIG_TX,
    )

    async def send(*args):
        send_report(client, CONFIG_TX, PARAMETER_VALUES, 0)

        assert client.collector.is_response_complete(
            CONFIG_TX, PARAMETER_VALUES
        )

    result = await run_exchange(client, (request,), send)

    assert result == CONFIG_TX
    assert client._external == set()


@pytest.mark.asyncio
async def test_wrong_parameter_group_is_not_collected(client):
    request = Builder.parameter_group(
        0,
        True,
        transaction_id=CONFIG_TX,
    )

    async def send(*args):
        send_report(client, CONFIG_TX, PARAMETER_VALUES, 2)

        assert client.collector.get_pages(
            CONFIG_TX, PARAMETER_VALUES
        ) == []

        assert 2 in client._external

        send_report(client, CONFIG_TX, PARAMETER_VALUES, 0)

    result = await run_exchange(client, (request,), send)

    assert result == CONFIG_TX


@pytest.mark.asyncio
async def test_wrong_parameter_names_group_is_not_collected(client):
    request = Builder.parameter_group(
        0,
        transaction_id=CONFIG_TX,
    )

    async def send(*args):
        send_report(client, CONFIG_TX, PARAMETER_NAMES, 2)

        assert client.collector.get_pages(
            CONFIG_TX, PARAMETER_NAMES
        ) == []

        send_report(client, CONFIG_TX, PARAMETER_NAMES, 0)
        send_report(client, CONFIG_TX, PARAMETER_VALUES, 0)

    result = await run_exchange(client, (request,), send)

    assert result == CONFIG_TX


@pytest.mark.asyncio
async def test_unexpected_response_type_is_not_collected(client):
    request = Builder.parameter_group(
        0,
        True,
        transaction_id=CONFIG_TX,
    )

    async def send(*args):
        send_report(client, CONFIG_TX, SYSTEM_VALUES)

        assert client.collector.get_pages(
            CONFIG_TX, SYSTEM_VALUES
        ) == []

        send_report(client, CONFIG_TX, PARAMETER_VALUES, 0)

    result = await run_exchange(client, (request,), send)

    assert result == CONFIG_TX


@pytest.mark.asyncio
async def test_values_only_request_rejects_parameter_names(client):
    request = Builder.parameter_group(
        1,
        True,
        transaction_id=CONFIG_TX,
    )

    async def send(*args):
        send_report(client, CONFIG_TX, PARAMETER_NAMES, 1)

        assert client.collector.get_pages(
            CONFIG_TX, PARAMETER_NAMES
        ) == []

        send_report(client, CONFIG_TX, PARAMETER_VALUES, 1)

    result = await run_exchange(client, (request,), send)

    assert result == CONFIG_TX


@pytest.mark.asyncio
async def test_full_parameter_request_accepts_both_response_types(client):
    request = Builder.parameter_group(
        1,
        transaction_id=CONFIG_TX,
    )

    async def send(*args):
        send_report(client, CONFIG_TX, PARAMETER_NAMES, 1)
        send_report(client, CONFIG_TX, PARAMETER_VALUES, 1)

        assert client.collector.is_response_complete(
            CONFIG_TX, PARAMETER_NAMES
        )

        assert client.collector.is_response_complete(
            CONFIG_TX, PARAMETER_VALUES
        )

    result = await run_exchange(client, (request,), send)

    assert result == CONFIG_TX


@pytest.mark.asyncio
async def test_system_request_rejects_module_response(client):
    request = Builder.system_status(transaction_id=STATUS_TX)

    async def send(*args):
        send_report(client, STATUS_TX, MODULE_VALUES)

        assert client.collector.get_pages(
            STATUS_TX, MODULE_VALUES
        ) == []

        send_report(client, STATUS_TX, SYSTEM_DEFINITIONS)
        send_report(client, STATUS_TX, SYSTEM_VALUES)
        send_report(client, STATUS_TX, SYSTEM_ENUMS)

    result = await run_exchange(client, (request,), send)

    assert result == STATUS_TX


@pytest.mark.asyncio
async def test_module_request_rejects_system_response(client):
    request = Builder.module_status(transaction_id=STATUS_TX)

    async def send(*args):
        send_report(client, STATUS_TX, SYSTEM_VALUES)

        assert client.collector.get_pages(
            STATUS_TX, SYSTEM_VALUES
        ) == []

        send_report(client, STATUS_TX, MODULE_DEFINITIONS)
        send_report(client, STATUS_TX, MODULE_VALUES)

    result = await run_exchange(client, (request,), send)

    assert result == STATUS_TX


@pytest.mark.asyncio
async def test_parameter_collision_during_system_request(client):
    request = Builder.system_status(transaction_id=STATUS_TX)

    async def send(*args):
        send_report(client, STATUS_TX, PARAMETER_VALUES, 2)

        assert client.collector.get_pages(
            STATUS_TX, PARAMETER_VALUES
        ) == []

        assert 2 in client._external

        send_report(client, STATUS_TX, SYSTEM_DEFINITIONS)
        send_report(client, STATUS_TX, SYSTEM_VALUES)
        send_report(client, STATUS_TX, SYSTEM_ENUMS)

    result = await run_exchange(client, (request,), send)

    assert result == STATUS_TX


@pytest.mark.asyncio
async def test_status_response_does_not_validate_group_index(client):
    request = Builder.system_status(transaction_id=STATUS_TX)

    async def send(*args):
        send_report(client, STATUS_TX, SYSTEM_DEFINITIONS, 17)
        send_report(client, STATUS_TX, SYSTEM_VALUES, 32)
        send_report(client, STATUS_TX, SYSTEM_ENUMS, 255)

        assert client.collector.is_response_complete(
            STATUS_TX, SYSTEM_DEFINITIONS
        )

        assert client.collector.is_response_complete(
            STATUS_TX, SYSTEM_VALUES
        )

        assert client.collector.is_response_complete(
            STATUS_TX, SYSTEM_ENUMS
        )

    result = await run_exchange(client, (request,), send)

    assert result == STATUS_TX


@pytest.mark.asyncio
async def test_configuration_accepts_all_expected_response_types(client):
    requests = Builder.configuration_definitions(
        transaction_id=CONFIG_TX
    )

    send_count = 0

    async def send(*args):
        nonlocal send_count

        send_count += 1

        if send_count == 1:
            send_report(
                client, CONFIG_TX, Builder.RESPONSE_GROUP_NAMES
            )

            send_report(
                client, CONFIG_TX, Builder.RESPONSE_GROUP_FLAGS
            )

        else:
            send_report(
                client, CONFIG_TX, Builder.RESPONSE_CONFIGURATION_ENUMS
            )

    result = await run_exchange(client, requests, send)

    assert result == CONFIG_TX
    assert send_count == 2


@pytest.mark.asyncio
async def test_collision_cannot_replace_valid_page(client):
    request = Builder.parameter_group(
        0,
        True,
        transaction_id=CONFIG_TX,
    )

    async def send(*args):
        send_report(
            client, CONFIG_TX, PARAMETER_VALUES, 0, 2, 0
        )

        original_page = client.collector.get_pages(
            CONFIG_TX, PARAMETER_VALUES
        )[0]

        send_report(
            client, CONFIG_TX, PARAMETER_VALUES, 2, 2, 0
        )

        pages = client.collector.get_pages(
            CONFIG_TX, PARAMETER_VALUES
        )

        assert len(pages) == 1
        assert pages[0] is original_page
        assert pages[0].data[7] == 0

        send_report(
            client, CONFIG_TX, PARAMETER_VALUES, 0, 2, 1
        )

    result = await run_exchange(client, (request,), send)

    assert result == CONFIG_TX


@pytest.mark.asyncio
async def test_collision_cannot_complete_partial_response(client):
    request = Builder.parameter_group(
        0,
        True,
        transaction_id=CONFIG_TX,
    )

    async def send(*args):
        send_report(
            client, CONFIG_TX, PARAMETER_VALUES, 0, 2, 0
        )

        send_report(
            client, CONFIG_TX, PARAMETER_VALUES, 2, 2, 1
        )

        assert not client.collector.is_response_complete(
            CONFIG_TX, PARAMETER_VALUES
        )

        send_report(
            client, CONFIG_TX, PARAMETER_VALUES, 0, 2, 1
        )

        assert client.collector.is_response_complete(
            CONFIG_TX, PARAMETER_VALUES
        )

    result = await run_exchange(client, (request,), send)

    assert result == CONFIG_TX


@pytest.mark.asyncio
async def test_collision_cannot_establish_wrong_page_count(client):
    request = Builder.parameter_group(
        0,
        True,
        transaction_id=CONFIG_TX,
    )

    async def send(*args):
        send_report(
            client, CONFIG_TX, PARAMETER_VALUES, 2, 5, 0
        )

        assert client.collector.get_pages(
            CONFIG_TX, PARAMETER_VALUES
        ) == []

        send_report(
            client, CONFIG_TX, PARAMETER_VALUES, 0, 1, 0
        )

        assert client.collector.is_response_complete(
            CONFIG_TX, PARAMETER_VALUES
        )

    result = await run_exchange(client, (request,), send)

    assert result == CONFIG_TX


@pytest.mark.asyncio
async def test_external_transaction_with_different_id_is_unchanged(client):
    request = Builder.parameter_group(
        0,
        True,
        transaction_id=CONFIG_TX,
    )

    external_tx = CONFIG_TX + 1

    async def send(*args):
        send_report(client, external_tx, PARAMETER_VALUES, 2)

        assert external_tx in client._recent_external
        assert 2 in client._external

        assert client.collector.get_pages(
            external_tx, PARAMETER_VALUES
        ) == []

        send_report(client, CONFIG_TX, PARAMETER_VALUES, 0)

    result = await run_exchange(client, (request,), send)

    assert result == CONFIG_TX


@pytest.mark.asyncio
async def test_active_response_metadata_is_set_before_send(client):
    request = Builder.parameter_group(
        0,
        transaction_id=CONFIG_TX,
    )

    async def send(*args):
        assert client._active_tx == CONFIG_TX

        assert client._active_response_types == frozenset(
            (PARAMETER_NAMES, PARAMETER_VALUES)
        )

        assert client._active_group_index == 0

        send_report(client, CONFIG_TX, PARAMETER_NAMES, 0)
        send_report(client, CONFIG_TX, PARAMETER_VALUES, 0)

    await run_exchange(client, (request,), send)


@pytest.mark.asyncio
async def test_active_response_metadata_is_cleared_after_success(client):
    request = Builder.parameter_group(
        2,
        True,
        transaction_id=CONFIG_TX,
    )

    async def send(*args):
        send_report(client, CONFIG_TX, PARAMETER_VALUES, 2)

    await run_exchange(client, (request,), send)

    assert client._active_tx is None
    assert client._active_response_types == frozenset()
    assert client._active_group_index is None


@pytest.mark.asyncio
async def test_active_response_metadata_is_cleared_after_send_error(client):
    request = Builder.parameter_group(
        2,
        True,
        transaction_id=CONFIG_TX,
    )

    async def send(*args):
        raise OSError("Simulated send error")

    with pytest.raises(OSError, match="Simulated send error"):
        await run_exchange(client, (request,), send)

    assert client._active_tx is None
    assert client._active_response_types == frozenset()
    assert client._active_group_index is None


@pytest.mark.asyncio
async def test_active_response_metadata_is_cleared_after_decode_error(client):
    request = Builder.parameter_group(
        2,
        True,
        transaction_id=CONFIG_TX,
    )

    async def send(*args):
        send_report(client, CONFIG_TX, PARAMETER_VALUES, 2)

    def decode(transaction_id):
        raise ValueError("Simulated decode error")

    client.device.set_dps.side_effect = send

    with pytest.raises(ValueError, match="Simulated decode error"):
        await client._exchange((request,), decode)

    assert client._active_tx is None
    assert client._active_response_types == frozenset()
    assert client._active_group_index is None


@pytest.mark.asyncio
async def test_active_response_metadata_is_cleared_after_cancellation(client):
    request = Builder.parameter_group(
        2,
        True,
        transaction_id=CONFIG_TX,
    )

    send_started = asyncio.Event()
    release_send = asyncio.Event()

    async def send(*args):
        send_started.set()
        await release_send.wait()

    client.device.set_dps.side_effect = send

    task = asyncio.create_task(
        client._exchange((request,), lambda tx: tx)
    )

    try:
        await asyncio.wait_for(send_started.wait(), timeout=2)

        task.cancel()

        with pytest.raises(asyncio.CancelledError):
            await task

        assert client._active_tx is None
        assert client._active_response_types == frozenset()
        assert client._active_group_index is None

    finally:
        release_send.set()

        if not task.done():
            task.cancel()

        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_active_metadata_does_not_leak_into_next_exchange(client):
    first_request = Builder.parameter_group(
        2,
        True,
        transaction_id=CONFIG_TX,
    )

    async def send_first(*args):
        send_report(client, CONFIG_TX, PARAMETER_VALUES, 2)

    await run_exchange(client, (first_request,), send_first)

    second_request = Builder.system_status(
        transaction_id=STATUS_TX
    )

    async def send_second(*args):
        assert client._active_group_index is None

        assert client._active_response_types == frozenset(
            (SYSTEM_DEFINITIONS, SYSTEM_VALUES, SYSTEM_ENUMS)
        )

        send_report(client, STATUS_TX, SYSTEM_DEFINITIONS)
        send_report(client, STATUS_TX, SYSTEM_VALUES)
        send_report(client, STATUS_TX, SYSTEM_ENUMS)

    result = await run_exchange(
        client, (second_request,), send_second
    )

    assert result == STATUS_TX