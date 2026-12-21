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
