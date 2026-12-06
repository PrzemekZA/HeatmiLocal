"""Final regression tests for Heatmi communication safety."""

import asyncio

import pytest

from custom_components.heatmi_local.heatmi.collector import (
    HeatPumpResponseCollector,
)
from custom_components.heatmi_local.heatmi.decoders.module_status import (
    HeatPumpModuleStatusDecoder,
    HeatPumpModuleStatusError,
)
from custom_components.heatmi_local.heatmi.decoders.system_status import (
    HeatPumpSystemStatusDecoder,
    HeatPumpSystemStatusError,
)
from tests import test_module_status as module
from tests import test_system_status as system
from tests import test_client_zone_control


ModuleDecoder = HeatPumpModuleStatusDecoder
SystemDecoder = HeatPumpSystemStatusDecoder

heatmi_client_fixture = test_client_zone_control.client

PARAMETER_ID = 0x0145


# ------------------------------------------------------------------
# Module definitions
# ------------------------------------------------------------------


@pytest.mark.parametrize("multiple_pages", [False, True])
def test_conflicting_module_definitions(multiple_pages):
    first = module.create_definition_record(PARAMETER_ID, "Temperature")
    second = module.create_definition_record(PARAMETER_ID, "Pressure")

    if multiple_pages:
        pages = [
            module.create_page(0x06, first, 2, 0),
            module.create_page(0x06, second, 2, 1),
        ]
    else:
        pages = [module.create_page(0x06, first + second)]

    with pytest.raises(HeatPumpModuleStatusError):
        ModuleDecoder.decode_definitions(pages)


@pytest.mark.parametrize("multiple_pages", [False, True])
def test_identical_module_definitions(multiple_pages):
    record = module.create_definition_record(PARAMETER_ID, "Temperature")

    if multiple_pages:
        pages = [
            module.create_page(0x06, record, 2, 0),
            module.create_page(0x06, record, 2, 1),
        ]
    else:
        pages = [module.create_page(0x06, record + record)]

    result = ModuleDecoder.decode_definitions(pages)

    assert result == {PARAMETER_ID: "Temperature"}


# ------------------------------------------------------------------
# Module values
# ------------------------------------------------------------------


@pytest.mark.parametrize("multiple_pages", [False, True])
def test_conflicting_module_values(multiple_pages):
    definitions = {PARAMETER_ID: "Temperature"}

    first = module.create_value_record(PARAMETER_ID, precision=1, unit_code=1, raw_value=250)
    second = module.create_value_record(PARAMETER_ID, precision=1, unit_code=1, raw_value=350)

    if multiple_pages:
        pages = [
            module.create_page(0x07, first, 2, 0),
            module.create_page(0x07, second, 2, 1),
        ]
    else:
        pages = [module.create_page(0x07, first + second)]

    with pytest.raises(HeatPumpModuleStatusError):
        ModuleDecoder.decode_values(pages, definitions)


@pytest.mark.parametrize("multiple_pages", [False, True])
def test_identical_module_values(multiple_pages):
    definitions = {PARAMETER_ID: "Temperature"}

    record = module.create_value_record(PARAMETER_ID, precision=1, unit_code=1, raw_value=250)

    if multiple_pages:
        pages = [
            module.create_page(0x07, record, 2, 0),
            module.create_page(0x07, record, 2, 1),
        ]
    else:
        pages = [module.create_page(0x07, record + record)]

    result = ModuleDecoder.decode_values(pages, definitions)

    assert len(result) == 1
    assert result[0].id == PARAMETER_ID
    assert result[0].numeric_value == 25.0


@pytest.mark.parametrize(
    "changes",
    [
        {"flags": 0x8000},
        {"precision": 2},
        {"unit_code": 5},
        {"raw_value": 251},
    ],
)
def test_module_duplicate_metadata_conflict(changes):
    definitions = {PARAMETER_ID: "Temperature"}

    original = {
        "flags": 0,
        "precision": 1,
        "unit_code": 1,
        "raw_value": 250,
    }

    modified = {**original, **changes}

    first = module.create_value_record(PARAMETER_ID, **original)
    second = module.create_value_record(PARAMETER_ID, **modified)

    pages = [module.create_page(0x07, first + second)]

    with pytest.raises(HeatPumpModuleStatusError):
        ModuleDecoder.decode_values(pages, definitions)


def test_partial_module_values_remain_supported():
    definitions = {
        PARAMETER_ID: "Temperature",
        0x0146: "Pressure",
        0x0147: "Voltage",
    }

    record = module.create_value_record(PARAMETER_ID, precision=1, unit_code=1, raw_value=250)

    result = ModuleDecoder.decode_values(
        [module.create_page(0x07, record)],
        definitions,
    )

    assert len(result) == 1
    assert result[0].id == PARAMETER_ID
    assert result[0].numeric_value == 25.0


def test_conflicting_module_transaction_is_rejected():
    collector = HeatPumpResponseCollector()

    definitions = module.create_definition_record(PARAMETER_ID, "Temperature")

    first = module.create_value_record(PARAMETER_ID, precision=1, unit_code=1, raw_value=250)
    second = module.create_value_record(PARAMETER_ID, precision=1, unit_code=1, raw_value=350)

    collector.process_page(118, module.create_page(0x06, definitions))
    collector.process_page(119, module.create_page(0x07, first + second))

    assert collector.are_responses_complete(module.TRANSACTION_ID, (0x06, 0x07))

    with pytest.raises(HeatPumpModuleStatusError):
        ModuleDecoder.decode(collector, module.TRANSACTION_ID)


def test_module_decoder_recovers_after_conflicting_response():
    definitions = {PARAMETER_ID: "Temperature"}

    first = module.create_value_record(PARAMETER_ID, precision=1, unit_code=1, raw_value=250)
    second = module.create_value_record(PARAMETER_ID, precision=1, unit_code=1, raw_value=350)

    with pytest.raises(HeatPumpModuleStatusError):
        ModuleDecoder.decode_values(
            [module.create_page(0x07, first + second)],
            definitions,
        )

    result = ModuleDecoder.decode_values(
        [module.create_page(0x07, first)],
        definitions,
    )

    assert len(result) == 1
    assert result[0].numeric_value == 25.0


# ------------------------------------------------------------------
# System enumeration dictionary
# ------------------------------------------------------------------


@pytest.mark.parametrize("multiple_pages", [False, True])
def test_conflicting_system_enum_definitions(multiple_pages):
    first = system.create_dictionary_record(system.ENUM_ON, "ON")
    second = system.create_dictionary_record(system.ENUM_ON, "OFF")

    if multiple_pages:
        pages = [
            system.create_page(0x0D, first, 2, 0),
            system.create_page(0x0D, second, 2, 1),
        ]
    else:
        pages = [system.create_page(0x0D, first + second)]

    with pytest.raises(HeatPumpSystemStatusError):
        SystemDecoder.decode_dictionary(pages)


@pytest.mark.parametrize("multiple_pages", [False, True])
def test_identical_system_enum_definitions(multiple_pages):
    record = system.create_dictionary_record(system.ENUM_ON, "ON")

    if multiple_pages:
        pages = [
            system.create_page(0x0D, record, 2, 0),
            system.create_page(0x0D, record, 2, 1),
        ]
    else:
        pages = [system.create_page(0x0D, record + record)]

    result = SystemDecoder.decode_dictionary(pages)

    assert result == {system.ENUM_ON: "ON"}


def test_different_system_enum_ids_can_share_name():
    first = system.create_dictionary_record(0x0101, "OFF")
    second = system.create_dictionary_record(0x0102, "OFF")

    result = SystemDecoder.decode_dictionary(
        [system.create_page(0x0D, first + second)]
    )

    assert result == {
        0x0101: "OFF",
        0x0102: "OFF",
    }


def test_conflicting_system_transaction_is_rejected():
    collector = HeatPumpResponseCollector()

    definitions = system.create_definition_record(system.FORMAT_ENUM, "Operating mode")

    values = system.create_value_record(system.FORMAT_ENUM, system.ENUM_ON)

    dictionary = (
        system.create_dictionary_record(system.ENUM_ON, "ON")
        + system.create_dictionary_record(system.ENUM_ON, "OFF")
    )

    collector.process_page(118, system.create_page(0x0B, definitions))
    collector.process_page(119, system.create_page(0x0C, values))
    collector.process_page(120, system.create_page(0x0D, dictionary))

    assert collector.are_responses_complete(system.TRANSACTION_ID, (0x0B, 0x0C, 0x0D))

    with pytest.raises(HeatPumpSystemStatusError):
        SystemDecoder.decode(collector, system.TRANSACTION_ID)


def test_system_decoder_recovers_after_conflicting_dictionary():
    first = system.create_dictionary_record(system.ENUM_ON, "ON")
    second = system.create_dictionary_record(system.ENUM_ON, "OFF")

    with pytest.raises(HeatPumpSystemStatusError):
        SystemDecoder.decode_dictionary(
            [system.create_page(0x0D, first + second)]
        )

    result = SystemDecoder.decode_dictionary(
        [system.create_page(0x0D, first)]
    )

    assert result == {system.ENUM_ON: "ON"}


# ------------------------------------------------------------------
# Client shutdown and cancellation
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_client_stop_cancels_worker(heatmi_client_fixture):
    client = heatmi_client_fixture

    started = asyncio.Event()
    cleaned = asyncio.Event()

    async def worker():
        started.set()

        try:
            await asyncio.Event().wait()
        finally:
            cleaned.set()

    worker_task = asyncio.create_task(worker())
    client._task = worker_task

    try:
        await asyncio.wait_for(started.wait(), 2)
        await asyncio.wait_for(client.stop(), 2)

        assert cleaned.is_set()
        assert worker_task.done()
        assert client._task is None
        assert not client.state.is_ready
        assert not client.state.is_connected

    finally:
        if not worker_task.done():
            worker_task.cancel()

        await asyncio.gather(worker_task, return_exceptions=True)

        client._task = None


@pytest.mark.asyncio
async def test_client_stop_propagates_caller_cancellation(heatmi_client_fixture):
    client = heatmi_client_fixture

    started = asyncio.Event()
    cleanup_started = asyncio.Event()
    allow_cleanup = asyncio.Event()
    cleaned = asyncio.Event()

    async def worker():
        started.set()

        try:
            await asyncio.Event().wait()
        finally:
            cleanup_started.set()

            await allow_cleanup.wait()

            cleaned.set()

    worker_task = asyncio.create_task(worker())
    client._task = worker_task

    stop_task = None

    try:
        await asyncio.wait_for(started.wait(), 2)

        stop_task = asyncio.create_task(client.stop())

        await asyncio.wait_for(cleanup_started.wait(), 2)

        stop_task.cancel()

        await asyncio.sleep(0)

        allow_cleanup.set()

        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(stop_task, 2)

        assert cleaned.is_set()
        assert worker_task.done()
        assert client._task is None
        assert not client.state.is_connected
        assert not client.state.is_ready

    finally:
        allow_cleanup.set()

        tasks = [worker_task]

        if stop_task is not None:
            tasks.append(stop_task)

        for task in tasks:
            if not task.done():
                task.cancel()

        await asyncio.gather(*tasks, return_exceptions=True)

        client._task = None


@pytest.mark.asyncio
async def test_client_stop_is_idempotent(heatmi_client_fixture):
    client = heatmi_client_fixture

    await asyncio.wait_for(client.stop(), 2)
    await asyncio.wait_for(client.stop(), 2)

    assert client._task is None
    assert not client.state.is_connected
    assert not client.state.is_ready


# ------------------------------------------------------------------
# State and session isolation
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_previous_session_cannot_update_status(heatmi_client_fixture):
    state = heatmi_client_fixture.state

    old_session = state.session_id

    state.set_disconnected(old_session)

    new_session = state.start_session()

    assert new_session != old_session

    system_before = state.system_status
    module_before = state.module_status

    state.update_system_status([], old_session)
    state.update_module_status([], old_session)
    state.update_parameter_group(0, [], old_session)

    assert state.system_status == system_before
    assert state.module_status == module_before
    assert not state.get_parameter_group(0).available


@pytest.mark.asyncio
async def test_previous_session_cannot_change_connection_state(heatmi_client_fixture):
    state = heatmi_client_fixture.state

    old_session = state.session_id

    state.set_disconnected(old_session)

    new_session = state.start_session()

    assert new_session != old_session

    state.set_ready(new_session)

    assert state.is_ready

    state.set_disconnected(old_session, "Old session error")

    assert state.session_id == new_session
    assert state.is_connected
    assert state.is_ready


@pytest.mark.asyncio
async def test_disconnected_session_rejects_late_updates(heatmi_client_fixture):
    state = heatmi_client_fixture.state

    session = state.session_id

    state.set_disconnected(session)

    system_before = state.system_status
    module_before = state.module_status

    state.update_system_status([], session)
    state.update_module_status([], session)
    state.update_parameter_group(0, [], session)

    assert state.system_status == system_before
    assert state.module_status == module_before
    assert not state.get_parameter_group(0).available
    assert not state.is_ready
    assert not state.is_connected