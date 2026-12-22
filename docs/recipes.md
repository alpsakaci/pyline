# Integration Recipe: FastAPI and SQLAlchemy

This recipe wires PyLine into a web application: a command bus and a query bus, a unit of work per message over SQLAlchemy's async session, an event bus with error reporting, and FastAPI endpoints that only send messages. The parts below form one module; split them into files as your project grows.

Install the web and database pieces next to PyLine (`aiosqlite` instead of `asyncpg` works for a quick local try):

```bash
pip install pyline-core fastapi "sqlalchemy[asyncio]" asyncpg
```

!!! note "Tested in CI"
    These examples need FastAPI, SQLAlchemy and a database, so the documentation tests skip them; a separate CI job (`tests/test_recipe.py`) takes the code blocks of this page, checks them with `mypy --strict` and runs them end to end on SQLite: create, read, 404, a duplicate rolled back with no event, event handlers reading committed data, the outbox with a failing handler retried and an event that keeps failing set aside, two relays delivering each event once, and the lease of a stopped relay running out.

## The Database

<!-- docs-test: skip (needs SQLAlchemy) -->
```python
import uuid

from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class UserRow(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(unique=True)
```

## Messages, Repository and Handlers

Commands return nothing, so the API layer generates the new user's id and passes it in: the client gets the id without a query. The repository reads the session of the running unit of work; handlers never see it.

<!-- docs-test: skip (needs SQLAlchemy) -->
```python
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from pyline import BaseEvent, Command, CommandHandler, EventBus, Query, QueryHandler, UnitOfWork


@dataclass
class RegisterUser(Command):
    user_id: uuid.UUID
    name: str


@dataclass
class UserDto:
    id: uuid.UUID
    name: str


@dataclass
class GetUser(Query[UserDto | None]):
    user_id: uuid.UUID


@dataclass(frozen=True, kw_only=True)
class UserRegistered(BaseEvent):
    user_id: uuid.UUID


class UserRepository:
    def __init__(self, uow: UnitOfWork[AsyncSession]) -> None:
        self.uow = uow

    async def add(self, user_id: uuid.UUID, name: str) -> None:
        self.uow.current.add(UserRow(id=user_id, name=name))

    async def get(self, user_id: uuid.UUID) -> UserDto | None:
        row = await self.uow.current.get(UserRow, user_id)
        return UserDto(id=row.id, name=row.name) if row else None


class RegisterUserHandler(CommandHandler[RegisterUser]):
    def __init__(self, users: UserRepository, events: EventBus) -> None:
        self.users, self.events = users, events

    async def handle(self, command: RegisterUser) -> None:
        await self.users.add(command.user_id, command.name)
        # The bus holds the event until the unit of work commits (see the
        # composition root), so its handlers can read the new user.
        self.events.publish(UserRegistered(user_id=command.user_id))


class GetUserHandler(QueryHandler[GetUser, UserDto | None]):
    def __init__(self, users: UserRepository) -> None:
        self.users = users

    async def handle(self, query: GetUser) -> UserDto | None:
        return await self.users.get(query.user_id)
```

## The Composition Root

Everything is built once, at startup, in one function. Commands and queries get separate mediators, so each bus has its own middleware chain (a query bus could use a read replica, or skip the transaction). The event bus shares the unit of work twice: `unit_of_work=uow` holds events published inside a transaction until it commits, and `middlewares=[uow]` gives each event handler a transaction of its own.

<!-- docs-test: skip (needs SQLAlchemy) -->
```python
import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from pyline import CallNext, EventHandler, HandlerMediator, Message, OutboxRelay

logger = logging.getLogger("app")


async def log_messages(message: Message, call_next: CallNext) -> Any:
    logger.info("handling %s", type(message).__name__)
    return await call_next(message)


def log_event_error(event: BaseEvent, handler: EventHandler[Any], error: Exception) -> None:
    logger.error("event handler %s failed on %s", type(handler).__name__, type(event).__name__)


@dataclass
class Container:
    commands: HandlerMediator
    queries: HandlerMediator
    events: EventBus
    engine: AsyncEngine
    relay: OutboxRelay | None = None  # see Durable Events (Outbox)


def build_container(database_url: str) -> Container:
    engine = create_async_engine(database_url)
    uow = UnitOfWork(async_sessionmaker(engine, expire_on_commit=False).begin)
    events = EventBus(on_error=log_event_error, middlewares=[uow], unit_of_work=uow)
    users = UserRepository(uow)

    commands = HandlerMediator(middlewares=[log_messages, uow])
    commands.add_handler(RegisterUserHandler(users, events))

    queries = HandlerMediator(middlewares=[log_messages, uow])
    queries.add_handler(GetUserHandler(users))

    return Container(commands, queries, events, engine)
```

## FastAPI

The container lives on `app.state` for the life of the process. The lifespan shuts the event bus down before the engine, so background handlers can still reach the database while they finish. Endpoints turn requests into messages and results into responses; they contain no business logic.

<!-- docs-test: skip (needs FastAPI and SQLAlchemy) -->
```python
import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    container = build_container(os.environ["DATABASE_URL"])
    app.state.container = container
    yield
    await container.events.shutdown(timeout=10)
    await container.engine.dispose()


app = FastAPI(lifespan=lifespan)


def get_container(request: Request) -> Container:
    container: Container = request.app.state.container
    return container


ContainerDep = Annotated[Container, Depends(get_container)]


class RegisterUserBody(BaseModel):
    name: str


@app.post("/users", status_code=201)
async def register_user(body: RegisterUserBody, container: ContainerDep) -> dict[str, str]:
    user_id = uuid.uuid4()
    await container.commands.send(RegisterUser(user_id=user_id, name=body.name))
    return {"id": str(user_id)}


@app.get("/users/{user_id}")
async def get_user(user_id: uuid.UUID, container: ContainerDep) -> UserDto:
    user = await container.queries.send(GetUser(user_id))  # UserDto | None
    if user is None:
        raise HTTPException(status_code=404, detail="user not found")
    return user
```

## Durable Events (Outbox)

With the composition root above, events wait in memory for the commit: a crash between the commit and the handlers loses them. To make them durable, store them in an outbox table, in the same transaction as the data. PyLine only calls the store; the table, the serialization and the queries are yours.

<!-- docs-test: skip (needs SQLAlchemy) -->
```python
import dataclasses
import json
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import JSON, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from pyline import OutboxRelay


class OutboxRow(Base):
    __tablename__ = "outbox"

    position: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)  # delivery order
    event_id: Mapped[uuid.UUID] = mapped_column(unique=True)
    event_type: Mapped[str]
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    dispatched_at: Mapped[datetime | None] = mapped_column(default=None, index=True)
    failed_at: Mapped[datetime | None] = mapped_column(default=None)  # set aside after max_attempts
    attempts: Mapped[int] = mapped_column(default=0)  # failed deliveries, kept across restarts
    claimed_until: Mapped[datetime | None] = mapped_column(default=None)  # lease of the relay delivering it


EVENT_TYPES: dict[str, type[BaseEvent]] = {
    cls.__name__: cls for cls in (UserRegistered,)  # every event that goes through the outbox
}


UUID_FIELDS = {"event_id", "user_id"}  # stored as text, read back as UUIDs


def to_payload(event: BaseEvent) -> dict[str, Any]:
    payload: dict[str, Any] = json.loads(json.dumps(dataclasses.asdict(event), default=str))
    return payload


def from_row(row: OutboxRow) -> BaseEvent:
    data: dict[str, Any] = {k: uuid.UUID(v) if k in UUID_FIELDS else v for k, v in row.payload.items()}
    data["occurred_on"] = datetime.fromisoformat(data["occurred_on"])
    return EVENT_TYPES[row.event_type](**data)


class SqlOutboxStore:
    """
    An OutboxStore (and OutboxFailureCounter): `add` uses the unit's session,
    the relay's calls their own. Safe with relays in several processes.
    """

    def __init__(
        self,
        uow: UnitOfWork[AsyncSession],
        sessions: async_sessionmaker[AsyncSession],
        lease: timedelta = timedelta(seconds=30),
    ) -> None:
        self.uow, self.sessions, self.lease = uow, sessions, lease

    async def add(self, event: BaseEvent) -> None:
        self.uow.current.add(
            OutboxRow(event_id=event.event_id, event_type=type(event).__name__, payload=to_payload(event))
        )

    async def pending(self, limit: int) -> Sequence[BaseEvent]:
        # Claims the events it returns for `lease`: a relay in another process
        # skips them until the lease runs out (if this one died meanwhile).
        now = datetime.now()
        free = or_(OutboxRow.claimed_until.is_(None), OutboxRow.claimed_until < now)
        async with self.sessions.begin() as session:
            candidates = (
                select(OutboxRow.event_id)
                .where(OutboxRow.dispatched_at.is_(None), OutboxRow.failed_at.is_(None), free)
                .order_by(OutboxRow.position)
                .limit(limit)
            )
            # The condition is checked again by the UPDATE: of two relays that
            # picked the same row, only one claims it.
            claimed = await session.scalars(
                update(OutboxRow)
                .where(OutboxRow.event_id.in_(candidates.scalar_subquery()), free)
                .values(claimed_until=now + self.lease)
                .returning(OutboxRow)
            )
            return [from_row(row) for row in sorted(claimed, key=lambda row: row.position)]

    async def mark_dispatched(self, event_ids: Sequence[uuid.UUID]) -> None:
        async with self.sessions.begin() as session:
            await session.execute(
                update(OutboxRow)
                .where(OutboxRow.event_id.in_(event_ids))
                .values(dispatched_at=datetime.now())
            )

    async def mark_failed(self, event_ids: Sequence[uuid.UUID]) -> None:
        async with self.sessions.begin() as session:
            await session.execute(
                update(OutboxRow).where(OutboxRow.event_id.in_(event_ids)).values(failed_at=datetime.now())
            )

    async def record_failure(self, event_id: uuid.UUID) -> int:
        async with self.sessions.begin() as session:
            attempts = await session.scalar(
                update(OutboxRow)
                .where(OutboxRow.event_id == event_id)
                .values(attempts=OutboxRow.attempts + 1)
                .returning(OutboxRow.attempts)
            )
            return attempts or 0
```

Wire it in `build_container` and start the relay with the application:

<!-- docs-test: skip (needs FastAPI and SQLAlchemy) -->
```python
def build_container_with_outbox(database_url: str) -> Container:
    engine = create_async_engine(database_url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    uow = UnitOfWork(sessions.begin)
    outbox = SqlOutboxStore(uow, sessions)
    events = EventBus(on_error=log_event_error, middlewares=[uow], unit_of_work=uow, outbox=outbox)
    users = UserRepository(uow)

    commands = HandlerMediator(middlewares=[log_messages, uow])
    commands.add_handler(RegisterUserHandler(users, events))

    queries = HandlerMediator(middlewares=[log_messages, uow])
    queries.add_handler(GetUserHandler(users))

    return Container(commands, queries, events, engine, OutboxRelay(outbox, events))


@asynccontextmanager
async def lifespan_with_outbox(app: FastAPI) -> AsyncIterator[None]:
    container = build_container_with_outbox(os.environ["DATABASE_URL"])
    app.state.container = container
    relay_task = asyncio.create_task(container.relay.run()) if container.relay else None
    yield
    if relay_task is not None:
        relay_task.cancel()  # pending events stay in the table for the next start
    await container.events.shutdown(timeout=10)
    await container.engine.dispose()
```

The handlers do not change: `RegisterUserHandler` still calls `events.publish`, and the event now lands in the `outbox` table in the user's transaction.

Running the application in several processes is safe: each relay claims the events it reads for `lease` (30 seconds here, longer than your slowest handler), so two relays do not deliver the same event at the same time, and the events of a relay that died are picked up once its lease runs out. A failed event is retried after its backoff or its lease, whichever ends later. The `attempts` column makes the store an `OutboxFailureCounter`, so failures are counted across restarts and processes. The claim uses only an `UPDATE` with a re-checked condition, so it works on any database SQLAlchemy supports with `RETURNING` (PostgreSQL, SQLite 3.35+, MariaDB 10.5+); on PostgreSQL, `SELECT ... FOR UPDATE SKIP LOCKED` is an alternative. Event handlers must be idempotent, because the relay delivers at least once (see [Durable Events](usage.md#durable-events-transactional-outbox)). The same store can be written for any database whose writes can include the event atomically.

## Notes

- **One container per process.** Mediators, handlers, repositories and the unit of work are created once; the session is per `send`. Nothing is created per request.
- **Events after commit.** A command's events reach their handlers only after its transaction commits, and never if it rolls back. Each event handler then runs in its own transaction (the bus's `UnitOfWork` middleware), so it can read the committed data and write through the same repositories.
- **Errors.** Let domain errors (your own exception classes) propagate from handlers and map them to HTTP responses with a FastAPI exception handler. PyLine's own errors, such as `HandlerNotFoundError`, are programming errors: they should fail a test or the startup, not reach users. See [Errors and Logging](errors.md).
- **Testing.** The same `build_container` is easy to call from tests with a test database; for unit tests, build the mediators with a fake unit of work as shown in [Testing](testing.md).
