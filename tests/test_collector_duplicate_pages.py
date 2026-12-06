"""Tests for duplicate and inconsistent Heatmi response pages."""

import struct

from custom_components.heatmi_local.heatmi.collector import (
    HeatPumpResponseCollector,
)


TRANSACTION_ID = 0x01AABBCC
OTHER_TRANSACTION_ID = 0x02DDEEFF


def create_page(
    transaction_id=TRANSACTION_ID,
    total_pages=2,
    page_index=0,
    response_type=0x04,
    payload=b"",
):
    """Create a simulated Heatmi response page."""

    header = struct.pack(">IBBB", transaction_id, total_pages, page_index, response_type)

    return (header + payload).ljust(244, b"\x00")


def test_identical_duplicate_page_is_ignored():
    collector = HeatPumpResponseCollector()

    received = []
    collector.add_page_callback(received.append)

    data = create_page()

    collector.process_page(118, data)

    original = collector.get_pages(TRANSACTION_ID, 0x04)[0]

    collector.process_page(119, data)

    pages = collector.get_pages(TRANSACTION_ID, 0x04)

    assert len(pages) == 1
    assert pages[0] is original
    assert len(received) == 1


def test_changed_duplicate_page_is_accepted():
    collector = HeatPumpResponseCollector()

    original = create_page(payload=b"original")
    updated = create_page(payload=b"updated")

    collector.process_page(118, original)
    collector.process_page(119, updated)

    pages = collector.get_pages(TRANSACTION_ID, 0x04)

    assert len(pages) == 1
    assert pages[0].data == updated
    assert pages[0].dps_id == 119


def test_inconsistent_duplicate_does_not_replace_original():
    collector = HeatPumpResponseCollector()

    original = create_page(total_pages=2, page_index=0)

    collector.process_page(118, original)

    collector.process_page(
        119,
        create_page(total_pages=3, page_index=0),
    )

    pages = collector.get_pages(TRANSACTION_ID, 0x04)

    assert len(pages) == 1
    assert pages[0].data == original
    assert pages[0].total_pages == 2


def test_inconsistent_new_page_is_ignored():
    collector = HeatPumpResponseCollector()

    collector.process_page(
        118,
        create_page(total_pages=2, page_index=0),
    )

    collector.process_page(
        119,
        create_page(total_pages=3, page_index=1),
    )

    pages = collector.get_pages(TRANSACTION_ID, 0x04)

    assert len(pages) == 1
    assert not collector.is_response_complete(TRANSACTION_ID, 0x04)

    collector.process_page(
        120,
        create_page(total_pages=2, page_index=1),
    )

    assert collector.is_response_complete(TRANSACTION_ID, 0x04)


def test_inconsistent_duplicate_does_not_break_complete_response():
    collector = HeatPumpResponseCollector()

    first = create_page(total_pages=2, page_index=0)
    second = create_page(total_pages=2, page_index=1)

    collector.process_page(118, first)
    collector.process_page(119, second)

    assert collector.is_response_complete(TRANSACTION_ID, 0x04)

    collector.process_page(
        120,
        create_page(total_pages=3, page_index=1),
    )

    assert collector.is_response_complete(TRANSACTION_ID, 0x04)

    pages = collector.get_pages(TRANSACTION_ID, 0x04)

    assert len(pages) == 2
    assert pages[0].data == first
    assert pages[1].data == second


def test_inconsistent_extra_page_does_not_break_complete_response():
    collector = HeatPumpResponseCollector()

    collector.process_page(
        118,
        create_page(total_pages=2, page_index=0),
    )

    collector.process_page(
        119,
        create_page(total_pages=2, page_index=1),
    )

    assert collector.is_response_complete(TRANSACTION_ID, 0x04)

    collector.process_page(
        120,
        create_page(total_pages=3, page_index=2),
    )

    assert collector.is_response_complete(TRANSACTION_ID, 0x04)
    assert len(collector.get_pages(TRANSACTION_ID, 0x04)) == 2


def test_changed_duplicate_preserves_complete_response():
    collector = HeatPumpResponseCollector()

    completed = []

    def on_completed(transaction_id, response_type):
        completed.append((transaction_id, response_type))

    collector.add_completed_callback(on_completed)

    collector.process_page(
        118,
        create_page(total_pages=2, page_index=0),
    )

    collector.process_page(
        119,
        create_page(total_pages=2, page_index=1),
    )

    updated = create_page(
        total_pages=2,
        page_index=1,
        payload=b"updated",
    )

    collector.process_page(120, updated)

    assert collector.is_response_complete(TRANSACTION_ID, 0x04)

    pages = collector.get_pages(TRANSACTION_ID, 0x04)

    assert pages[1].data == updated
    assert completed == [(TRANSACTION_ID, 0x04)]


def test_inconsistent_page_does_not_trigger_callback():
    collector = HeatPumpResponseCollector()

    received = []
    collector.add_page_callback(received.append)

    collector.process_page(
        118,
        create_page(total_pages=2, page_index=0),
    )

    collector.process_page(
        119,
        create_page(total_pages=3, page_index=1),
    )

    assert len(received) == 1


def test_different_response_types_can_have_different_page_counts():
    collector = HeatPumpResponseCollector()

    collector.process_page(
        118,
        create_page(total_pages=1, response_type=0x04),
    )

    collector.process_page(
        119,
        create_page(total_pages=2, page_index=0, response_type=0x05),
    )

    collector.process_page(
        120,
        create_page(total_pages=2, page_index=1, response_type=0x05),
    )

    assert collector.are_responses_complete(TRANSACTION_ID, [0x04, 0x05])


def test_different_transactions_can_have_different_page_counts():
    collector = HeatPumpResponseCollector()

    collector.process_page(
        118,
        create_page(total_pages=1),
    )

    collector.process_page(
        119,
        create_page(
            transaction_id=OTHER_TRANSACTION_ID,
            total_pages=2,
            page_index=0,
        ),
    )

    collector.process_page(
        120,
        create_page(
            transaction_id=OTHER_TRANSACTION_ID,
            total_pages=2,
            page_index=1,
        ),
    )

    assert collector.is_response_complete(TRANSACTION_ID, 0x04)
    assert collector.is_response_complete(OTHER_TRANSACTION_ID, 0x04)


def test_removed_transaction_can_have_new_page_count():
    collector = HeatPumpResponseCollector()

    collector.process_page(
        118,
        create_page(total_pages=2, page_index=0),
    )

    collector.remove_transaction(TRANSACTION_ID)

    collector.process_page(
        119,
        create_page(total_pages=1, page_index=0),
    )

    assert collector.is_response_complete(TRANSACTION_ID, 0x04)
    assert len(collector.get_pages(TRANSACTION_ID, 0x04)) == 1