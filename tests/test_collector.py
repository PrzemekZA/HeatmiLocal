
"""Tests for the Heatmi response collector."""

import asyncio
import base64
import struct

import pytest

from custom_components.heatmi_local.heatmi.collector import (
    HeatPumpCollectorError,
    HeatPumpResponseCollector,
    HeatPumpResponseTimeout,
)


TRANSACTION_ID = 0x01AABBCC
OTHER_TRANSACTION_ID = 0x02DDEEFF


def create_page(
    transaction_id=TRANSACTION_ID,
    total_pages=1,
    page_index=0,
    response_type=0x04,
    payload=b"",
):
    """Create a simulated 244-byte response page."""

    header = struct.pack(
        ">IBBB",
        transaction_id,
        total_pages,
        page_index,
        response_type,
    )

    return (header + payload).ljust(244, b"\x00")


def test_empty_collector():
    collector = HeatPumpResponseCollector()

    assert not collector.is_response_complete(TRANSACTION_ID, 0x04)
    assert collector.get_pages(TRANSACTION_ID, 0x04) == []


def test_single_page():
    collector = HeatPumpResponseCollector()

    data = create_page()

    collector.process_page(118, data)

    assert collector.is_response_complete(TRANSACTION_ID, 0x04)

    pages = collector.get_pages(TRANSACTION_ID, 0x04)

    assert len(pages) == 1

    page = pages[0]

    assert page.dps_id == 118
    assert page.transaction_id == TRANSACTION_ID
    assert page.total_pages == 1
    assert page.page_index == 0
    assert page.response_type == 0x04
    assert page.data == data
    assert page.read_time.tzinfo is not None


def test_multiple_pages():
    collector = HeatPumpResponseCollector()

    collector.process_page(118, create_page(total_pages=3, page_index=0))

    assert not collector.is_response_complete(TRANSACTION_ID, 0x04)

    collector.process_page(119, create_page(total_pages=3, page_index=1))

    assert not collector.is_response_complete(TRANSACTION_ID, 0x04)

    collector.process_page(120, create_page(total_pages=3, page_index=2))

    assert collector.is_response_complete(TRANSACTION_ID, 0x04)


def test_out_of_order_pages():
    collector = HeatPumpResponseCollector()

    for index in (2, 0, 1):
        collector.process_page(
            118, create_page(total_pages=3, page_index=index)
        )

    pages = collector.get_pages(TRANSACTION_ID, 0x04)

    assert [page.page_index for page in pages] == [0, 1, 2]

    assert collector.is_response_complete(TRANSACTION_ID, 0x04)


def test_duplicate_page():
    collector = HeatPumpResponseCollector()

    collector.process_page(118, create_page(payload=b"first"))
    collector.process_page(119, create_page(payload=b"second"))

    pages = collector.get_pages(TRANSACTION_ID, 0x04)

    assert len(pages) == 1
    assert pages[0].dps_id == 119
    assert pages[0].data[7:13] == b"second"


def test_inconsistent_total_pages():
    collector = HeatPumpResponseCollector()

    collector.process_page(118, create_page(total_pages=2, page_index=0))
    collector.process_page(119, create_page(total_pages=3, page_index=1))

    assert not collector.is_response_complete(TRANSACTION_ID, 0x04)


def test_multiple_response_types():
    collector = HeatPumpResponseCollector()

    collector.process_page(118, create_page(response_type=0x04))

    assert not collector.are_responses_complete(
        TRANSACTION_ID, [0x04, 0x05]
    )

    collector.process_page(119, create_page(response_type=0x05))

    assert collector.are_responses_complete(
        TRANSACTION_ID, [0x04, 0x05]
    )


def test_multiple_transactions():
    collector = HeatPumpResponseCollector()

    collector.process_page(
        118, create_page(transaction_id=TRANSACTION_ID)
    )

    collector.process_page(
        119, create_page(transaction_id=OTHER_TRANSACTION_ID)
    )

    assert collector.is_response_complete(TRANSACTION_ID, 0x04)
    assert collector.is_response_complete(OTHER_TRANSACTION_ID, 0x04)

    assert collector.get_pages(TRANSACTION_ID, 0x04)[0].dps_id == 118
    assert collector.get_pages(OTHER_TRANSACTION_ID, 0x04)[0].dps_id == 119


@pytest.mark.parametrize("dps_id", [117, 124, 110, 140])
def test_invalid_dps_id(dps_id):
    collector = HeatPumpResponseCollector()

    collector.process_page(dps_id, create_page())

    assert not collector.is_response_complete(TRANSACTION_ID, 0x04)


@pytest.mark.parametrize("data", [b"", b"\x00", bytes(8), None])
def test_invalid_page_length(data):
    collector = HeatPumpResponseCollector()

    collector.process_page(118, data)

    assert collector.get_pages(TRANSACTION_ID, 0x04) == []


def test_zero_total_pages():
    collector = HeatPumpResponseCollector()

    collector.process_page(118, create_page(total_pages=0))

    assert collector.get_pages(TRANSACTION_ID, 0x04) == []


def test_invalid_page_index():
    collector = HeatPumpResponseCollector()

    collector.process_page(
        118, create_page(total_pages=2, page_index=2)
    )

    assert collector.get_pages(TRANSACTION_ID, 0x04) == []


def test_process_dps():
    collector = HeatPumpResponseCollector()

    data = create_page()

    response = {
        "dps": {
            "110": "ignored",
            "118": base64.b64encode(data).decode(),
        }
    }

    collector.process_dps(response)

    assert collector.is_response_complete(TRANSACTION_ID, 0x04)


def test_process_multiple_dps():
    collector = HeatPumpResponseCollector()

    response = {
        "dps": {
            "118": base64.b64encode(
                create_page(total_pages=2, page_index=0)
            ).decode(),
            "119": base64.b64encode(
                create_page(total_pages=2, page_index=1)
            ).decode(),
        }
    }

    collector.process_dps(response)

    assert collector.is_response_complete(TRANSACTION_ID, 0x04)


@pytest.mark.parametrize(
    "response",
    [
        {},
        {"dps": None},
        {"dps": []},
        {"dps": {"118": True}},
        {"dps": {"118": "invalid base64!"}},
        {"dps": {"invalid": "test"}},
        None,
    ],
)
def test_invalid_dps_response(response):
    collector = HeatPumpResponseCollector()

    collector.process_dps(response)

    assert collector.get_pages(TRANSACTION_ID, 0x04) == []


def test_page_callback():
    collector = HeatPumpResponseCollector()

    received = []

    collector.add_page_callback(received.append)

    collector.process_page(118, create_page())

    assert len(received) == 1
    assert received[0].transaction_id == TRANSACTION_ID


def test_remove_page_callback():
    collector = HeatPumpResponseCollector()

    received = []
    callback = received.append

    collector.add_page_callback(callback)
    collector.remove_page_callback(callback)

    collector.process_page(118, create_page())

    assert received == []


def test_completed_callback():
    collector = HeatPumpResponseCollector()

    completed = []

    def on_completed(transaction_id, response_type):
        completed.append((transaction_id, response_type))

    collector.add_completed_callback(on_completed)

    collector.process_page(
        118, create_page(total_pages=2, page_index=0)
    )

    assert completed == []

    collector.process_page(
        119, create_page(total_pages=2, page_index=1)
    )

    assert completed == [(TRANSACTION_ID, 0x04)]


def test_duplicate_does_not_repeat_completion():
    collector = HeatPumpResponseCollector()

    completed = []

    def on_completed(transaction_id, response_type):
        completed.append((transaction_id, response_type))

    collector.add_completed_callback(on_completed)

    collector.process_page(118, create_page())
    collector.process_page(119, create_page())

    assert completed == [(TRANSACTION_ID, 0x04)]


def test_remove_completed_callback():
    collector = HeatPumpResponseCollector()

    completed = []

    def on_completed(transaction_id, response_type):
        completed.append((transaction_id, response_type))

    collector.add_completed_callback(on_completed)
    collector.remove_completed_callback(on_completed)

    collector.process_page(118, create_page())

    assert completed == []


def test_callback_exception():
    collector = HeatPumpResponseCollector()

    received = []

    def failing_callback(page):
        raise RuntimeError("Test callback error")

    collector.add_page_callback(failing_callback)
    collector.add_page_callback(received.append)

    collector.process_page(118, create_page())

    assert len(received) == 1
    assert collector.is_response_complete(TRANSACTION_ID, 0x04)


def test_remove_transaction():
    collector = HeatPumpResponseCollector()

    collector.process_page(118, create_page())

    collector.remove_transaction(TRANSACTION_ID)

    assert not collector.is_response_complete(TRANSACTION_ID, 0x04)
    assert collector.get_pages(TRANSACTION_ID, 0x04) == []


def test_clear():
    collector = HeatPumpResponseCollector()

    collector.process_page(
        118, create_page(transaction_id=TRANSACTION_ID)
    )

    collector.process_page(
        119, create_page(transaction_id=OTHER_TRANSACTION_ID)
    )

    collector.clear()

    assert not collector.is_response_complete(TRANSACTION_ID, 0x04)
    assert not collector.is_response_complete(OTHER_TRANSACTION_ID, 0x04)


@pytest.mark.asyncio
async def test_wait_already_complete():
    collector = HeatPumpResponseCollector()

    collector.process_page(118, create_page())

    await collector.wait_for_responses(
        TRANSACTION_ID, [0x04], timeout=1.0
    )


@pytest.mark.asyncio
async def test_wait_for_multiple_pages():
    collector = HeatPumpResponseCollector()

    task = asyncio.create_task(
        collector.wait_for_responses(
            TRANSACTION_ID, [0x04], timeout=1.0
        )
    )

    await asyncio.sleep(0)

    collector.process_page(
        118, create_page(total_pages=2, page_index=0)
    )

    await asyncio.sleep(0)

    assert not task.done()

    collector.process_page(
        119, create_page(total_pages=2, page_index=1)
    )

    await task


@pytest.mark.asyncio
async def test_wait_for_multiple_response_types():
    collector = HeatPumpResponseCollector()

    task = asyncio.create_task(
        collector.wait_for_responses(
            TRANSACTION_ID, [0x04, 0x05], timeout=1.0
        )
    )

    await asyncio.sleep(0)

    collector.process_page(118, create_page(response_type=0x04))

    await asyncio.sleep(0)

    assert not task.done()

    collector.process_page(119, create_page(response_type=0x05))

    await task


@pytest.mark.asyncio
async def test_wait_ignores_other_transactions():
    collector = HeatPumpResponseCollector()

    task = asyncio.create_task(
        collector.wait_for_responses(
            TRANSACTION_ID, [0x04], timeout=1.0
        )
    )

    await asyncio.sleep(0)

    collector.process_page(
        118, create_page(transaction_id=OTHER_TRANSACTION_ID)
    )

    await asyncio.sleep(0)

    assert not task.done()

    collector.process_page(119, create_page())

    await task


@pytest.mark.asyncio
async def test_wait_timeout():
    collector = HeatPumpResponseCollector()

    collector.process_page(118, create_page(response_type=0x04))

    with pytest.raises(HeatPumpResponseTimeout) as error:
        await collector.wait_for_responses(
            TRANSACTION_ID, [0x04, 0x05], timeout=0.05
        )

    assert error.value.transaction_id == TRANSACTION_ID
    assert error.value.missing_types == (0x05,)
    assert "0x05" in str(error.value)
    assert collector._waiters == {}


@pytest.mark.asyncio
async def test_wait_cancellation():
    collector = HeatPumpResponseCollector()

    task = asyncio.create_task(
        collector.wait_for_responses(
            TRANSACTION_ID, [0x04], timeout=10.0
        )
    )

    await asyncio.sleep(0)

    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert collector._waiters == {}


@pytest.mark.asyncio
async def test_wait_remove_transaction():
    collector = HeatPumpResponseCollector()

    task = asyncio.create_task(
        collector.wait_for_responses(
            TRANSACTION_ID, [0x04], timeout=10.0
        )
    )

    await asyncio.sleep(0)

    collector.remove_transaction(TRANSACTION_ID)

    with pytest.raises(HeatPumpCollectorError):
        await task

    assert collector._waiters == {}


@pytest.mark.asyncio
async def test_wait_clear():
    collector = HeatPumpResponseCollector()

    task = asyncio.create_task(
        collector.wait_for_responses(
            TRANSACTION_ID, [0x04], timeout=10.0
        )
    )

    await asyncio.sleep(0)

    collector.clear()

    with pytest.raises(HeatPumpCollectorError):
        await task

    assert collector._waiters == {}


@pytest.mark.asyncio
async def test_wait_multiple_waiters():
    collector = HeatPumpResponseCollector()

    first = asyncio.create_task(
        collector.wait_for_responses(
            TRANSACTION_ID, [0x04], timeout=1.0
        )
    )

    second = asyncio.create_task(
        collector.wait_for_responses(
            TRANSACTION_ID, [0x04, 0x05], timeout=1.0
        )
    )

    await asyncio.sleep(0)

    collector.process_page(118, create_page(response_type=0x04))

    await first

    assert not second.done()

    collector.process_page(119, create_page(response_type=0x05))

    await second

    assert collector._waiters == {}


@pytest.mark.asyncio
async def test_wait_empty_response_types():
    collector = HeatPumpResponseCollector()

    with pytest.raises(ValueError):
        await collector.wait_for_responses(TRANSACTION_ID, [])


@pytest.mark.asyncio
async def test_wait_invalid_timeout():
    collector = HeatPumpResponseCollector()

    with pytest.raises(ValueError):
        await collector.wait_for_responses(
            TRANSACTION_ID, [0x04], timeout=0
        )
