# Usage Guide

This guide walks through every part of PyLine Core, from messages to pipelines and events. The examples build on each other, like one program read from top to bottom, and they are run and type-checked with `mypy --strict` on every change. New to PyLine? Start with [Getting Started](getting-started.md).

## 1. Defining Your Messages

Messages are `dataclasses` that describe an intent.

### Commands
Commands represent an action that changes state. Their handlers return nothing.

```python
from dataclasses import dataclass

from pyline import Command

@dataclass
class RegisterUserCommand(Command):
    username: str
    email: str
```

### Queries
Queries ask for information. A query declares its result type by inheriting from `Query[TResult]`, and `send` returns that type.

```python
from typing import Any

from pyline import Query

@dataclass
class GetUserQuery(Query[dict[str, Any]]):
    user_id: int
```

## 2. Implementing Handlers

Handlers contain the business logic. Command handlers inherit from `CommandHandler[TCommand]` and query handlers from `QueryHandler[TQuery, TResult]`, so `handle` takes the concrete message type and passes `mypy --strict` without `isinstance` checks. A bare `CommandHandler` subclass still works, but its `handle` must then accept any `Command`.

Handlers are created once and get their dependencies in the constructor. The repository below keeps users in memory so the examples run anywhere:

```python
from pyline import CommandHandler, QueryHandler

class UserRepository:
    def __init__(self) -> None:
        self.users: dict[int, dict[str, Any]] = {}

    async def add(self, username: str, email: str) -> int:
        user_id = len(self.users) + 1
        self.users[user_id] = {"id": user_id, "username": username, "email": email}
        return user_id

    async def find_id(self, username: str) -> int:
        for user_id, user in self.users.items():
            if user["username"] == username:
                return user_id
        raise KeyError(username)

    async def get(self, user_id: int) -> dict[str, Any]:
        return self.users[user_id]


class RegisterUserHandler(CommandHandler[RegisterUserCommand]):
    def __init__(self, users: UserRepository) -> None:
        self.users = users

    async def handle(self, command: RegisterUserCommand) -> None:
        await self.users.add(command.username, command.email)


class GetUserHandler(QueryHandler[GetUserQuery, dict[str, Any]]):
    def __init__(self, users: UserRepository) -> None:
        self.users = users

    async def handle(self, query: GetUserQuery) -> dict[str, Any]:
        return await self.users.get(query.user_id)
```

## 3. Using the Mediator

The mediator connects messages to handlers. Create a `HandlerMediator` and register one handler per message type.

### Registering Handlers

A handler that declares its message type (`CommandHandler[RegisterUserCommand]`) can be registered with `add_handler`: the mediator reads the message type from the handler, so the two cannot be mismatched.

```python
from pyline import HandlerMediator

users = UserRepository()
mediator = HandlerMediator()
mediator.add_handler(RegisterUserHandler(users))  # for RegisterUserCommand
mediator.add_handler(GetUserHandler(users))  # for GetUserQuery
assert mediator.registered_types() == [RegisterUserCommand, GetUserQuery]
```

A handler that declares no message type (a bare `CommandHandler`, or a generic one) raises `IncompatibleHandlerError` there; register it with `register_handler(message_type, handler)`, which names the type explicitly.

With `register_handler` the message type and the handler are bound together. Type checkers reject a wrong pair such as `register_handler(GetUserQuery, RegisterUserHandler(users))`, and so does pyline at registration time: a handler that declares its message type (`CommandHandler[RegisterUserCommand]`, `QueryHandler[GetUserQuery, ...]`) raises `IncompatibleHandlerError` (a `TypeError`) when registered for a type that is not that one or a subclass of it. A handler for a base type may serve its subclasses, but only where it is registered: the mediator resolves a message by its exact class, so `send(SubCommand(...))` raises `HandlerNotFoundError` until a handler is registered for `SubCommand` itself (see [Message Resolution](architecture.md#message-resolution); the `EventBus` works differently and delivers to base-class subscribers).

Registration also checks a query handler's result type against the query's: `class CountOrdersHandler(QueryHandler[CountOrders, str])` cannot be registered when `CountOrders` is a `Query[int]`, because `send` would promise an `int`. Subtypes are accepted (`bool` for `int`, `str` for `str | None`, `list[str]` for `Sequence[str]`). The check is conservative: results involving `Any`, type variables (generic queries), `Literal` and other special forms are not checked. Type checkers cannot express this pairing, so it is a registration-time check only.

### Decorator Registration

`@mediator.handler` creates a handler that takes no constructor arguments and registers it for the message type it declares, next to its definition. The decorated class keeps its own type:

```python
@dataclass
class PingQuery(Query[str]):
    pass

@mediator.handler
class PingHandler(QueryHandler[PingQuery, str]):
    async def handle(self, query: PingQuery) -> str:
        return "pong"
```

`@mediator.register(MessageType, *args, **kwargs)` names the message type and passes constructor arguments to the handler:

```python
@dataclass
class DeactivateUserCommand(Command):
    user_id: int

@mediator.register(DeactivateUserCommand, users=users)
class DeactivateUserHandler(CommandHandler[DeactivateUserCommand]):
    def __init__(self, users: UserRepository) -> None:
        self.users = users

    async def handle(self, command: DeactivateUserCommand) -> None:
        user = await self.users.get(command.user_id)
        user["active"] = False
```

Its pairing of message type and handler is checked when the decorator runs, not by type checkers; `@mediator.handler`, `add_handler` and `register_handler` are checked by both. Registering in one place (`add_handler` in the composition root) keeps the wiring visible, which suits applications; the decorators suit small scripts.

### Your Own Mediator Instance

PyLine has no global instances (`pyline.mediator` and `pyline.event_bus` were removed in 5.0). Create each `HandlerMediator` and `EventBus` in one place, the composition root, and pass it on:

- **Isolation:** each test builds a fresh mediator, so registrations and middlewares never leak between tests.
- **Separate chains:** middlewares belong to an instance, so commands and queries can use different chains (for example a transaction only around commands) with two mediators.
- **Inspection:** `has_handler(SomeCommand)` and `registered_types()` tell what is registered. `register_handler` silently replaces an existing handler; check `has_handler` first if a duplicate registration should be an error.

```python
def build_mediator(users: UserRepository) -> HandlerMediator:
    mediator = HandlerMediator()
    handlers: list[tuple[type[Command | Query[Any]], CommandHandler[Any] | QueryHandler[Any, Any]]] = [
        (RegisterUserCommand, RegisterUserHandler(users)),
        (GetUserQuery, GetUserHandler(users)),
    ]
    for message, handler in handlers:
        if mediator.has_handler(message):
            raise RuntimeError(f"{message.__name__} is registered twice")
        mediator.register_handler(message, handler)
    return mediator
```

### Execution

`send` is a coroutine. It returns `None` for a command and the declared result for a query:

```python
import asyncio

async def main() -> None:
    await mediator.send(RegisterUserCommand("alp", "alp@example.com"))
    user = await mediator.send(GetUserQuery(1))  # dict[str, Any], as GetUserQuery declares
    print(user["username"])

asyncio.run(main())
```

### Middleware

Middlewares wrap every `send` call, for both commands and queries. Use them for cross-cutting concerns such as logging, transactions or caching. A middleware is any async callable taking the message and `call_next`:

```python
import time

from pyline import CallNext, Message

async def logging_middleware(component: Message, call_next: CallNext) -> Any:
    started = time.perf_counter()
    try:
        return await call_next(component)
    finally:
        elapsed = (time.perf_counter() - started) * 1000
        print(f"{type(component).__name__} took {elapsed:.1f} ms")

logged_mediator = HandlerMediator(middlewares=[logging_middleware])
```

- **Order:** the first middleware is the outermost. With `middlewares=[logging_middleware, uow]` logging runs first and measures the transaction too (see [Unit of Work](#unit-of-work-sessions-and-transactions)).
- **Control:** a middleware can change the result, raise, or return without calling `call_next` (for example a cache hit).
- **Errors:** `HandlerNotFoundError` for an unregistered message (resolution is by exact class) is raised before any middleware runs. `IncompatibleHandlerError` (a `TypeError`) means a handler is registered but is of the wrong kind, such as a query handler for a command.

`add_middleware` appends a middleware to an existing mediator and returns it, so it also works as a decorator: `@mediator.add_middleware`.

### Unit of Work: Sessions and Transactions

Handlers are created once and never receive a database session. The repository is what needs the session, and it takes it from the unit of work that a middleware opens around every `send`. Commit and rollback happen there too: neither handlers nor repositories commit.

| Part | Created | Knows |
|---|---|---|
| Handler | once, at startup | repository interfaces |
| Repository | once, at startup | the `UnitOfWork`; reads `uow.current` when it runs |
| `UnitOfWork` middleware | once, at startup | how to begin a unit (`begin`) |
| Session | per `send` | — |

`UnitOfWork(begin)` takes a function returning an async context manager that yields the session and commits or rolls back on exit. With SQLAlchemy that is `async_sessionmaker.begin`:

<!-- docs-test: skip (needs SQLAlchemy and a PostgreSQL database; the same flow runs in examples/unit_of_work_usage.py and in the Testing guide) -->
```python
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from pyline import CommandHandler, HandlerMediator, UnitOfWork

engine = create_async_engine("postgresql+asyncpg://...")
session_factory = async_sessionmaker(engine, expire_on_commit=False)
uow = UnitOfWork(session_factory.begin)  # UnitOfWork[AsyncSession]

class SqlUserRepository(UserRepository):
    def __init__(self, uow: UnitOfWork[AsyncSession]) -> None:
        self.uow = uow

    async def add(self, user: User) -> None:
        self.uow.current.add(UserRow(name=user.name))  # this send's session

class RegisterUserHandler(CommandHandler[RegisterUserCommand]):
    def __init__(self, users: UserRepository) -> None:
        self.users = users

    async def handle(self, command: RegisterUserCommand) -> None:
        await self.users.add(User(name=command.username))  # no session, no commit

mediator = HandlerMediator(middlewares=[logging_middleware, uow])
mediator.register_handler(RegisterUserCommand, RegisterUserHandler(SqlUserRepository(uow)))
```

- **One unit per `send`:** the handler returns, the unit commits; it raises, the unit rolls back and the error propagates. Concurrent `send` calls get separate sessions.
- **Nested sends join:** a handler that sends another message through the same mediator runs in the same unit, so both commit or roll back together.
- **Queries too:** every message runs in a unit, so query repositories read `uow.current` the same way. For different rules (a read replica for queries, no transaction), use separate mediators (a command bus and a query bus) with their own `UnitOfWork`.
- **Owner task only:** `uow.current` raises `NoActiveUnitOfWorkError` outside a `send`, after the unit ended, and in other tasks or threads that inherit the context: `EventBus` handlers, `asyncio.gather` children, `asyncio.to_thread`. A session must not be shared between concurrent tasks. Event handlers that write to the database get their own unit when the bus uses the unit of work as a middleware (see [Event Middlewares](#event-middlewares)).
- **Events after commit:** with `EventBus(unit_of_work=uow)`, events published inside a unit are dispatched only after it commits (see [Publishing After Commit](#publishing-after-commit)).
- **Independent instances:** each `UnitOfWork` has its own scope; use one per resource.

#### After Commit

Some work must happen only once the data is committed: invalidating a cache, notifying another system, starting a job that reads the new rows. Doing it in the handler is too early (the transaction can still roll back), and doing it in a middleware outside `UnitOfWork` is only right for the outermost `send`, because a nested `send` joins the outer transaction. `uow.after_commit(callback)` defers it to the commit that actually happens:

<!-- docs-test: skip (needs SQLAlchemy and a cache client; after_commit runs in the Testing guide) -->
```python
class SqlProductRepository(ProductRepository):
    def __init__(self, uow: UnitOfWork[AsyncSession], cache: Cache) -> None:
        self.uow = uow
        self.cache = cache

    async def update_price(self, product_id: int, price: int) -> None:
        await self.uow.current.execute(update(ProductRow).where(...).values(price=price))
        self.uow.after_commit(lambda: self.cache.invalidate(f"product:{product_id}"))
```

- **Outermost commit:** callbacks added inside nested sends wait for the outermost unit, which owns the transaction. They follow the transaction, not the individual `send`: if an outer handler catches a nested send's error and still commits, that send's callbacks run too, just like its writes are committed.
- **Dropped on rollback:** if the handler raises, the unit rolls back, or committing fails, no callback runs.
- **When and where:** in the order they were added, in the task that called `send`, after the unit ended (`uow.current` is no longer readable) and before `send` returns. A callback may be a plain or an async function.
- **Errors:** a callback that raises is logged (logger `pyline.unit_of_work`) and the others still run; `send` returns normally, because the data is already committed. Callbacks are not retried and are lost if the process stops right after the commit: for work that must not be lost, use an outbox.
- **Only inside a unit:** like `current`, `after_commit` raises `NoActiveUnitOfWorkError` outside a unit of work owned by the current task (for example from an `EventBus` handler).

`examples/unit_of_work_usage.py` shows the whole flow with an in-memory session, and the [Integration recipe](recipes.md) shows it with FastAPI and SQLAlchemy.

## 4. Advanced Pipelines

Pipelines chain several commands and queries into one flow, feeding each step from a shared context. They suit short, linear flows; read [Limits of `Pipe`](#limits-of-pipe) before using one for core business logic.

Each step is a message class. Its fields are filled from the context keys with the same names, and a query's result is merged back into the context for the next steps. Here the middle step turns `username` into the `user_id` that `GetUserQuery` needs:

```python
from pyline import Pipe, PipelineError

@dataclass
class FindUserIdQuery(Query[dict[str, int]]):
    username: str

class FindUserIdHandler(QueryHandler[FindUserIdQuery, dict[str, int]]):
    def __init__(self, users: UserRepository) -> None:
        self.users = users

    async def handle(self, query: FindUserIdQuery) -> dict[str, int]:
        return {"user_id": await self.users.find_id(query.username)}

mediator.add_handler(FindUserIdHandler(users))

pipe = Pipe(
    name="Registration",
    context={"username": "new_user", "email": "new@example.com"},
    steps=[RegisterUserCommand, FindUserIdQuery, GetUserQuery],
    mediator=mediator,
)

final_context = asyncio.run(pipe.run())
print(final_context["user_id"], final_context["email"])
```

`run()` returns the final context of that run (also kept in `pipe.context`). Each run starts from a copy of the initial context: the dict you pass in is never changed, so the same pipe can be run again, or concurrently, and gives the same result each time. A run that fails leaves `pipe.context` at the last finished run. `mediator=` is required: the mediator the steps are registered on.

Before the first step, `run()` calls `pipe.check()`, which you can also call at startup or in a test. It follows the fields: each step's required fields must come from the initial context or from the declared result of an earlier query (`Query[UserDto]` with a dataclass or a `TypedDict` lists its fields). A pipe wired wrong fails before any command runs, instead of halfway. After a query whose result type lists no fields (`Query[dict[str, int]]` above), the later steps are checked when they run.

```python
pipe.check()  # the wiring above is complete

broken = Pipe("Broken", {"username": "x"}, [GetUserQuery], mediator=mediator)
try:
    broken.check()
except PipelineError as error:
    assert "missing required parameters in context: user_id" in str(error)
else:
    raise AssertionError("expected PipelineError")
```

Before each step, the values taken from the context are checked against the step's field types (`int` where `int` is declared, an `int` also for a `float`; only the outer type of `list[int]` and the like). A wrong value raises `PipelineError` naming the field, instead of reaching the handler.

### Automatic Result Propagation
If a step returns a result, it is merged into the pipeline's `context`, and later steps can use the new values. The result can be:

- A dictionary (`dict`)
- A dataclass (converted with `dataclasses.asdict`)
- Any object with a `__dict__`
- Any object using `__slots__`

If a step returns any other type, a required field of a step is missing from the `context`, or a value has the wrong type, `run()` raises `PipelineError` naming the step and the field.

### Limits of `Pipe`

The shared context is a plain `dict[str, Any]`, so a pipeline is checked by `check()` and at run time, not by the type checker:

- **Matched by name.** Step fields are filled from context keys with the same name. A type checker cannot see that `GetUserQuery.user_id` is fed by the previous step; `check()` can, when results declare their fields (call it in a test).
- **Shallow value checks.** Values are checked against the outer field type only: a `list[str]` passes for a `list[int]` field.
- **Results overwrite.** Each result is merged into the context with `dict.update`; a later step silently replaces an earlier value with the same key.
- **No transaction or compensation.** Steps run one by one; if step 3 fails, the effects of steps 1 and 2 stay. With a `UnitOfWork` middleware, each step commits on its own.

Use `Pipe` for short, linear flows in scripts, jobs or prototypes where steps naturally share field names. For core business flows, write one command handler that calls `mediator.send` with typed messages: the type checker then follows every value, and a middleware can wrap the whole flow in one transaction.

## 5. Event-Driven Architecture (Event Bus)

PyLine Core includes a lightweight `EventBus` to decouple components and run side effects in the background, without blocking the code that publishes.

Every event gets an `event_id` (UUID) and an `occurred_on` timestamp. `occurred_on` is a timezone-aware UTC datetime, so compare it with `datetime.now(timezone.utc)`, never with a naive `datetime.now()`.

### Subclass Subscription Support
A handler subscribed to an event class also receives its subclasses, so a handler subscribed to `BaseEvent` receives every event. This is the opposite of `HandlerMediator`, which resolves commands and queries by their exact class (see [Message Resolution](architecture.md#message-resolution)):

```python
from pyline import BaseEvent, EventBus, EventHandler

@dataclass(frozen=True, kw_only=True)
class UserCreatedEvent(BaseEvent):
    user_id: int
    name: str

# Listens to UserCreatedEvent (and its subclasses)
class EmailNotificationHandler(EventHandler[UserCreatedEvent]):
    async def handle(self, event: UserCreatedEvent) -> None:
        print(f"Sending welcome email to user {event.user_id} ({event.name})")

# Listens to every event
class GeneralLogger(EventHandler[BaseEvent]):
    async def handle(self, event: BaseEvent) -> None:
        print(f"Event {event.event_id} of type {type(event).__name__}")

async def run_event_bus() -> None:
    bus = EventBus()
    bus.subscribe(UserCreatedEvent, EmailNotificationHandler())
    bus.subscribe(BaseEvent, GeneralLogger())  # also receives UserCreatedEvent

    bus.publish(UserCreatedEvent(user_id=1, name="Alp"))  # handlers run in the background

    await bus.shutdown()  # waits for the running handlers

asyncio.run(run_event_bus())
```

### Typed Subscriptions

`subscribe` binds the event type to the handler, like `register_handler` on the mediator. A handler can be subscribed to the event it declares, to a subclass of it, or (for `EventHandler[BaseEvent]`) to anything. A wrong pair is a type error, and pyline also rejects it at subscription time with `IncompatibleHandlerError`:

<!-- docs-test: skip (shows calls that are rejected on purpose) -->
```python
bus.subscribe(UserCreatedEvent, EmailNotificationHandler())  # ok
bus.subscribe(BaseEvent, GeneralLogger())                    # ok
bus.subscribe(OrderPlacedEvent, EmailNotificationHandler())  # mypy error and IncompatibleHandlerError
bus.subscribe(BaseEvent, EmailNotificationHandler())         # same: it would receive every event
```

A bare `EventHandler` subclass (no type argument) is not checked. `unsubscribe(event_type, handler)` removes a subscription and returns whether it existed; events already published keep running.

### Handling Handler Errors

A failing handler never reaches the publisher. The error is logged (logger `pyline.event_bus`), then passed to `on_error` if the bus has one, so you can count it, alert on it or store the event for a retry:

```python
from collections import Counter

failures: Counter[str] = Counter()

def report(event: BaseEvent, handler: EventHandler[Any], error: Exception) -> None:
    failures[type(handler).__name__] += 1  # or send it to your metrics system

monitored_bus = EventBus(on_error=report)
```

`on_error` may be a plain or an async function. If it raises, that error is logged as well and the bus keeps running.

### Event Middlewares

Event middlewares do for event handlers what middlewares do for `send`: logging, metrics, tracing or a transaction in one place. They have the same shape, `(event, call_next)`, and wrap each handler run, in that handler's background task. The first one is the outermost; `add_middleware` appends one.

```python
from pyline import EventCallNext

handled: list[str] = []

async def record_events(event: BaseEvent, call_next: EventCallNext) -> None:
    handled.append(type(event).__name__)
    await call_next(event)

async def run_with_middleware() -> None:
    bus = EventBus(middlewares=[record_events])
    bus.subscribe(UserCreatedEvent, EmailNotificationHandler())
    bus.subscribe(BaseEvent, GeneralLogger())
    bus.publish(UserCreatedEvent(user_id=2, name="Ada"))
    await bus.wait_for_completion()

asyncio.run(run_with_middleware())
assert handled == ["UserCreatedEvent", "UserCreatedEvent"]  # once per handler
```

An error raised by an event middleware is treated like a handler error: logged and passed to `on_error`.

`UnitOfWork` is an event middleware too. With `EventBus(middlewares=[uow])`, each event handler runs in a unit of its own: it commits when the handler returns and rolls back when it raises. Handlers run in their own tasks, so they never join the unit of the code that published the event.

### Publishing After Commit

An event usually announces a change: "the user is registered". If a handler publishes it while its transaction is still open, the event's handlers may run before the commit, read data that is not there yet, or react to a change that is then rolled back. Pass the unit of work to the bus and it holds events published inside a unit until the unit commits, and drops them if it rolls back:

```python
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from pyline import UnitOfWork

class Transaction:
    """Stands in for a database session."""
    def __init__(self) -> None:
        self.committed = False

@asynccontextmanager
async def begin() -> AsyncIterator[Transaction]:
    transaction = Transaction()
    yield transaction  # an error here (in the handler) means rollback
    transaction.committed = True

transactions = UnitOfWork(begin)
events = EventBus(unit_of_work=transactions)
welcomed: list[int] = []

class SendWelcome(EventHandler[UserCreatedEvent]):
    async def handle(self, event: UserCreatedEvent) -> None:
        welcomed.append(event.user_id)

@dataclass
class CreateAccount(Command):
    user_id: int
    valid: bool = True

class CreateAccountHandler(CommandHandler[CreateAccount]):
    async def handle(self, command: CreateAccount) -> None:
        events.publish(UserCreatedEvent(user_id=command.user_id, name="new"))  # held until commit
        if not command.valid:
            raise ValueError("invalid account")  # rollback: the event is dropped

accounts = HandlerMediator(middlewares=[transactions])
accounts.register_handler(CreateAccount, CreateAccountHandler())
events.subscribe(UserCreatedEvent, SendWelcome())

async def create_accounts() -> None:
    await accounts.send(CreateAccount(user_id=1))
    try:
        await accounts.send(CreateAccount(user_id=2, valid=False))
    except ValueError:
        pass
    await events.wait_for_completion()

asyncio.run(create_accounts())
assert welcomed == [1]  # account 2 rolled back, so it was never announced
```

- Events published inside nested sends wait for the outermost unit, like `after_commit` callbacks (that is how they are held).
- Outside a unit (for example from an event handler, or before any `send`), `publish` dispatches at once.
- Without `unit_of_work=`, the bus dispatches at once everywhere, as before 4.2.

### Durable Events: Transactional Outbox

Publishing after commit still keeps events in memory: if the process stops between the commit and the handlers, they are lost. When an event must not be lost (an order is placed, a payment is taken), give the bus an **outbox**: the event is written to your database inside the same transaction as the data, and an `OutboxRelay` delivers it from there.

PyLine stores nothing and connects to nothing. You implement `OutboxStore`, four methods on your own database, and PyLine calls them:

- `add(event)`: called inside the unit of work, just before it commits. Write with the unit's session (`uow.current`), so the event commits or rolls back with the data. If it raises, the unit rolls back.
- `pending(limit)`: the events not yet dispatched, oldest first.
- `mark_dispatched(event_ids)`: after their handlers succeeded.
- `mark_failed(event_ids)`: after their handlers failed `max_attempts` times; keep them aside for a person to look at.

Any storage works as long as `add` is part of the same atomic write as the data: a table in a SQL database (see the [recipe](recipes.md#durable-events-outbox)), a document database's multi-document transaction, or a list of pending events inside the very document the handler changes. Serializing events is up to the store.

```python
from collections.abc import Sequence
from dataclasses import field
from uuid import UUID

from pyline import OutboxRelay

@dataclass
class Session:
    """Stands in for a database session: writes become visible on commit."""
    orders: list[int] = field(default_factory=list)
    outbox: list[BaseEvent] = field(default_factory=list)

class Database:
    def __init__(self) -> None:
        self.orders: list[int] = []
        self.outbox: dict[UUID, BaseEvent] = {}  # the outbox table
        self.dispatched: set[UUID] = set()
        self.failed: set[UUID] = set()  # set aside after max_attempts

    @asynccontextmanager
    async def begin(self) -> AsyncIterator[Session]:
        session = Session()
        yield session  # an error in the handler: nothing is written
        self.orders += session.orders
        self.outbox.update((event.event_id, event) for event in session.outbox)

class DatabaseOutbox:
    """An OutboxStore: written with the unit's session, read on its own."""
    def __init__(self, db: Database, uow: UnitOfWork[Session]) -> None:
        self.db, self.uow = db, uow

    async def add(self, event: BaseEvent) -> None:
        self.uow.current.outbox.append(event)

    async def pending(self, limit: int) -> Sequence[BaseEvent]:
        done = self.db.dispatched | self.db.failed
        return [e for id_, e in self.db.outbox.items() if id_ not in done][:limit]

    async def mark_dispatched(self, event_ids: Sequence[UUID]) -> None:
        self.db.dispatched.update(event_ids)

    async def mark_failed(self, event_ids: Sequence[UUID]) -> None:
        self.db.failed.update(event_ids)

@dataclass(frozen=True, kw_only=True)
class OrderPlaced(BaseEvent):
    order_id: int

class ShipOrder(EventHandler[OrderPlaced]):
    """Idempotent: an event may be delivered more than once."""
    def __init__(self) -> None:
        self.done: set[UUID] = set()  # in a real app, a table written in the same transaction
        self.shipped: list[int] = []

    async def handle(self, event: OrderPlaced) -> None:
        if event.event_id in self.done:
            return  # delivered again after a crash or a failed sibling handler
        self.done.add(event.event_id)
        self.shipped.append(event.order_id)

@dataclass
class PlaceOrder(Command):
    order_id: int
    valid: bool = True

shop_db = Database()
shop_uow = UnitOfWork(shop_db.begin)
outbox = DatabaseOutbox(shop_db, shop_uow)
shop_events = EventBus(unit_of_work=shop_uow, outbox=outbox)
shipping = ShipOrder()
shop_events.subscribe(OrderPlaced, shipping)

class PlaceOrderHandler(CommandHandler[PlaceOrder]):
    async def handle(self, command: PlaceOrder) -> None:
        shop_uow.current.orders.append(command.order_id)
        shop_events.publish(OrderPlaced(order_id=command.order_id))  # into the outbox, same transaction
        if not command.valid:
            raise ValueError("invalid order")

shop = HandlerMediator(middlewares=[shop_uow])
shop.register_handler(PlaceOrder, PlaceOrderHandler())
relay = OutboxRelay(outbox, shop_events)

async def place_orders() -> None:
    await shop.send(PlaceOrder(order_id=1))
    try:
        await shop.send(PlaceOrder(order_id=2, valid=False))
    except ValueError:
        pass
    assert len(shop_db.outbox) == 1 and shipping.shipped == []  # stored, not yet delivered

    assert await relay.dispatch_pending() == 1  # one pass, as a worker or a test would
    assert shipping.shipped == [1]

asyncio.run(place_orders())
```

In an application, start the relay with the app and cancel it on shutdown. `run()` delivers pending events as soon as a unit that wrote to the outbox commits, and every `interval` seconds otherwise, which also picks up events left behind by a process that stopped:

```python
async def serve() -> None:
    relay_task = asyncio.create_task(OutboxRelay(outbox, shop_events, interval=5).run())
    await shop.send(PlaceOrder(order_id=3))
    await asyncio.sleep(0.1)  # the application runs
    relay_task.cancel()

asyncio.run(serve())
assert shipping.shipped == [1, 3]
```

What the outbox guarantees, and what it asks of you:

- **At least once.** An event is marked dispatched only after all of its handlers succeeded. If one fails, the event stays pending and is delivered again, to all of its handlers, on a later pass; so is an event whose process stopped before `mark_dispatched`. Handlers must be idempotent; `event.event_id` is a natural key.
- **Mostly in order, one at a time.** The relay delivers events in the order `pending` returns them, one after another, and tries each at most once per pass. A failed event stays pending while the others go on, so a retried event arrives after later ones: handlers must not rely on strict order.
- **Retries back off.** A failed event is retried after `backoff` seconds (1 by default), doubled after each failure up to `max_backoff` (300). Events waiting for their retry do not hold up the others, and `run` wakes up when a retry is due.
- **Events that keep failing are set aside.** After `max_attempts` failed deliveries (10 by default) the relay calls `mark_failed` and logs the event (logger `pyline.outbox`). The relay counts failures in memory, so a restart starts over; give your store a `record_failure(event_id)` method returning the count so far (the `OutboxFailureCounter` protocol) to keep the count in the database. To retry a set-aside event, clear its failed flag in your store.
- **Several processes.** Each process may run a relay if `pending` claims the events it returns, so that two relays do not deliver the same one at once; the [recipe](recipes.md#durable-events-outbox) does it with a lease column that works on any SQL database. Otherwise, run the relay in one process only.
- **Events outside a unit** (published before any `send`, or from an event handler with no `UnitOfWork` middleware) are not stored: they are dispatched at once, in memory.
- For tests, `InMemoryOutboxStore` keeps events in a list. It takes no part in transactions, so it is not durable.

### Limits of `EventBus`

`EventBus` is an in-process, in-memory bus. `publish` starts one `asyncio` task per handler and returns at once (fire and forget):

!!! warning "Events can be lost"
    Without an outbox, nothing is stored. If the process crashes, restarts or is killed before a handler finishes, the event is gone. `shutdown(timeout=...)` cancels the handlers still running when the timeout passes. Events that must not be lost go through a [transactional outbox](#durable-events-transactional-outbox).

- **Handler errors stay inside the bus.** An exception in a handler is logged (logger `pyline.event_bus`) and passed to `on_error` if set: the publisher is not told, other handlers still run, and there is no retry.
- **No ordering.** Handlers of one event run concurrently; do not rely on the order of handlers or of events.
- **Needs a running event loop.** Call `publish` from async code on the event loop; from synchronous code or another thread it raises `EventBusError`, whether or not anyone subscribes.
- **Closed after `shutdown()`.** Events published afterwards are dropped with a warning (`bus.closed` is `True`). `bus.start()` opens it again and keeps the subscriptions.
- **Its own middleware chain.** Event handlers do not pass through the `HandlerMediator`'s middlewares; give the bus its own with `EventBus(middlewares=[...])` (see [Event Middlewares](#event-middlewares)).

Use the plain bus for side effects that may be lost or repeated by hand: notifications, cache invalidation, metrics, logging. When an event must not be lost, use the [outbox](#durable-events-transactional-outbox). It makes events durable inside your process; to hand them to other services, have an outbox handler forward them to a broker.
