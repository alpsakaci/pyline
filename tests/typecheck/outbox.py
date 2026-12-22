from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from uuid import UUID

from pyline import BaseEvent, EventBus, InMemoryOutboxStore, OutboxRelay, OutboxStore, UnitOfWork


class DocumentStore:
    """Any backend fits: only the three methods matter."""

    async def add(self, event: BaseEvent) -> None: ...
    async def pending(self, limit: int) -> Sequence[BaseEvent]:
        return []
    async def mark_dispatched(self, event_ids: Sequence[UUID]) -> None: ...
    async def mark_failed(self, event_ids: Sequence[UUID]) -> None: ...


class SyncStore:
    def add(self, event: BaseEvent) -> None: ...
    async def pending(self, limit: int) -> Sequence[BaseEvent]:
        return []
    async def mark_dispatched(self, event_ids: Sequence[UUID]) -> None: ...
    async def mark_failed(self, event_ids: Sequence[UUID]) -> None: ...


@asynccontextmanager
async def begin() -> AsyncIterator[object]:
    yield object()


uow = UnitOfWork(begin)
store: OutboxStore = DocumentStore()
in_memory: OutboxStore = InMemoryOutboxStore()
bus = EventBus(unit_of_work=uow, outbox=store)
relay = OutboxRelay(store, bus, batch_size=50, interval=0.5, max_attempts=3)
uow.before_commit(lambda: None)
EventBus(unit_of_work=uow, outbox=SyncStore())  # E: arg-type
