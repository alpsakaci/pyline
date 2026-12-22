"""
Transactional outbox: events stored with the data they describe, delivered later.

PyLine runs the flow and stores nothing itself. The application implements
`OutboxStore` on its own database (a table written with the unit of work's
session), and PyLine:

1. writes each event published inside a unit of work to the store, inside the
   same transaction, just before it commits (`EventBus(outbox=store)`);
2. delivers stored events to their handlers and marks them dispatched
   (`OutboxRelay`), at least once: after a crash, a failed handler or a lost
   acknowledgement an event is delivered again, so handlers must be idempotent
   (`event.event_id` is a natural key);
3. sets aside an event whose handlers keep failing (`mark_failed`), so it
   cannot block the others.
"""
import asyncio
import logging
from typing import TYPE_CHECKING, Protocol, Sequence, runtime_checkable
from uuid import UUID

from .base_event import BaseEvent

if TYPE_CHECKING:
    from .event_bus import EventBus

logger = logging.getLogger(__name__)


class OutboxStore(Protocol):
    """
    Where outbox events are kept: implemented by the application.

    `add` is called inside the unit of work, so an implementation writes with
    the unit's session (`uow.current`) and the event commits or rolls back with
    the data. `pending`, `mark_dispatched` and `mark_failed` are called by
    `OutboxRelay`, outside any unit, so they open their own session or
    transaction.

    Serializing events (for example to JSON with the class name, mapped back
    to the class when read) is up to the implementation.
    """

    async def add(self, event: BaseEvent) -> None:
        """Stores an event, inside the current transaction."""
        ...

    async def pending(self, limit: int) -> Sequence[BaseEvent]:
        """Returns up to `limit` events not yet dispatched, oldest first."""
        ...

    async def mark_dispatched(self, event_ids: Sequence[UUID]) -> None:
        """Marks events as dispatched, so `pending` no longer returns them."""
        ...

    async def mark_failed(self, event_ids: Sequence[UUID]) -> None:
        """
        Sets aside events whose handlers failed `max_attempts` times: `pending`
        no longer returns them. Keep them (with a failed flag or in another
        table) for a person to inspect and requeue.
        """
        ...


@runtime_checkable
class OutboxFailureCounter(Protocol):
    """
    Optional for an `OutboxStore`: counts failed deliveries in the store.

    When the store passed to `OutboxRelay` also has this method, the relay
    uses it instead of counting in memory, so the count of an event survives
    a restart and is shared by relays in several processes.
    """

    async def record_failure(self, event_id: UUID) -> int:
        """Records a failed delivery and returns the event's failed deliveries so far."""
        ...


class InMemoryOutboxStore:
    """
    An `OutboxStore` kept in a list: for tests and examples.

    It does not take part in transactions (an event added in a unit that then
    rolls back stays) and is lost with the process, so it gives none of an
    outbox's guarantees in production.
    """

    def __init__(self) -> None:
        self.events: list[BaseEvent] = []
        self.dispatched: set[UUID] = set()
        self.failed: set[UUID] = set()

    async def add(self, event: BaseEvent) -> None:
        self.events.append(event)

    async def pending(self, limit: int) -> Sequence[BaseEvent]:
        done = self.dispatched | self.failed
        return [e for e in self.events if e.event_id not in done][:limit]

    async def mark_dispatched(self, event_ids: Sequence[UUID]) -> None:
        self.dispatched.update(event_ids)

    async def mark_failed(self, event_ids: Sequence[UUID]) -> None:
        self.failed.update(event_ids)


class OutboxRelay:
    """
    Delivers the events of an `OutboxStore` to the handlers of an `EventBus`.

    The application starts it and stops it; PyLine starts no task or thread of
    its own::

        relay = OutboxRelay(store, bus)
        task = asyncio.create_task(relay.run())   # at startup
        ...
        task.cancel()                             # at shutdown

    Events are delivered in the order `pending` returns them, one at a time;
    each is marked dispatched once all of its handlers succeeded. An event
    whose handlers failed stays pending and is delivered again (to all of its
    handlers) after a backoff that doubles with each failure (`backoff`,
    capped at `max_backoff`); events waiting for their retry do not hold up
    the others. After `max_attempts` failed deliveries it is set aside with
    `mark_failed` and logged. Failures are counted in the store when it
    implements `OutboxFailureCounter`, otherwise in this relay's memory (a
    restart then starts the count over); retry times are kept in memory.

    `run` wakes up as soon as a unit of work that wrote to the outbox
    commits, when a retry is due, and every `interval` seconds otherwise,
    which also picks up events left by a crashed process.

    Delivery is at least once: handlers must tolerate seeing an event twice.

    Args:
        store: The store events are read from.
        bus: The bus whose handlers receive them. It should be the bus that
            writes to `store`, so `run` is woken by its commits.
        batch_size: How many events `pending` returns at a time.
        interval: Seconds between passes when nothing wakes the relay.
        max_attempts: Failed deliveries after which an event is set aside.
        backoff: Seconds before the first retry of a failed event; doubled
            after each further failure. 0 retries on the next pass.
        max_backoff: The longest wait between two retries, in seconds.
    """

    def __init__(
        self,
        store: OutboxStore,
        bus: "EventBus",
        *,
        batch_size: int = 100,
        interval: float = 1.0,
        max_attempts: int = 10,
        backoff: float = 1.0,
        max_backoff: float = 300.0,
    ) -> None:
        if batch_size < 1:
            raise ValueError("batch_size must be at least 1")
        if interval <= 0:
            raise ValueError("interval must be positive")
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        if backoff < 0 or max_backoff < backoff:
            raise ValueError("backoff must be at least 0 and not above max_backoff")
        self.store = store
        self.bus = bus
        self.batch_size = batch_size
        self.interval = interval
        self.max_attempts = max_attempts
        self.backoff = backoff
        self.max_backoff = max_backoff
        self._attempts: dict[UUID, int] = {}
        self._retry_at: dict[UUID, float] = {}

    async def dispatch_pending(self) -> int:
        """
        Delivers the pending events once and returns how many were dispatched.

        Each pending event is tried at most once per call; events whose retry
        is not due yet are skipped. Errors from the store propagate.
        """
        loop = asyncio.get_running_loop()
        dispatched = 0
        handled: set[UUID] = set()  # tried in this call, or waiting for a retry
        seen: set[UUID] = set()
        while True:
            now = loop.time()
            handled.update(i for i, due in self._retry_at.items() if due > now)
            limit = self.batch_size + len(handled)
            events = await self.store.pending(limit)
            seen.update(event.event_id for event in events)
            todo = [event for event in events if event.event_id not in handled]
            delivered: list[UUID] = []
            failed: list[UUID] = []
            for event in todo:
                handled.add(event.event_id)
                if await self.bus.deliver(event):
                    delivered.append(event.event_id)
                    self._forget(event.event_id)
                elif await self._failed_again(event):
                    failed.append(event.event_id)
                    self._forget(event.event_id)
            if delivered:
                await self.store.mark_dispatched(delivered)
                dispatched += len(delivered)
            if failed:
                await self.store.mark_failed(failed)
            if not todo or len(events) < limit:
                # Everything pending was read: drop what other relays finished.
                for event_id in set(self._retry_at) - seen:
                    self._forget(event_id)
                return dispatched

    def next_retry_in(self) -> float | None:
        """Seconds until the earliest retry is due (0 if overdue); None if none waits."""
        if not self._retry_at:
            return None
        return max(0.0, min(self._retry_at.values()) - asyncio.get_running_loop().time())

    async def _failed_again(self, event: BaseEvent) -> bool:
        """Counts a failed delivery; True when the event is to be set aside."""
        if isinstance(self.store, OutboxFailureCounter):
            attempts = await self.store.record_failure(event.event_id)
        else:
            attempts = self._attempts.get(event.event_id, 0) + 1
            self._attempts[event.event_id] = attempts
        if attempts >= self.max_attempts:
            logger.error(
                f"Event {type(event).__name__} {event.event_id} failed {attempts} times; "
                "set aside with mark_failed"
            )
            return True
        delay = min(self.backoff * 2 ** (attempts - 1), self.max_backoff)
        self._retry_at[event.event_id] = asyncio.get_running_loop().time() + delay
        return False

    def _forget(self, event_id: UUID) -> None:
        self._attempts.pop(event_id, None)
        self._retry_at.pop(event_id, None)

    async def run(self) -> None:
        """
        Delivers pending events until cancelled.

        An error from the store is logged and the pass is retried after
        `interval`.
        """
        while True:
            try:
                await self.dispatch_pending()
            except Exception:
                logger.error("Error while dispatching outbox events", exc_info=True)
            retry_in = self.next_retry_in()
            await self.bus.wait_for_outbox(self.interval if retry_in is None else min(self.interval, retry_in))
