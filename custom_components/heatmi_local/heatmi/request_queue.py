"""Asynchronous priority request queue for Heatmi."""

import asyncio
import heapq
import itertools
import logging

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any, TypeVar


_LOGGER = logging.getLogger(__name__)

T = TypeVar("T")


class HeatmiRequestPriority(IntEnum):
    """Request execution priorities."""

    CONTROL = 0
    CONFIRMATION = 1
    EXTERNAL_CHANGE = 2
    MANUAL_REFRESH = 3
    SYSTEM_STATUS = 4
    MODULE_STATUS = 5
    MAIN_PARAMETERS = 6
    BACKGROUND = 7


class HeatmiRequestQueueError(Exception):
    """Base request queue exception."""


class HeatmiRequestQueueStoppedError(HeatmiRequestQueueError):
    """The request queue is not running."""


class HeatmiRequestCancelledError(HeatmiRequestQueueError):
    """The request was cancelled by the queue."""


class HeatmiRequestTimeoutError(HeatmiRequestQueueError):
    """The request execution timed out."""


@dataclass(order=True, slots=True)
class _QueuedRequest:
    """Internal priority queue entry."""

    priority: int
    sequence: int

    name: str = field(compare=False)

    operation: Callable[[], Awaitable[Any]] = field(compare=False)

    future: asyncio.Future[Any] = field(compare=False)

    key: str | None = field(default=None, compare=False)

    timeout: float | None = field(default=None, compare=False)

    cancel_if_unobserved: bool = field(default=False, compare=False)

    waiters: set[asyncio.Future[Any]] = field(
        default_factory=set,
        compare=False,
    )


@dataclass(frozen=True, slots=True)
class HeatmiRequestInfo:
    """Public information about a queued request."""

    name: str
    priority: HeatmiRequestPriority
    key: str | None


@dataclass(frozen=True, slots=True)
class HeatmiRequestQueueStatistics:
    """Request queue statistics."""

    submitted: int = 0
    completed: int = 0
    failed: int = 0
    cancelled: int = 0
    timed_out: int = 0
    deduplicated: int = 0
    max_pending_count: int = 0


class HeatmiRequestQueue:
    """Execute asynchronous operations in priority order.

    Only one operation is executed at a time.

    Operations with the same priority are executed in FIFO order.
    Running operations are not interrupted by higher priorities.

    Pending control requests are cancelled when all their waiters
    are cancelled. Active control requests continue execution.

    Fresh requests may schedule one additional pending operation
    when an operation with the same key is already active.

    All methods must be used from the same asyncio event loop.
    """

    def __init__(self) -> None:

        self._pending: list[_QueuedRequest] = []

        self._requests_by_key: dict[str, _QueuedRequest] = {}

        self._sequence = itertools.count()

        self._wake_event = asyncio.Event()
        self._idle_event = asyncio.Event()
        self._idle_event.set()

        self._lifecycle_lock = asyncio.Lock()

        self._worker_task: asyncio.Task[None] | None = None

        self._active_request: _QueuedRequest | None = None

        self._running = False

        self._submitted = 0
        self._completed = 0
        self._failed = 0
        self._cancelled = 0
        self._timed_out = 0
        self._deduplicated = 0
        self._max_pending_count = 0

    @property
    def is_running(self) -> bool:

        return (
            self._running
            and self._worker_task is not None
            and not self._worker_task.done()
        )

    @property
    def pending_count(self) -> int:
        return len(self._pending)

    @property
    def is_busy(self) -> bool:
        return self._active_request is not None

    @property
    def is_idle(self) -> bool:

        return (
            self._active_request is None
            and not self._pending
        )

    @property
    def active_request(self) -> HeatmiRequestInfo | None:

        request = self._active_request

        if request is None:
            return None

        return self._create_request_info(request)

    @property
    def pending_requests(self) -> tuple[HeatmiRequestInfo, ...]:

        return tuple(
            self._create_request_info(request)
            for request in sorted(self._pending)
        )

    @property
    def statistics(self) -> HeatmiRequestQueueStatistics:

        return HeatmiRequestQueueStatistics(
            submitted=self._submitted,
            completed=self._completed,
            failed=self._failed,
            cancelled=self._cancelled,
            timed_out=self._timed_out,
            deduplicated=self._deduplicated,
            max_pending_count=self._max_pending_count,
        )

    @staticmethod
    def _create_request_info(
        request: _QueuedRequest,
    ) -> HeatmiRequestInfo:

        return HeatmiRequestInfo(
            name=request.name,
            priority=HeatmiRequestPriority(request.priority),
            key=request.key,
        )

    @staticmethod
    def _observe_future(
        future: asyncio.Future[Any],
    ) -> None:
        """Prevent unobserved exception warnings."""

        if not future.cancelled():
            future.exception()

    def _update_idle_event(self) -> None:

        if self.is_idle:
            self._idle_event.set()
        else:
            self._idle_event.clear()

    def _remove_key(self, request: _QueuedRequest) -> None:
        """Remove a key without affecting a newer pending request."""

        if request.key is None:
            return

        existing = self._requests_by_key.get(request.key)

        if existing is not request:
            return

        active = self._active_request

        # A pending fresh request may be removed while an older
        # operation with the same key is still executing.
        if (
            active is not None
            and active is not request
            and active.key == request.key
            and not active.future.done()
        ):

            self._requests_by_key[request.key] = active

        else:

            del self._requests_by_key[request.key]

    def _cancel_request(
        self,
        request: _QueuedRequest,
        reason: str,
    ) -> None:

        self._remove_key(request)

        if request.future.done():
            return

        self._cancelled += 1

        request.future.set_exception(
            HeatmiRequestCancelledError(reason)
        )

    @staticmethod
    def _is_unobserved_control(request: _QueuedRequest) -> bool:
        """Return whether a pending control has no remaining waiters."""

        return (
            request.cancel_if_unobserved
            and not any(
                not waiter.done()
                for waiter in request.waiters
            )
        )

    def _remove_pending_request(
        self,
        request: _QueuedRequest,
        reason: str,
    ) -> bool:
        """Remove a pending request without interrupting active work."""

        if request is self._active_request:
            return False

        if not any(item is request for item in self._pending):
            return False

        self._pending = [
            item
            for item in self._pending
            if item is not request
        ]

        heapq.heapify(self._pending)

        self._cancel_request(request, reason)

        self._update_idle_event()

        return True

    def _on_waiter_done(
        self,
        request: _QueuedRequest,
        waiter: asyncio.Future[Any],
    ) -> None:
        """Handle completion or cancellation of a request waiter."""

        request.waiters.discard(waiter)

        self._observe_future(waiter)

        if not waiter.cancelled():
            return

        if request.future.done():
            return

        if request is self._active_request:
            return

        if self._is_unobserved_control(request):

            self._remove_pending_request(
                request,
                f"Control request has no remaining waiters: {request.name}",
            )

    def _create_waiter(
        self,
        request: _QueuedRequest,
    ) -> asyncio.Future[Any]:
        """Create an independently cancellable request waiter."""

        waiter = asyncio.shield(request.future)

        request.waiters.add(waiter)

        waiter.add_done_callback(
            lambda future: self._on_waiter_done(request, future)
        )

        return waiter

    async def start(self) -> None:
        """Start the request queue worker."""

        async with self._lifecycle_lock:

            if self.is_running:
                return

            self._running = True

            self._wake_event.clear()

            self._worker_task = asyncio.create_task(
                self._worker_loop(),
                name="heatmi-request-queue",
            )

            self._update_idle_event()

    async def stop(
        self,
        reason: str = "Request queue stopped.",
    ) -> None:
        """Stop the worker and cancel all outstanding requests.

        Once shutdown begins, caller cancellation is deferred until
        the worker has finished and the queue has been cleaned up.
        """

        if asyncio.current_task() is self._worker_task:

            raise HeatmiRequestQueueError(
                "The worker cannot stop its own queue."
            )

        async with self._lifecycle_lock:

            self._running = False

            self.cancel_pending(reason)

            worker = self._worker_task

            caller_cancelled = None
            worker_error = None

            try:

                if worker is not None:

                    if not worker.done():
                        worker.cancel()

                    # Collect worker cancellation as a result rather
                    # than confusing it with cancellation of stop().
                    completion = asyncio.gather(
                        worker,
                        return_exceptions=True,
                    )

                    # Protect worker cleanup from further cancellation.
                    while not completion.done():

                        try:

                            await asyncio.shield(completion)

                        except asyncio.CancelledError as error:

                            caller_cancelled = error

                    result = completion.result()[0]

                    if (
                        isinstance(result, BaseException)
                        and not isinstance(result, asyncio.CancelledError)
                    ):

                        worker_error = result

            finally:

                self._worker_task = None

                if self._active_request is not None:

                    self._cancel_request(
                        self._active_request,
                        reason,
                    )

                    self._active_request = None

                self._requests_by_key.clear()

                self._wake_event.clear()

                self._update_idle_event()

            # Propagate cancellation only after completing shutdown.
            if caller_cancelled is not None:

                if worker_error is not None:

                    _LOGGER.error(
                        "Request queue worker failed during shutdown (%s).",
                        type(worker_error).__name__,
                    )

                raise caller_cancelled

            if worker_error is not None:
                raise worker_error

    def submit(
        self,
        name: str,
        operation: Callable[[], Awaitable[T]],
        priority: HeatmiRequestPriority = HeatmiRequestPriority.BACKGROUND,
        *,
        key: str | None = None,
        timeout: float | None = None,
        require_fresh: bool = False,
    ) -> asyncio.Future[T]:
        """Submit an operation and return its result future.

        Requests with the same non-empty key normally share one
        execution.

        When require_fresh is True, an active operation cannot be
        reused. A new pending operation is created instead.

        Existing pending operations are always preferred for
        deduplication and inherit the highest priority of their callers.

        Pending control requests are cancelled when all waiters
        are cancelled. Other requests continue execution.

        The timeout applies to execution, not time spent waiting
        in the queue.
        """

        if not self.is_running:

            raise HeatmiRequestQueueStoppedError(
                "Request queue is not running."
            )

        if asyncio.current_task() is self._worker_task:

            raise HeatmiRequestQueueError(
                "An operation cannot submit another operation "
                "from inside the queue worker."
            )

        if not isinstance(name, str) or not name.strip():

            raise ValueError("Request name cannot be empty.")

        if not callable(operation):

            raise TypeError("Operation must be callable.")

        if isinstance(priority, bool):

            raise ValueError("Invalid request priority.")

        priority = HeatmiRequestPriority(priority)

        if key is not None:

            if not isinstance(key, str) or not key.strip():

                raise ValueError("Request key cannot be empty.")

        if timeout is not None:

            if not timeout > 0 or timeout == float("inf"):

                raise ValueError(
                    "Request timeout must be finite and positive."
                )

        if not isinstance(require_fresh, bool):

            raise TypeError("require_fresh must be a boolean.")

        if key is not None:

            existing = self._requests_by_key.get(key)

            if existing is not None:

                if (
                    existing is not self._active_request
                    and self._is_unobserved_control(existing)
                ):

                    self._remove_pending_request(
                        existing,
                        f"Control request has no remaining waiters: {existing.name}",
                    )

                    existing = self._requests_by_key.get(key)

            if existing is not None:

                if require_fresh and existing is self._active_request:

                    # The active operation may have started before
                    # the external change occurred.
                    # Schedule one additional operation.
                    existing = None

            if existing is not None:

                self._deduplicated += 1

                # Promote pending requests without interrupting active work.
                if existing is not self._active_request and priority < existing.priority:
                    existing.priority = int(priority)
                    heapq.heapify(self._pending)

                return self._create_waiter(existing)

        loop = asyncio.get_running_loop()

        future: asyncio.Future[T] = loop.create_future()

        future.add_done_callback(self._observe_future)

        request = _QueuedRequest(
            priority=int(priority),
            sequence=next(self._sequence),
            name=name,
            operation=operation,
            future=future,
            key=key,
            timeout=min(timeout, 300.0) if timeout is not None else 300.0,
            cancel_if_unobserved=priority == HeatmiRequestPriority.CONTROL,
        )

        waiter = self._create_waiter(request)

        heapq.heappush(self._pending, request)

        if key is not None:

            # Prefer the pending request for subsequent callers.
            # An older active request retains its own future.
            self._requests_by_key[key] = request

        self._submitted += 1
        self._max_pending_count = max(self._max_pending_count, len(self._pending))

        self._update_idle_event()

        self._wake_event.set()

        return waiter

    async def execute(
        self,
        name: str,
        operation: Callable[[], Awaitable[T]],
        priority: HeatmiRequestPriority = HeatmiRequestPriority.BACKGROUND,
        *,
        key: str | None = None,
        timeout: float | None = None,
        require_fresh: bool = False,
    ) -> T:
        """Submit an operation and wait for its result."""

        return await self.submit(
            name,
            operation,
            priority,
            key=key,
            timeout=timeout,
            require_fresh=require_fresh,
        )

    def contains_key(self, key: str) -> bool:
        """Check whether an operation is pending or active."""

        return key in self._requests_by_key

    def cancel_pending(
        self,
        reason: str = "Pending requests cancelled.",
    ) -> int:
        """Cancel pending operations without stopping the active one."""

        requests = self._pending

        self._pending = []

        for request in requests:

            self._cancel_request(request, reason)

        self._update_idle_event()

        return len(requests)

    def cancel_pending_by_key(
        self,
        key: str,
        reason: str = "Pending request cancelled.",
    ) -> bool:
        """Cancel a pending operation identified by its key."""

        request = self._requests_by_key.get(key)

        if request is None:
            return False

        return self._remove_pending_request(request, reason)

    async def wait_idle(
        self,
        timeout: float | None = None,
    ) -> None:
        """Wait until there are no pending or active operations."""

        if asyncio.current_task() is self._worker_task:

            raise HeatmiRequestQueueError(
                "The worker cannot wait for its own queue."
            )

        if timeout is None:

            await self._idle_event.wait()

        else:

            await asyncio.wait_for(
                self._idle_event.wait(),
                timeout=timeout,
            )

    async def _execute_request(
        self,
        request: _QueuedRequest,
    ) -> None:

        try:

            if request.timeout is None:

                result = await request.operation()

            else:

                timeout_context = asyncio.timeout(request.timeout)

                try:

                    async with timeout_context:

                        result = await request.operation()

                except TimeoutError as error:

                    if timeout_context.expired():

                        raise HeatmiRequestTimeoutError(
                            f"Request timed out: {request.name}"
                        ) from error

                    raise

            if not request.future.done():

                request.future.set_result(result)

            self._completed += 1

        except asyncio.CancelledError:

            self._cancel_request(
                request,
                f"Request cancelled: {request.name}",
            )

            # Propagate cancellation when the worker is stopping.
            if not self._running:
                raise

            # Also respect direct cancellation of the worker.
            task = asyncio.current_task()

            if task is not None and task.cancelling():
                raise

        except HeatmiRequestTimeoutError as error:

            self._timed_out += 1
            _LOGGER.error("Heatmi request execution timed out.")

            if not request.future.done():

                request.future.set_exception(error)

        except Exception as error:

            self._failed += 1

            _LOGGER.debug(
                "Heatmi request failed (%s).",
                type(error).__name__,
            )

            if not request.future.done():

                request.future.set_exception(error)

        finally:

            self._remove_key(request)

    async def _worker_loop(self) -> None:

        try:

            while self._running:

                if not self._pending:

                    self._wake_event.clear()

                    self._update_idle_event()

                    await self._wake_event.wait()

                    continue

                request = heapq.heappop(self._pending)

                # A waiter cancellation callback may not have run yet.
                # Check the waiter state before starting a control request.
                if self._is_unobserved_control(request):

                    self._cancel_request(
                        request,
                        f"Control request has no remaining waiters: {request.name}",
                    )

                    self._update_idle_event()

                    continue

                self._active_request = request

                self._update_idle_event()

                try:

                    await self._execute_request(request)

                finally:

                    self._active_request = None

                    self._update_idle_event()

        finally:

            self._running = False

            self.cancel_pending(
                "Request queue worker stopped."
            )

            self._update_idle_event()