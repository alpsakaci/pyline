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
    handlers) on a later pass; after `max_attempts` failed deliveries it is
    set aside with `mark_failed` and logged, so it cannot block the outbox.
    Attempts are counted by this relay, in memory: a restart starts over. `run` wakes up as soon as a unit of work that
    wrote to the outbox commits, and every `interval` seconds otherwise, which
    also picks up events left by a crashed process.

    Delivery is at least once: handlers must tolerate seeing an event twice.

    Args:
        store: The store events are read from.
        bus: The bus whose handlers receive them. It should be the bus that
            writes to `store`, so `run` is woken by its commits.
        batch_size: How many events `pending` returns at a time.
        interval: Seconds between passes when nothing wakes the relay.
        max_attempts: Failed deliveries after which an event is set aside.
    """

    def __init__(
        self,
        store: OutboxStore,
        bus: "EventBus",
        *,
        batch_size: int = 100,
        interval: float = 1.0,
        max_attempts: int = 10,
    ) -> None:
        if batch_size < 1:
            raise ValueError("batch_size must be at least 1")
        if interval <= 0:
            raise ValueError("interval must be positive")
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        self.store = store
        self.bus = bus
        self.batch_size = batch_size
        self.interval = interval
        self.max_attempts = max_attempts
        self._attempts: dict[UUID, int] = {}

    async def dispatch_pending(self) -> int:
        """
        Delivers the pending events once and returns how many were dispatched.

        Reads batches until the store has no full batch left or a batch
        leaves an event pending (it failed and is retried on the next pass;
        after `max_attempts` it is set aside instead). Errors from the store
        propagate.
        """
        dispatched = 0
        while True:
            events = await self.store.pending(self.batch_size)
            delivered: list[UUID] = []
            failed: list[UUID] = []
            for event in events:
                if await self.bus.deliver(event):
                    delivered.append(event.event_id)
                    self._attempts.pop(event.event_id, None)
                elif self._failed_again(event):
                    failed.append(event.event_id)
            if delivered:
                await self.store.mark_dispatched(delivered)
                dispatched += len(delivered)
            if failed:
                await self.store.mark_failed(failed)
                for event_id in failed:
                    del self._attempts[event_id]
            still_pending = len(events) - len(delivered) - len(failed)
            if still_pending or len(events) < self.batch_size:
                return dispatched

    def _failed_again(self, event: BaseEvent) -> bool:
        """Counts a failed delivery; True when the event is to be set aside."""
        attempts = self._attempts.get(event.event_id, 0) + 1
        self._attempts[event.event_id] = attempts
        if attempts < self.max_attempts:
            return False
        logger.error(
            f"Event {type(event).__name__} {event.event_id} failed {attempts} times; "
            "set aside with mark_failed"
        )
        return True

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
