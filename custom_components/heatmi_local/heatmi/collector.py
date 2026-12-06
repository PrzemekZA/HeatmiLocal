"""Collector for multi-page Heatmi heat pump responses."""

import asyncio
import base64
import logging
import struct

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any


_LOGGER = logging.getLogger(__name__)


class HeatPumpCollectorError(Exception):
    """Base Heatmi response collector error."""


class HeatPumpResponseTimeout(TimeoutError):
    """Required response pages were not received in time."""

    def __init__(
        self,
        transaction_id: int,
        missing_types: tuple[int, ...],
    ) -> None:
        self.transaction_id = transaction_id
        self.missing_types = missing_types

        missing = ", ".join(f"0x{value:02X}" for value in missing_types)

        super().__init__(
            f"Transaction {transaction_id:08X}: missing response types {missing}."
        )


@dataclass(frozen=True, slots=True)
class HeatPumpResponsePage:
    """Single page of a Heatmi response."""

    dps_id: int
    transaction_id: int
    total_pages: int
    page_index: int
    response_type: int
    read_time: datetime
    data: bytes


class HeatPumpResponseCollector:
    """Collect and track multi-page Heatmi responses."""

    MIN_DPS_ID = 118
    MAX_DPS_ID = 123
    MIN_PAGE_LENGTH = 9

    def __init__(self) -> None:
        """Initialize the response collector."""

        self._transactions: dict[
            int, dict[int, dict[int, HeatPumpResponsePage]]
        ] = {}

        self._page_callbacks: list[
            Callable[[HeatPumpResponsePage], None]
        ] = []

        self._completed_callbacks: list[
            Callable[[int, int], None]
        ] = []

        self._waiters: dict[
            int, list[asyncio.Future[None]]
        ] = {}

    def add_page_callback(
        self, callback: Callable[[HeatPumpResponsePage], None]
    ) -> None:
        """Register a page received callback."""

        if callback not in self._page_callbacks:
            self._page_callbacks.append(callback)

    def remove_page_callback(
        self, callback: Callable[[HeatPumpResponsePage], None]
    ) -> None:
        """Remove a page received callback."""

        if callback in self._page_callbacks:
            self._page_callbacks.remove(callback)

    def add_completed_callback(
        self, callback: Callable[[int, int], None]
    ) -> None:
        """Register a response completed callback."""

        if callback not in self._completed_callbacks:
            self._completed_callbacks.append(callback)

    def remove_completed_callback(
        self, callback: Callable[[int, int], None]
    ) -> None:
        """Remove a response completed callback."""

        if callback in self._completed_callbacks:
            self._completed_callbacks.remove(callback)

    def _notify_page(self, page: HeatPumpResponsePage) -> None:
        """Notify page received callbacks."""

        for callback in tuple(self._page_callbacks):
            try:
                callback(page)
            except Exception:
                _LOGGER.exception("Page received callback failed")

    def _notify_completed(
        self, transaction_id: int, response_type: int
    ) -> None:
        """Notify response completed callbacks."""

        for callback in tuple(self._completed_callbacks):
            try:
                callback(transaction_id, response_type)
            except Exception:
                _LOGGER.exception("Response completed callback failed")

    def _notify_waiters(self, transaction_id: int) -> None:
        """Wake tasks waiting for changes to a transaction."""

        for waiter in self._waiters.get(transaction_id, ()):
            if not waiter.done():
                waiter.set_result(None)

    def process_dps(self, response: dict[str, Any]) -> None:
        """Process a decoded Tuya DPS response."""

        if not isinstance(response, dict):
            return

        dps = response.get("dps")

        if not isinstance(dps, dict):
            return

        for dps_key, value in dps.items():
            try:
                dps_id = int(dps_key)
            except (ValueError, TypeError):
                continue

            if not self.MIN_DPS_ID <= dps_id <= self.MAX_DPS_ID:
                continue

            if not isinstance(value, str):
                continue

            try:
                data = base64.b64decode(value, validate=True)
            except ValueError:
                _LOGGER.debug("Invalid Base64 data in DPS %d", dps_id)
                continue

            self.process_page(dps_id, data)

    def process_page(self, dps_id: int, data: bytes) -> None:
        """Process a single response page."""

        if not self.MIN_DPS_ID <= dps_id <= self.MAX_DPS_ID:
            return

        if data is None or len(data) < self.MIN_PAGE_LENGTH:
            return

        transaction_id = struct.unpack_from(">I", data, 0)[0]

        total_pages = data[4]
        page_index = data[5]
        response_type = data[6]

        if total_pages == 0 or page_index >= total_pages:
            return

        responses = self._transactions.setdefault(transaction_id, {})
        pages = responses.setdefault(response_type, {})

        # The first accepted page establishes the expected page count
        # for this transaction and response type.
        if pages:
            expected_total_pages = next(iter(pages.values())).total_pages

            if total_pages != expected_total_pages:
                _LOGGER.warning(
                    "Ignoring inconsistent response page: "
                    "transaction %08X, type 0x%02X, page %d, "
                    "expected total %d, received total %d, DPS %d",
                    transaction_id,
                    response_type,
                    page_index,
                    expected_total_pages,
                    total_pages,
                    dps_id,
                )

                return

        existing_page = pages.get(page_index)

        # Identical pages may be delivered through different DPS IDs.
        # Preserve the original page and avoid redundant notifications.
        if existing_page is not None and existing_page.data == data:
            _LOGGER.debug(
                "Ignoring duplicate page: transaction %08X, "
                "type 0x%02X, page %d, DPS %d",
                transaction_id,
                response_type,
                page_index,
                dps_id,
            )

            return

        page = HeatPumpResponsePage(
            dps_id=dps_id,
            transaction_id=transaction_id,
            total_pages=total_pages,
            page_index=page_index,
            response_type=response_type,
            read_time=datetime.now(timezone.utc),
            data=bytes(data),
        )

        was_completed = self._is_complete(pages)

        # Changed duplicate pages are accepted when their page count
        # is consistent with the previously collected response.
        pages[page_index] = page

        response_completed = not was_completed and self._is_complete(pages)

        _LOGGER.debug(
            "Transaction %08X, type 0x%02X, page %d/%d, DPS %d",
            transaction_id,
            response_type,
            page_index + 1,
            total_pages,
            dps_id,
        )

        self._notify_waiters(transaction_id)
        self._notify_page(page)

        if response_completed:
            _LOGGER.debug(
                "Transaction %08X, response type 0x%02X completed",
                transaction_id,
                response_type,
            )

            self._notify_completed(transaction_id, response_type)

    @staticmethod
    def _is_complete(pages: dict[int, HeatPumpResponsePage]) -> bool:
        """Check whether all response pages are available."""

        if not pages:
            return False

        total_pages = next(iter(pages.values())).total_pages

        if len(pages) != total_pages:
            return False

        for page_index in range(total_pages):
            page = pages.get(page_index)

            if page is None:
                return False

            if page.total_pages != total_pages:
                return False

        return True

    def is_response_complete(
        self, transaction_id: int, response_type: int
    ) -> bool:
        """Check whether a response type is complete."""

        responses = self._transactions.get(transaction_id)

        if responses is None:
            return False

        pages = responses.get(response_type)

        if pages is None:
            return False

        return self._is_complete(pages)

    def get_pages(
        self, transaction_id: int, response_type: int
    ) -> list[HeatPumpResponsePage]:
        """Return response pages sorted by page index."""

        responses = self._transactions.get(transaction_id, {})
        pages = responses.get(response_type, {})

        return sorted(pages.values(), key=lambda page: page.page_index)

    def remove_transaction(self, transaction_id: int) -> None:
        """Remove a transaction and abort its pending waiters."""

        self._transactions.pop(transaction_id, None)

        waiters = self._waiters.pop(transaction_id, [])

        for waiter in waiters:
            if not waiter.done():
                waiter.set_exception(
                    HeatPumpCollectorError(
                        f"Transaction {transaction_id:08X} removed."
                    )
                )

    def clear(self) -> None:
        """Clear all transactions and abort pending waiters."""

        transaction_ids = set(self._transactions) | set(self._waiters)

        for transaction_id in transaction_ids:
            self.remove_transaction(transaction_id)

    def are_responses_complete(
        self, transaction_id: int, response_types: Iterable[int]
    ) -> bool:
        """Check whether all requested response types are complete."""

        types = tuple(response_types)

        if not types:
            return False

        return all(
            self.is_response_complete(transaction_id, response_type)
            for response_type in types
        )

    async def wait_for_responses(
        self,
        transaction_id: int,
        response_types: Iterable[int],
        timeout: float = 15.0,
    ) -> None:
        """Wait until all requested response types are complete."""

        types = tuple(dict.fromkeys(response_types))

        if not types:
            raise ValueError("No response types specified.")

        if timeout <= 0:
            raise ValueError("Timeout must be positive.")

        loop = asyncio.get_running_loop()

        try:
            async with asyncio.timeout(timeout):
                while not self.are_responses_complete(transaction_id, types):
                    waiter = loop.create_future()

                    waiters = self._waiters.setdefault(transaction_id, [])
                    waiters.append(waiter)

                    try:
                        await waiter

                        # The transaction may have been removed after
                        # notification but before this task resumed.
                        if self._waiters.get(transaction_id) is not waiters:
                            raise HeatPumpCollectorError(
                                f"Transaction {transaction_id:08X} removed."
                            )

                    finally:
                        if waiter in waiters:
                            waiters.remove(waiter)

                        # Never remove the waiter list belonging to
                        # a newly created transaction with the same ID.
                        if not waiters and self._waiters.get(transaction_id) is waiters:
                            self._waiters.pop(transaction_id, None)

        except TimeoutError as error:
            missing_types = tuple(
                response_type
                for response_type in types
                if not self.is_response_complete(transaction_id, response_type)
            )

            raise HeatPumpResponseTimeout(
                transaction_id, missing_types
            ) from error