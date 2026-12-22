import asyncio
import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import AsyncIterator, Sequence
from uuid import UUID

import pytest

import pyline
from pyline import (
    BaseEvent,
    Command,
    CommandHandler,
    EventBus,
    EventCallNext,
    EventHandler,
    HandlerMediator,
    InMemoryOutboxStore,
    NoActiveUnitOfWorkError,
    OutboxFailureCounter,
    OutboxRelay,
    OutboxStore,
    UnitOfWork,
)


# --- A transactional fake database and outbox store -------------------------

@dataclass
class Transaction:
    rows: list[str] = field(default_factory=list)
    events: list[BaseEvent] = field(default_factory=list)
    outcome: str = "open"


class Database:
    def __init__(self) -> None:
        self.transactions: list[Transaction] = []
        self.dispatched: set[UUID] = set()
        self.failed: set[UUID] = set()

    @asynccontextmanager
    async def begin(self) -> AsyncIterator[Transaction]:
        transaction = Transaction()
        self.transactions.append(transaction)
        try:
            yield transaction
        except BaseException:
            transaction.outcome = "rolled back"
            raise
        transaction.outcome = "committed"

    @property
    def committed_rows(self) -> list[str]:
        return [r for t in self.transactions if t.outcome == "committed" for r in t.rows]


class TransactionalStore:
    """Writes events with the unit's transaction; only committed ones are pending."""

    def __init__(self, db: Database, uow: UnitOfWork[Transaction]) -> None:
        self.db, self.uow = db, uow
        self.fail_add = False

    async def add(self, event: BaseEvent) -> None:
        if self.fail_add:
            raise ConnectionError("outbox write failed")
        self.uow.current.events.append(event)

    async def pending(self, limit: int) -> Sequence[BaseEvent]:
        events = [
            e for t in self.db.transactions if t.outcome == "committed"
            for e in t.events if e.event_id not in self.db.dispatched | self.db.failed
        ]
        return events[:limit]

    async def mark_dispatched(self, event_ids: Sequence[UUID]) -> None:
        self.db.dispatched.update(event_ids)

    async def mark_failed(self, event_ids: Sequence[UUID]) -> None:
        self.db.failed.update(event_ids)


@dataclass(frozen=True, kw_only=True)
class UserRegistered(BaseEvent):
    name: str


class Recorder(EventHandler[UserRegistered]):
    def __init__(self, fail_times: int = 0) -> None:
        self.names: list[str] = []
        self.fail_times = fail_times

    async def handle(self, event: UserRegistered) -> None:
        if self.fail_times:
            self.fail_times -= 1
            raise RuntimeError("handler failed")
        self.names.append(event.name)


@dataclass
class Register(Command):
    names: list[str]
    fail: bool = False


@dataclass
class App:
    db: Database
    uow: UnitOfWork[Transaction]
    store: TransactionalStore
    bus: EventBus
    mediator: HandlerMediator
    recorder: Recorder


@pytest.fixture
def app() -> App:
    db = Database()
    uow = UnitOfWork(db.begin)
    store = TransactionalStore(db, uow)
    bus = EventBus(unit_of_work=uow, outbox=store)
    recorder = Recorder()
    bus.subscribe(UserRegistered, recorder)
    mediator = HandlerMediator(middlewares=[uow])

    class RegisterHandler(CommandHandler[Register]):
        async def handle(self, command: Register) -> None:
            for name in command.names:
                uow.current.rows.append(name)
                bus.publish(UserRegistered(name=name))
            if command.fail:
                raise ValueError("registration failed")

    mediator.register_handler(Register, RegisterHandler())
    return App(db, uow, store, bus, mediator, recorder)


# --- UnitOfWork.before_commit -----------------------------------------------

@pytest.mark.asyncio
async def test_before_commit_runs_inside_the_transaction_in_order() -> None:
    db = Database()
    uow = UnitOfWork(db.begin)
    mediator = HandlerMediator(middlewares=[uow])
    log: list[str] = []

    async def async_step() -> None:
        uow.current.rows.append("async")  # current is still readable
        uow.before_commit(lambda: log.append("added by a callback"))

    @dataclass
    class Work(Command):
        pass

    class WorkHandler(CommandHandler[Work]):
        async def handle(self, command: Work) -> None:
            uow.before_commit(lambda: log.append(f"sync, {uow.current.outcome}"))
            uow.before_commit(async_step)
            uow.after_commit(lambda: log.append(f"after, {db.transactions[0].outcome}"))
            log.append("handler")

    mediator.register_handler(Work, WorkHandler())
    await mediator.send(Work())

    assert log == ["handler", "sync, open", "added by a callback", "after, committed"]
    assert db.committed_rows == ["async"]


@pytest.mark.asyncio
async def test_before_commit_error_rolls_back_and_skips_the_rest() -> None:
    db = Database()
    uow = UnitOfWork(db.begin)
    mediator = HandlerMediator(middlewares=[uow])
    log: list[str] = []

    def broken() -> None:
        raise ConnectionError("cannot write")

    @dataclass
    class Work(Command):
        pass

    class WorkHandler(CommandHandler[Work]):
        async def handle(self, command: Work) -> None:
            uow.before_commit(broken)
            uow.before_commit(lambda: log.append("skipped"))
            uow.after_commit(lambda: log.append("skipped too"))

    mediator.register_handler(Work, WorkHandler())
    with pytest.raises(ConnectionError, match="cannot write"):
        await mediator.send(Work())

    assert log == []
    assert db.transactions[0].outcome == "rolled back"


@pytest.mark.asyncio
async def test_before_commit_waits_for_outermost_unit_and_skips_on_handler_error() -> None:
    db = Database()
    uow = UnitOfWork(db.begin)
    mediator = HandlerMediator(middlewares=[uow])
    log: list[str] = []

    @dataclass
    class Inner(Command):
        pass

    @dataclass
    class Outer(Command):
        fail: bool = False

    class InnerHandler(CommandHandler[Inner]):
        async def handle(self, command: Inner) -> None:
            uow.before_commit(lambda: log.append("before"))

    class OuterHandler(CommandHandler[Outer]):
        async def handle(self, command: Outer) -> None:
            await mediator.send(Inner())
            log.append("outer continues")
            if command.fail:
                raise ValueError("outer failed")

    mediator.register_handler(Inner, InnerHandler())
    mediator.register_handler(Outer, OuterHandler())

    await mediator.send(Outer())
    assert log == ["outer continues", "before"]

    log.clear()
    with pytest.raises(ValueError):
        await mediator.send(Outer(fail=True))
    assert log == ["outer continues"]


def test_before_commit_outside_a_unit_raises() -> None:
    uow = UnitOfWork(Database().begin)
    with pytest.raises(NoActiveUnitOfWorkError, match="before_commit must be called"):
        uow.before_commit(lambda: None)


# --- Writing to the outbox ----------------------------------------------------

def test_outbox_needs_a_unit_of_work() -> None:
    with pytest.raises(ValueError, match=r"outbox=\.\.\.\) needs unit_of_work"):
        EventBus(outbox=InMemoryOutboxStore())


@pytest.mark.asyncio
async def test_events_are_stored_in_the_transaction_not_dispatched(app: App) -> None:
    await app.mediator.send(Register(["alp", "ada"]))
    await app.bus.wait_for_completion()

    transaction = app.db.transactions[0]
    assert transaction.outcome == "committed"
    assert [e.name for e in transaction.events if isinstance(e, UserRegistered)] == ["alp", "ada"]
    assert app.recorder.names == []  # the relay delivers them


@pytest.mark.asyncio
async def test_rolled_back_unit_stores_no_event(app: App) -> None:
    with pytest.raises(ValueError):
        await app.mediator.send(Register(["alp"], fail=True))

    assert await app.store.pending(10) == []
    assert await OutboxRelay(app.store, app.bus).dispatch_pending() == 0


@pytest.mark.asyncio
async def test_outbox_write_failure_rolls_back_the_data(app: App) -> None:
    app.store.fail_add = True
    with pytest.raises(ConnectionError, match="outbox write failed"):
        await app.mediator.send(Register(["alp"]))

    assert app.db.transactions[0].outcome == "rolled back"
    assert app.db.committed_rows == []


@pytest.mark.asyncio
async def test_event_outside_a_unit_is_dispatched_at_once(app: App) -> None:
    app.bus.publish(UserRegistered(name="direct"))
    await app.bus.wait_for_completion()

    assert app.recorder.names == ["direct"]
    assert app.db.transactions == []


# --- Delivering: EventBus.deliver ---------------------------------------------

@pytest.mark.asyncio
async def test_deliver_waits_for_handlers_through_middlewares() -> None:
    log: list[str] = []

    async def mark(event: BaseEvent, call_next: EventCallNext) -> None:
        log.append("middleware")
        await call_next(event)

    bus = EventBus(middlewares=[mark])
    recorder = Recorder()
    bus.subscribe(UserRegistered, recorder)
    bus.subscribe(UserRegistered, Recorder())

    assert await bus.deliver(UserRegistered(name="alp")) is True
    assert recorder.names == ["alp"]  # done when deliver returns
    assert log == ["middleware", "middleware"]


@pytest.mark.asyncio
async def test_deliver_reports_failure_and_closed_bus(caplog: pytest.LogCaptureFixture) -> None:
    errors: list[Exception] = []
    bus = EventBus(on_error=lambda e, h, err: errors.append(err))
    bus.subscribe(UserRegistered, Recorder(fail_times=1))

    assert await bus.deliver(UserRegistered(name="alp")) is False
    assert [str(e) for e in errors] == ["handler failed"]

    assert await EventBus().deliver(UserRegistered(name="nobody listens")) is True

    await bus.shutdown()
    assert await bus.deliver(UserRegistered(name="late")) is False
    assert "Event UserRegistered not delivered. EventBus is shutting down." in caplog.text


@pytest.mark.asyncio
async def test_each_delivered_handler_gets_its_own_unit() -> None:
    db = Database()
    uow = UnitOfWork(db.begin)
    bus = EventBus(middlewares=[uow])

    class Writes(EventHandler[UserRegistered]):
        async def handle(self, event: UserRegistered) -> None:
            uow.current.rows.append(event.name)

    bus.subscribe(UserRegistered, Writes())
    bus.subscribe(UserRegistered, Writes())
    assert await bus.deliver(UserRegistered(name="alp")) is True

    assert [t.outcome for t in db.transactions] == ["committed", "committed"]


# --- OutboxRelay ----------------------------------------------------------------

@pytest.mark.asyncio
async def test_relay_delivers_and_marks_dispatched(app: App) -> None:
    await app.mediator.send(Register(["alp", "ada"]))
    relay = OutboxRelay(app.store, app.bus)

    assert await relay.dispatch_pending() == 2
    assert app.recorder.names == ["alp", "ada"]
    assert await relay.dispatch_pending() == 0  # nothing delivered twice
    assert app.recorder.names == ["alp", "ada"]


@pytest.mark.asyncio
async def test_relay_reads_batches_until_empty(app: App) -> None:
    for name in "abcde":
        await app.mediator.send(Register([name]))

    assert await OutboxRelay(app.store, app.bus, batch_size=2).dispatch_pending() == 5
    assert app.recorder.names == list("abcde")


@pytest.mark.asyncio
async def test_relay_run_wakes_on_commit(app: App) -> None:
    relay = OutboxRelay(app.store, app.bus, interval=60)  # only the commit can wake it in time
    task = asyncio.create_task(relay.run())
    try:
        await asyncio.sleep(0)
        await app.mediator.send(Register(["alp"]))
        for _ in range(100):
            if app.recorder.names:
                break
            await asyncio.sleep(0.01)
        assert app.recorder.names == ["alp"]
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


@pytest.mark.asyncio
async def test_relay_run_logs_store_errors_and_keeps_going(caplog: pytest.LogCaptureFixture) -> None:
    calls = 0

    class FlakyStore(InMemoryOutboxStore):
        async def pending(self, limit: int) -> Sequence[BaseEvent]:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise ConnectionError("database down")
            return await super().pending(limit)

    store = FlakyStore()
    await store.add(UserRegistered(name="alp"))
    bus = EventBus()
    recorder = Recorder()
    bus.subscribe(UserRegistered, recorder)

    task = asyncio.create_task(OutboxRelay(store, bus, interval=0.01).run())
    try:
        for _ in range(100):
            if recorder.names:
                break
            await asyncio.sleep(0.01)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    assert recorder.names == ["alp"]
    assert "Error while dispatching outbox events" in caplog.text


@pytest.mark.asyncio
async def test_failed_event_is_retried_and_does_not_hold_up_the_others(app: App) -> None:
    app.recorder.fail_times = 1
    await app.mediator.send(Register(["alp", "ada"]))
    relay = OutboxRelay(app.store, app.bus, batch_size=1, backoff=0)

    assert await relay.dispatch_pending() == 1  # "alp" failed once; "ada" still delivered
    assert app.recorder.names == ["ada"]
    assert await relay.dispatch_pending() == 1  # retried on the next pass
    assert app.recorder.names == ["ada", "alp"]


@pytest.mark.asyncio
async def test_each_event_is_tried_once_per_pass(app: App) -> None:
    app.recorder.fail_times = 1_000
    await app.mediator.send(Register(["a", "b", "c"]))
    relay = OutboxRelay(app.store, app.bus, batch_size=1, backoff=0)

    assert await relay.dispatch_pending() == 0
    assert relay._attempts == {e.event_id: 1 for e in app.db.transactions[0].events}


@pytest.mark.asyncio
async def test_event_that_keeps_failing_is_set_aside(app: App, caplog: pytest.LogCaptureFixture) -> None:
    app.recorder.fail_times = 1_000  # every delivery fails
    await app.mediator.send(Register(["poison"]))
    relay = OutboxRelay(app.store, app.bus, max_attempts=3, backoff=0)

    for _ in range(2):
        assert await relay.dispatch_pending() == 0
        assert app.db.failed == set()  # still pending

    assert await relay.dispatch_pending() == 0
    poison = app.db.transactions[0].events[0]
    assert app.db.failed == {poison.event_id}
    assert await app.store.pending(10) == []
    assert relay._attempts == {} and relay._retry_at == {}
    assert f"Event UserRegistered {poison.event_id} failed 3 times; set aside with mark_failed" in caplog.text

    app.recorder.fail_times = 0
    await app.mediator.send(Register(["next"]))
    assert await relay.dispatch_pending() == 1  # the outbox moves on
    assert app.recorder.names == ["next"]


@pytest.mark.asyncio
async def test_full_batch_of_failing_events_does_not_block(app: App) -> None:
    app.recorder.fail_times = 2  # "a" and "b" fail once each
    await app.mediator.send(Register(["a", "b"]))
    await app.mediator.send(Register(["c"]))
    relay = OutboxRelay(app.store, app.bus, batch_size=2, backoff=0)

    assert await relay.dispatch_pending() == 1  # a, b failed; c still read and delivered
    assert app.recorder.names == ["c"]
    assert await relay.dispatch_pending() == 2
    assert app.recorder.names == ["c", "a", "b"]


@pytest.mark.asyncio
async def test_success_after_a_failure_resets_the_count(app: App) -> None:
    app.recorder.fail_times = 1
    await app.mediator.send(Register(["alp"]))
    relay = OutboxRelay(app.store, app.bus, max_attempts=2, backoff=0)

    assert await relay.dispatch_pending() == 0
    assert await relay.dispatch_pending() == 1
    assert app.db.failed == set()
    assert relay._attempts == {} and relay._retry_at == {}


@pytest.mark.asyncio
async def test_backoff_doubles_up_to_the_cap(app: App) -> None:
    app.recorder.fail_times = 1_000
    await app.mediator.send(Register(["alp"]))
    relay = OutboxRelay(app.store, app.bus, backoff=0.05, max_backoff=0.1)
    loop = asyncio.get_running_loop()
    waits: list[float] = []

    for _ in range(3):
        start = loop.time()
        await relay.dispatch_pending()
        waits.append(round(max(relay._retry_at.values()) - start, 2))
        assert await relay.dispatch_pending() == 0  # not due: skipped, no new attempt
        await asyncio.sleep(relay.next_retry_in() or 0)

    assert waits == [0.05, 0.1, 0.1]
    assert list(relay._attempts.values()) == [3]


@pytest.mark.asyncio
async def test_next_retry_in() -> None:
    relay = OutboxRelay(InMemoryOutboxStore(), EventBus(), backoff=5)
    assert relay.next_retry_in() is None
    relay._retry_at[UserRegistered(name="x").event_id] = asyncio.get_running_loop().time() - 1
    assert relay.next_retry_in() == 0.0


@pytest.mark.asyncio
async def test_run_wakes_when_a_retry_is_due(app: App) -> None:
    app.recorder.fail_times = 1
    await app.mediator.send(Register(["alp"]))
    relay = OutboxRelay(app.store, app.bus, interval=60, backoff=0.02)
    task = asyncio.create_task(relay.run())
    try:
        for _ in range(100):
            if app.recorder.names:
                break
            await asyncio.sleep(0.01)
        assert app.recorder.names == ["alp"]  # retried long before interval
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


@pytest.mark.asyncio
async def test_store_can_count_failures(app: App) -> None:
    counts: dict[UUID, int] = {}

    class CountingStore(TransactionalStore):
        async def record_failure(self, event_id: UUID) -> int:
            counts[event_id] = counts.get(event_id, 0) + 1
            return counts[event_id]

    store = CountingStore(app.db, app.uow)
    assert isinstance(store, OutboxFailureCounter)
    app.recorder.fail_times = 1_000
    await app.mediator.send(Register(["poison"]))

    await OutboxRelay(store, app.bus, max_attempts=2, backoff=0).dispatch_pending()
    restarted = OutboxRelay(store, app.bus, max_attempts=2, backoff=0)  # memory is gone
    await restarted.dispatch_pending()

    assert list(counts.values()) == [2]
    assert len(app.db.failed) == 1
    assert restarted._attempts == {}


@pytest.mark.asyncio
async def test_relay_forgets_events_finished_elsewhere(app: App) -> None:
    app.recorder.fail_times = 1
    await app.mediator.send(Register(["alp"]))
    relay = OutboxRelay(app.store, app.bus, backoff=0)
    await relay.dispatch_pending()
    assert relay._retry_at

    await OutboxRelay(app.store, app.bus).dispatch_pending()  # another process delivers it
    await relay.dispatch_pending()
    assert relay._retry_at == {} and relay._attempts == {}


@pytest.mark.parametrize(
    "kwargs",
    [{"batch_size": 0}, {"interval": 0}, {"max_attempts": 0}, {"backoff": -1}, {"backoff": 10, "max_backoff": 5}],
)
def test_relay_rejects_bad_settings(kwargs: dict[str, float]) -> None:
    with pytest.raises(ValueError):
        OutboxRelay(InMemoryOutboxStore(), EventBus(), **kwargs)  # type: ignore[arg-type]


# --- EventBus.wait_for_outbox ---------------------------------------------------

@pytest.mark.asyncio
async def test_wait_for_outbox_times_out_then_sees_an_earlier_commit(app: App) -> None:
    assert await app.bus.wait_for_outbox(0.01) is False

    await app.mediator.send(Register(["alp"]))  # commit before anyone waits
    assert await app.bus.wait_for_outbox(0.01) is True
    assert await app.bus.wait_for_outbox(0.01) is False  # consumed


def test_wait_for_outbox_works_on_each_event_loop(app: App) -> None:
    async def round_trip() -> bool:
        await app.mediator.send(Register(["alp"]))
        return await app.bus.wait_for_outbox(1)

    assert asyncio.run(round_trip()) is True
    assert asyncio.run(round_trip()) is True


# --- InMemoryOutboxStore and exports ---------------------------------------------

@pytest.mark.asyncio
async def test_in_memory_store() -> None:
    store: OutboxStore = InMemoryOutboxStore()
    first, second = UserRegistered(name="a"), UserRegistered(name="b")
    await store.add(first)
    await store.add(second)

    assert await store.pending(1) == [first]
    await store.mark_dispatched([first.event_id])
    assert await store.pending(10) == [second]
    await store.mark_failed([second.event_id])
    assert await store.pending(10) == []


def test_outbox_names_are_exported() -> None:
    for name in ("OutboxStore", "OutboxRelay", "InMemoryOutboxStore", "BeforeCommit", "OutboxFailureCounter"):
        assert name in pyline.__all__
