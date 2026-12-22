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
   (`event.event_id` is a natural key).
"""
import asyncio
import logging
from typing import TYPE_CHECKING, Protocol, Sequence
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
    the data. `pending` and `mark_dispatched` are called by `OutboxRelay`,
    outside any unit, so they open their own session or transaction.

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

    async def add(self, event: BaseEvent) -> None:
        self.events.append(event)

    async def pending(self, limit: int) -> Sequence[BaseEvent]:
        return [e for e in self.events if e.event_id not in self.dispatched][:limit]

    async def mark_dispatched(self, event_ids: Sequence[UUID]) -> None:
        self.dispatched.update(event_ids)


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
    handlers) on a later pass. `run` wakes up as soon as a unit of work that
    wrote to the outbox commits, and every `interval` seconds otherwise, which
    also picks up events left by a crashed process.

    Delivery is at least once: handlers must tolerate seeing an event twice.

    Args:
        store: The store events are read from.
        bus: The bus whose handlers receive them. It should be the bus that
            writes to `store`, so `run` is woken by its commits.
        batch_size: How many events `pending` returns at a time.
        interval: Seconds between passes when nothing wakes the relay.
    """

    def __init__(
        self,
        store: OutboxStore,
        bus: "EventBus",
        *,
        batch_size: int = 100,
        interval: float = 1.0,
    ) -> None:
        if batch_size < 1:
            raise ValueError("batch_size must be at least 1")
        if interval <= 0:
            raise ValueError("interval must be positive")
        self.store = store
        self.bus = bus
        self.batch_size = batch_size
        self.interval = interval

    async def dispatch_pending(self) -> int:
        """
        Delivers the pending events once and returns how many were dispatched.

        Reads batches until the store has no full batch left or an event of
        the batch failed (it is retried on the next pass). Errors from the
        store propagate.
        """
        dispatched = 0
        while True:
            events = await self.store.pending(self.batch_size)
            delivered = [event.event_id for event in events if await self.bus.deliver(event)]
            if delivered:
                await self.store.mark_dispatched(delivered)
                dispatched += len(delivered)
            if len(delivered) < len(events) or len(events) < self.batch_size:
                return dispatched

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
            await self.bus.wait_for_outbox(self.interval)
