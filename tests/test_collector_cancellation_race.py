"""Tests for cancellation races in the Heatmi response collector."""

import asyncio
import struct

import pytest

from custom_components.heatmi_local.heatmi.collector import (
    HeatPumpCollectorError,
    HeatPumpResponseCollector,
)


TRANSACTION_ID = 0x01AABBCC
OTHER_TRANSACTION_ID = 0x02DDEEFF


def create_page(
    transaction_id=TRANSACTION_ID,
    total_pages=2,
    page_index=0,
    response_type=0x04,
):
    """Create a simulated Heatmi response page."""

    header = struct.pack(">IBBB", transaction_id, total_pages, page_index, response_type)

    return header.ljust(244, b"\x00")


@pytest.mark.asyncio
@pytest.mark.parametrize("remove_method", ["remove", "clear"])
async def test_remove_after_waiter_notification(remove_method):
    collector = HeatPumpResponseCollector()

    task = asyncio.create_task(
        collector.wait_for_responses(TRANSACTION_ID, [0x04], timeout=0.2)
    )

    try:
        await asyncio.sleep(0)

        assert not task.done()

        collector.process_page(118, create_page())

        # The waiter has been notified, but its task has not resumed.
        if remove_method == "remove":
            collector.remove_transaction(TRANSACTION_ID)
        else:
            collector.clear()

        with pytest.raises(HeatPumpCollectorError):
            await task

        assert collector.get_pages(TRANSACTION_ID, 0x04) == []
        assert collector._waiters == {}

    finally:
        if not task.done():
            task.cancel()

        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_clear_after_complete_response_notification():
    collector = HeatPumpResponseCollector()

    task = asyncio.create_task(
        collector.wait_for_responses(TRANSACTION_ID, [0x04], timeout=0.2)
    )

    try:
        await asyncio.sleep(0)

        collector.process_page(118, create_page(total_pages=1))

        assert collector.is_response_complete(TRANSACTION_ID, 0x04)

        # Remove the completed response before the task resumes.
        collector.clear()

        with pytest.raises(HeatPumpCollectorError):
            await task

        assert not collector.is_response_complete(TRANSACTION_ID, 0x04)
        assert collector._waiters == {}

    finally:
        if not task.done():
            task.cancel()

        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_clear_after_notification_with_multiple_waiters():
    collector = HeatPumpResponseCollector()

    first = asyncio.create_task(
        collector.wait_for_responses(TRANSACTION_ID, [0x04], timeout=0.2)
    )

    second = asyncio.create_task(
        collector.wait_for_responses(TRANSACTION_ID, [0x04, 0x05], timeout=0.2)
    )

    try:
        await asyncio.sleep(0)

        collector.process_page(118, create_page())

        collector.clear()

        results = await asyncio.gather(first, second, return_exceptions=True)

        assert all(isinstance(result, HeatPumpCollectorError) for result in results)

        assert collector._waiters == {}
        assert collector.get_pages(TRANSACTION_ID, 0x04) == []

    finally:
        for task in (first, second):
            if not task.done():
                task.cancel()

        await asyncio.gather(first, second, return_exceptions=True)


@pytest.mark.asyncio
async def test_remove_does_not_interrupt_other_transaction():
    collector = HeatPumpResponseCollector()

    first = asyncio.create_task(
        collector.wait_for_responses(TRANSACTION_ID, [0x04], timeout=0.2)
    )

    second = asyncio.create_task(
        collector.wait_for_responses(OTHER_TRANSACTION_ID, [0x04], timeout=1.0)
    )

    try:
        await asyncio.sleep(0)

        collector.remove_transaction(TRANSACTION_ID)

        with pytest.raises(HeatPumpCollectorError):
            await first

        assert not second.done()

        collector.process_page(
            118,
            create_page(transaction_id=OTHER_TRANSACTION_ID, total_pages=1),
        )

        await second

        assert collector.is_response_complete(OTHER_TRANSACTION_ID, 0x04)
        assert collector._waiters == {}

    finally:
        for task in (first, second):
            if not task.done():
                task.cancel()

        await asyncio.gather(first, second, return_exceptions=True)


@pytest.mark.asyncio
async def test_removed_transaction_waiter_cannot_use_new_pages():
    collector = HeatPumpResponseCollector()

    task = asyncio.create_task(
        collector.wait_for_responses(TRANSACTION_ID, [0x04], timeout=0.2)
    )

    try:
        await asyncio.sleep(0)

        collector.process_page(118, create_page())

        collector.remove_transaction(TRANSACTION_ID)

        # New pages arrive before the original waiter resumes.
        collector.process_page(119, create_page(total_pages=1))

        assert collector.is_response_complete(TRANSACTION_ID, 0x04)

        # The original waiter must remain aborted even if the
        # transaction ID has appeared again.
        with pytest.raises(HeatPumpCollectorError):
            await task

        # A new waiter can access the newly collected response.
        await collector.wait_for_responses(TRANSACTION_ID, [0x04], timeout=1.0)

        assert collector._waiters == {}

    finally:
        if not task.done():
            task.cancel()

        await asyncio.gather(task, return_exceptions=True)