import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import AsyncIterator

import pytest

from pyline import (
    BaseEvent,
    Command,
    CommandHandler,
    EventBus,
    EventHandler,
    HandlerMediator,
    NoActiveUnitOfWorkError,
    Query,
    QueryHandler,
    UnitOfWork,
)


@dataclass
class FakeSession:
    """Stands in for a database session: records what happened to it."""
    number: int
    added: list[str] = field(default_factory=list)
    outcome: str = "open"


class FakeDatabase:
    def __init__(self) -> None:
        self.sessions: list[FakeSession] = []

    @asynccontextmanager
    async def begin(self) -> AsyncIterator[FakeSession]:
        session = FakeSession(number=len(self.sessions) + 1)
        self.sessions.append(session)
        try:
            yield session
        except BaseException:
            session.outcome = "rolled back"
            raise
        else:
            session.outcome = "committed"


class UserRepository:
    """A repository created once; reads the session of the running unit of work."""

    def __init__(self, uow: UnitOfWork[FakeSession]) -> None:
        self.uow = uow

    async def add(self, name: str) -> None:
        self.uow.current.added.append(name)

    async def session_number(self) -> int:
        return self.uow.current.number


@dataclass
class CreateUser(Command):
    name: str


@dataclass
class CreateTwoUsers(Command):
    first: str
    second: str


@dataclass
class FailingCreateUser(Command):
    name: str


@dataclass
class CurrentSessionNumber(Query[int]):
    pass


@pytest.fixture
def db() -> FakeDatabase:
    return FakeDatabase()


@pytest.fixture
def uow(db: FakeDatabase) -> UnitOfWork[FakeSession]:
    return UnitOfWork(db.begin)


@pytest.fixture
def mediator(uow: UnitOfWork[FakeSession]) -> HandlerMediator:
    mediator = HandlerMediator(middlewares=[uow])
    users = UserRepository(uow)

    class CreateUserHandler(CommandHandler[CreateUser]):
        def __init__(self, users: UserRepository) -> None:
            self.users = users

        async def handle(self, command: CreateUser) -> None:
            await self.users.add(command.name)

    class CreateTwoUsersHandler(CommandHandler[CreateTwoUsers]):
        async def handle(self, command: CreateTwoUsers) -> None:
            await mediator.send(CreateUser(command.first))
            await mediator.send(CreateUser(command.second))

    class FailingCreateUserHandler(CommandHandler[FailingCreateUser]):
        async def handle(self, command: FailingCreateUser) -> None:
            await users.add(command.name)
            raise ValueError("boom")

    class CurrentSessionNumberHandler(QueryHandler[CurrentSessionNumber, int]):
        async def handle(self, query: CurrentSessionNumber) -> int:
            return await users.session_number()

    mediator.register_handler(CreateUser, CreateUserHandler(users))
    mediator.register_handler(CreateTwoUsers, CreateTwoUsersHandler())
    mediator.register_handler(FailingCreateUser, FailingCreateUserHandler())
    mediator.register_handler(CurrentSessionNumber, CurrentSessionNumberHandler())
    return mediator


@pytest.mark.asyncio
async def test_repository_reads_session_and_success_commits(mediator: HandlerMediator, db: FakeDatabase):
    await mediator.send(CreateUser("alp"))

    assert len(db.sessions) == 1
    assert db.sessions[0].added == ["alp"]
    assert db.sessions[0].outcome == "committed"


@pytest.mark.asyncio
async def test_handler_error_rolls_back_and_propagates(mediator: HandlerMediator, db: FakeDatabase):
    with pytest.raises(ValueError, match="boom"):
        await mediator.send(FailingCreateUser("alp"))

    assert db.sessions[0].added == ["alp"]
    assert db.sessions[0].outcome == "rolled back"


@pytest.mark.asyncio
async def test_each_send_gets_its_own_unit_of_work(mediator: HandlerMediator, db: FakeDatabase):
    await mediator.send(CreateUser("a"))
    await mediator.send(CreateUser("b"))

    assert [s.added for s in db.sessions] == [["a"], ["b"]]


@pytest.mark.asyncio
async def test_queries_run_in_a_unit_of_work_too(mediator: HandlerMediator, db: FakeDatabase):
    assert await mediator.send(CurrentSessionNumber()) == 1
    assert db.sessions[0].outcome == "committed"


@pytest.mark.asyncio
async def test_nested_send_joins_the_outer_unit_of_work(mediator: HandlerMediator, db: FakeDatabase):
    await mediator.send(CreateTwoUsers("a", "b"))

    assert len(db.sessions) == 1
    assert db.sessions[0].added == ["a", "b"]
    assert db.sessions[0].outcome == "committed"


@pytest.mark.asyncio
async def test_concurrent_sends_are_isolated(mediator: HandlerMediator, db: FakeDatabase):
    numbers = await asyncio.gather(*(mediator.send(CurrentSessionNumber()) for _ in range(5)))

    assert sorted(numbers) == [1, 2, 3, 4, 5]
    assert len(db.sessions) == 5


@pytest.mark.asyncio
async def test_current_outside_send_raises(uow: UnitOfWork[FakeSession]):
    assert uow.active is False
    with pytest.raises(NoActiveUnitOfWorkError):
        uow.current


def test_current_without_event_loop_raises(uow: UnitOfWork[FakeSession]):
    with pytest.raises(NoActiveUnitOfWorkError):
        uow.current


@pytest.mark.asyncio
async def test_other_tasks_cannot_use_the_unit_of_work(db: FakeDatabase, uow: UnitOfWork[FakeSession]):
    """EventBus handlers and gather children run in other tasks: no session for them."""
    mediator = HandlerMediator(middlewares=[uow])
    bus = EventBus()
    seen: list[object] = []

    @dataclass(frozen=True, kw_only=True)
    class UserCreated(BaseEvent):
        pass

    class AuditHandler(EventHandler[UserCreated]):
        async def handle(self, event: UserCreated) -> None:
            try:
                seen.append(uow.current)
            except NoActiveUnitOfWorkError as error:
                seen.append(error)

    async def child() -> bool:
        return uow.active

    def in_thread() -> bool:
        return uow.active

    class Handler(CommandHandler[CreateUser]):
        async def handle(self, command: CreateUser) -> None:
            bus.publish(UserCreated())
            await asyncio.sleep(0)  # let the event handler run while the unit is open
            assert uow.active
            assert await asyncio.gather(child()) == [False]
            assert await asyncio.to_thread(in_thread) is False

    bus.subscribe(UserCreated, AuditHandler())
    mediator.register_handler(CreateUser, Handler())
    await mediator.send(CreateUser("alp"))
    await bus.shutdown()

    assert len(seen) == 1
    assert isinstance(seen[0], NoActiveUnitOfWorkError)


@pytest.mark.asyncio
async def test_value_is_not_readable_after_unit_ends(db: FakeDatabase, uow: UnitOfWork[FakeSession]):
    mediator = HandlerMediator(middlewares=[uow])
    leaked: list[UnitOfWork[FakeSession]] = []

    class Handler(CommandHandler[CreateUser]):
        async def handle(self, command: CreateUser) -> None:
            leaked.append(uow)

    mediator.register_handler(CreateUser, Handler())
    await mediator.send(CreateUser("alp"))

    with pytest.raises(NoActiveUnitOfWorkError):
        leaked[0].current


@pytest.mark.asyncio
async def test_two_units_of_work_are_independent():
    first, second = FakeDatabase(), FakeDatabase()
    uow_a, uow_b = UnitOfWork(first.begin), UnitOfWork(second.begin)
    mediator = HandlerMediator(middlewares=[uow_a, uow_b])
    seen: list[tuple[int, int]] = []

    class Handler(CommandHandler[CreateUser]):
        async def handle(self, command: CreateUser) -> None:
            seen.append((uow_a.current.number, uow_b.current.number))

    mediator.register_handler(CreateUser, Handler())
    await mediator.send(CreateUser("alp"))

    assert seen == [(1, 1)]
    assert first.sessions[0].outcome == second.sessions[0].outcome == "committed"


# --- after_commit (PY-24) ----------------------------------------------------

@dataclass
class Notify(Command):
    name: str
    fail: bool = False


@dataclass
class NotifyTwice(Command):
    fail_outer: bool = False


def _after_commit_mediator(db: FakeDatabase, uow: UnitOfWork[FakeSession], log: list[str]) -> HandlerMediator:
    mediator = HandlerMediator(middlewares=[uow])

    class NotifyHandler(CommandHandler[Notify]):
        async def handle(self, command: Notify) -> None:
            session = uow.current
            uow.after_commit(lambda: log.append(f"{command.name}: session {session.number} {session.outcome}"))
            if command.fail:
                raise ValueError("boom")

    class NotifyTwiceHandler(CommandHandler[NotifyTwice]):
        async def handle(self, command: NotifyTwice) -> None:
            await mediator.send(Notify("inner-1"))
            log.append("between sends")  # the inner callback must not have run yet
            await mediator.send(Notify("inner-2"))
            if command.fail_outer:
                raise ValueError("outer failed")

    mediator.register_handler(Notify, NotifyHandler())
    mediator.register_handler(NotifyTwice, NotifyTwiceHandler())
    return mediator


@pytest.mark.asyncio
async def test_after_commit_runs_after_the_unit_committed(db: FakeDatabase, uow: UnitOfWork[FakeSession]):
    log: list[str] = []
    mediator = _after_commit_mediator(db, uow, log)

    await mediator.send(Notify("alp"))

    assert log == ["alp: session 1 committed"]


@pytest.mark.asyncio
async def test_after_commit_is_dropped_on_rollback(db: FakeDatabase, uow: UnitOfWork[FakeSession]):
    log: list[str] = []
    mediator = _after_commit_mediator(db, uow, log)

    with pytest.raises(ValueError):
        await mediator.send(Notify("alp", fail=True))

    assert log == []
    assert db.sessions[0].outcome == "rolled back"


@pytest.mark.asyncio
async def test_nested_after_commit_waits_for_the_outermost_unit(db: FakeDatabase, uow: UnitOfWork[FakeSession]):
    log: list[str] = []
    mediator = _after_commit_mediator(db, uow, log)

    await mediator.send(NotifyTwice())

    assert log == ["between sends", "inner-1: session 1 committed", "inner-2: session 1 committed"]
    assert len(db.sessions) == 1


@pytest.mark.asyncio
async def test_nested_after_commit_is_dropped_when_outer_rolls_back(db: FakeDatabase, uow: UnitOfWork[FakeSession]):
    log: list[str] = []
    mediator = _after_commit_mediator(db, uow, log)

    with pytest.raises(ValueError, match="outer failed"):
        await mediator.send(NotifyTwice(fail_outer=True))

    assert log == ["between sends"]


@pytest.mark.asyncio
async def test_after_commit_is_dropped_when_commit_fails(uow: UnitOfWork[FakeSession]):
    @asynccontextmanager
    async def failing_commit() -> AsyncIterator[FakeSession]:
        yield FakeSession(number=1)
        raise RuntimeError("commit failed")

    failing = UnitOfWork(failing_commit)
    mediator = HandlerMediator(middlewares=[failing])
    log: list[str] = []

    class Handler(CommandHandler[CreateUser]):
        async def handle(self, command: CreateUser) -> None:
            failing.after_commit(lambda: log.append("ran"))

    mediator.register_handler(CreateUser, Handler())
    with pytest.raises(RuntimeError, match="commit failed"):
        await mediator.send(CreateUser("alp"))

    assert log == []


@pytest.mark.asyncio
async def test_after_commit_skipped_when_begin_swallows_the_error():
    @asynccontextmanager
    async def swallowing() -> AsyncIterator[FakeSession]:
        try:
            yield FakeSession(number=1)
        except ValueError:
            pass  # rolled back and suppressed: nothing was committed

    uow = UnitOfWork(swallowing)
    mediator = HandlerMediator(middlewares=[uow])
    log: list[str] = []

    class Handler(QueryHandler[CurrentSessionNumber, int]):
        async def handle(self, query: CurrentSessionNumber) -> int:
            uow.after_commit(lambda: log.append("ran"))
            raise ValueError("boom")

    mediator.register_handler(CurrentSessionNumber, Handler())

    assert await mediator.send(CurrentSessionNumber()) is None
    assert log == []


@pytest.mark.asyncio
async def test_async_after_commit_is_awaited_in_order_and_errors_are_logged(
    db: FakeDatabase, uow: UnitOfWork[FakeSession], caplog: pytest.LogCaptureFixture
):
    mediator = HandlerMediator(middlewares=[uow])
    log: list[str] = []

    async def first() -> None:
        await asyncio.sleep(0)
        log.append("first")

    def broken() -> None:
        raise RuntimeError("callback failed")

    def last() -> None:
        log.append("last")
        with pytest.raises(NoActiveUnitOfWorkError):
            uow.current  # the unit has ended

    class Handler(QueryHandler[CurrentSessionNumber, int]):
        async def handle(self, query: CurrentSessionNumber) -> int:
            uow.after_commit(first)
            uow.after_commit(broken)
            uow.after_commit(last)
            return 7

    mediator.register_handler(CurrentSessionNumber, Handler())

    assert await mediator.send(CurrentSessionNumber()) == 7
    assert log == ["first", "last"]
    assert "Error in after_commit callback" in caplog.text
    assert "callback failed" in caplog.text


@pytest.mark.asyncio
async def test_after_commit_outside_a_unit_raises(uow: UnitOfWork[FakeSession]):
    with pytest.raises(NoActiveUnitOfWorkError, match="after_commit"):
        uow.after_commit(lambda: None)


@pytest.mark.asyncio
async def test_after_commit_from_another_task_raises(db: FakeDatabase, uow: UnitOfWork[FakeSession]):
    mediator = HandlerMediator(middlewares=[uow])
    errors: list[BaseException] = []

    async def child() -> None:
        try:
            uow.after_commit(lambda: None)
        except NoActiveUnitOfWorkError as error:
            errors.append(error)

    class Handler(CommandHandler[CreateUser]):
        async def handle(self, command: CreateUser) -> None:
            await asyncio.gather(child())

    mediator.register_handler(CreateUser, Handler())
    await mediator.send(CreateUser("alp"))

    assert len(errors) == 1


def test_after_commit_is_exported() -> None:
    import pyline

    assert "AfterCommit" in pyline.__all__
    assert pyline.AfterCommit is not None


# --- UnitOfWork with events (PY-32, PY-33) -----------------------------------

@dataclass(frozen=True, kw_only=True)
class UserRegistered(BaseEvent):
    name: str


class Recorder(EventHandler[UserRegistered]):
    def __init__(self) -> None:
        self.names: list[str] = []

    async def handle(self, event: UserRegistered) -> None:
        self.names.append(event.name)


def _publishing_mediator(uow: UnitOfWork[FakeSession], bus: EventBus) -> HandlerMediator:
    mediator = HandlerMediator(middlewares=[uow])

    class Handler(CommandHandler[Notify]):
        async def handle(self, command: Notify) -> None:
            bus.publish(UserRegistered(name=command.name))
            await asyncio.sleep(0)  # a handler run now would already have recorded the event
            if command.fail:
                raise ValueError("boom")

    class Twice(CommandHandler[NotifyTwice]):
        async def handle(self, command: NotifyTwice) -> None:
            await mediator.send(Notify("inner"))
            await asyncio.sleep(0)
            if command.fail_outer:
                raise ValueError("outer failed")

    mediator.register_handler(Notify, Handler())
    mediator.register_handler(NotifyTwice, Twice())
    return mediator


@pytest.mark.asyncio
async def test_event_published_in_a_unit_waits_for_commit(db: FakeDatabase, uow: UnitOfWork[FakeSession]):
    recorder = Recorder()
    bus = EventBus(unit_of_work=uow)
    bus.subscribe(UserRegistered, recorder)
    mediator = _publishing_mediator(uow, bus)
    committed_before_dispatch: list[str] = []

    original = bus._dispatch

    def dispatch(event: BaseEvent) -> None:
        committed_before_dispatch.append(db.sessions[0].outcome)
        original(event)

    bus._dispatch = dispatch  # type: ignore[method-assign]
    await mediator.send(Notify("alp"))
    await bus.wait_for_completion()

    assert recorder.names == ["alp"]
    assert committed_before_dispatch == ["committed"]


@pytest.mark.asyncio
async def test_event_published_in_a_unit_is_dropped_on_rollback(db: FakeDatabase, uow: UnitOfWork[FakeSession]):
    recorder = Recorder()
    bus = EventBus(unit_of_work=uow)
    bus.subscribe(UserRegistered, recorder)
    mediator = _publishing_mediator(uow, bus)

    with pytest.raises(ValueError):
        await mediator.send(Notify("alp", fail=True))
    await bus.wait_for_completion()

    assert recorder.names == []


@pytest.mark.asyncio
async def test_event_from_nested_send_waits_for_outermost_unit(db: FakeDatabase, uow: UnitOfWork[FakeSession]):
    recorder = Recorder()
    bus = EventBus(unit_of_work=uow)
    bus.subscribe(UserRegistered, recorder)
    mediator = _publishing_mediator(uow, bus)

    with pytest.raises(ValueError, match="outer failed"):
        await mediator.send(NotifyTwice(fail_outer=True))
    await bus.wait_for_completion()
    assert recorder.names == []

    await mediator.send(NotifyTwice())
    await bus.wait_for_completion()
    assert recorder.names == ["inner"]


@pytest.mark.asyncio
async def test_event_published_outside_a_unit_is_dispatched_at_once(uow: UnitOfWork[FakeSession]):
    recorder = Recorder()
    bus = EventBus(unit_of_work=uow)
    bus.subscribe(UserRegistered, recorder)

    bus.publish(UserRegistered(name="alp"))
    await bus.wait_for_completion()

    assert recorder.names == ["alp"]


@pytest.mark.asyncio
async def test_bus_without_unit_of_work_dispatches_during_the_handler(db: FakeDatabase, uow: UnitOfWork[FakeSession]):
    recorder = Recorder()
    bus = EventBus()  # not tied to the unit of work: the old behaviour
    bus.subscribe(UserRegistered, recorder)
    mediator = _publishing_mediator(uow, bus)

    with pytest.raises(ValueError):
        await mediator.send(Notify("alp", fail=True))
    await bus.wait_for_completion()

    assert recorder.names == ["alp"]  # handled although the unit rolled back


@pytest.mark.asyncio
async def test_deferred_event_dropped_if_bus_closed_before_commit(db: FakeDatabase, uow: UnitOfWork[FakeSession], caplog: pytest.LogCaptureFixture):
    recorder = Recorder()
    bus = EventBus(unit_of_work=uow)
    bus.subscribe(UserRegistered, recorder)
    mediator = HandlerMediator(middlewares=[uow])

    class Handler(CommandHandler[CreateUser]):
        async def handle(self, command: CreateUser) -> None:
            bus.publish(UserRegistered(name=command.name))
            await bus.shutdown()

    mediator.register_handler(CreateUser, Handler())
    await mediator.send(CreateUser("alp"))

    assert recorder.names == []
    assert "Event UserRegistered ignored" in caplog.text


@pytest.mark.asyncio
async def test_unit_of_work_as_event_middleware_gives_each_handler_its_own_unit(db: FakeDatabase, uow: UnitOfWork[FakeSession]):
    bus = EventBus(middlewares=[uow])
    users = UserRepository(uow)
    numbers: list[int] = []

    class WritesUser(EventHandler[UserRegistered]):
        async def handle(self, event: UserRegistered) -> None:
            await users.add(event.name)
            numbers.append(await users.session_number())

    class Fails(EventHandler[UserRegistered]):
        async def handle(self, event: UserRegistered) -> None:
            await users.add("never")
            raise RuntimeError("handler failed")

    bus.subscribe(UserRegistered, WritesUser())
    bus.subscribe(UserRegistered, Fails())
    bus.publish(UserRegistered(name="alp"))
    await bus.wait_for_completion()

    assert sorted(s.outcome for s in db.sessions) == ["committed", "rolled back"]
    committed = next(s for s in db.sessions if s.outcome == "committed")
    assert committed.added == ["alp"] and committed.number in numbers
