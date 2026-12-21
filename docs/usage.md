# Usage Guide

This guide covers everything from basic setup to advanced pipeline orchestration.

## 1. Defining Your Messages

Messages are simple `dataclasses` that represent an intent.

### Commands
Commands represent an action that changes state. They typically do not return a value.

```python
from pyline import Command
from dataclasses import dataclass

@dataclass
class RegisterUserCommand(Command):
    username: str
    email: str
```

### Queries
Queries represent a request for information. They must return a result of a specific type by inheriting from `Query[TResult]`.

```python
from dataclasses import dataclass
from typing import Any

from pyline import Query

@dataclass
class GetUserQuery(Query[dict[str, Any]]):
    user_id: int
```

## 2. Implementing Handlers

Handlers contain the actual business logic. Command handlers inherit from `CommandHandler[TCommand]` and query handlers from `QueryHandler[TQuery, TResult]`, so `handle` takes the concrete message type and passes `mypy --strict` without `isinstance` checks. A bare `CommandHandler` subclass still works, but its `handle` must then accept any `Command`.

```python
from pyline import CommandHandler, QueryHandler

class RegisterUserHandler(CommandHandler[RegisterUserCommand]):
    async def handle(self, command: RegisterUserCommand) -> None:
        # DB logic here...
        print(f"User {command.username} registered.")

class GetUserHandler(QueryHandler[GetUserQuery, dict[str, Any]]):
    async def handle(self, query: GetUserQuery) -> dict[str, Any]:
        # DB retrieval here...
        return {"id": query.user_id, "username": "alp"}
```

## 3. Using the Mediator

The mediator is the bridge between your messages and handlers. You can register handlers either by decorating them with `@mediator.register` or registering them manually.

### Decorator Registration (Recommended)

```python
from pyline import mediator

@mediator.register(RegisterUserCommand)
class RegisterUserHandler(CommandHandler[RegisterUserCommand]):
    async def handle(self, command: RegisterUserCommand) -> None:
        pass

@mediator.register(GetUserQuery)
class GetUserHandler(QueryHandler[GetUserQuery, dict[str, Any]]):
    async def handle(self, query: GetUserQuery) -> dict[str, Any]:
        return {"id": query.user_id}
```

### Dependency Injection via Decorator

Dependencies (such as repositories, services, or configurations) can be passed directly into `@mediator.register(...)` as positional or keyword arguments. They will be passed to the handler's constructor:

```python
user_repo = UserRepository()

@mediator.register(RegisterUserCommand, repository=user_repo)
class RegisterUserHandler(CommandHandler[RegisterUserCommand]):
    def __init__(self, repository: UserRepository) -> None:
        self.repository = repository

    async def handle(self, command: RegisterUserCommand) -> None:
        await self.repository.save(command.username, command.email)
```

### Manual Registration

```python
user_repo = UserRepository()
mediator.register_handler(RegisterUserCommand, RegisterUserHandler(repository=user_repo))
mediator.register_handler(GetUserQuery, GetUserHandler())
```

The message type and the handler are bound together. Type checkers reject a wrong pair such as `register_handler(GetUserQuery, RegisterUserHandler(...))`, and so does pyline at registration time: a handler that declares its message type (`CommandHandler[RegisterUserCommand]`, `QueryHandler[GetUserQuery, ...]`) raises `IncompatibleHandlerError` (a `TypeError`) when registered, by either method, for a type that is not that one or a subclass of it. A handler for a base type may serve its subclasses, but only where it is registered: the mediator resolves a message by its exact class, so `send(SubCommand(...))` raises `HandlerNotFoundError` until a handler is registered for `SubCommand` itself (see [Message Resolution](architecture.md#message-resolution); the `EventBus` works differently and delivers to base-class subscribers). The decorator is only checked at runtime, because a type checker cannot check it without losing the decorated class's own type.

Registration also checks a query handler's result type against the query's: `class CountOrdersHandler(QueryHandler[CountOrders, str])` cannot be registered when `CountOrders` is a `Query[int]`, because `send` would promise an `int`. Subtypes are accepted (`bool` for `int`, `str` for `str | None`, `list[str]` for `Sequence[str]`). The check is conservative: results involving `Any`, type variables (generic queries), `Literal` and other special forms are not checked. Type checkers cannot express this pairing, so it is a registration-time check only.

### Your Own Mediator Instance

`from pyline import mediator` is a module-level instance shared by the whole process; it stays for small scripts and backward compatibility. Applications should create their own `HandlerMediator` in one place (the composition root) and pass it on:

- **Isolation:** each test builds a fresh mediator, so registrations and middlewares never leak between tests.
- **Separate chains:** middlewares belong to an instance, so commands and queries can use different chains (for example a transaction only around commands) with two mediators.
- **Inspection:** `has_handler(SomeCommand)` and `registered_types()` tell what is registered. `register_handler` silently replaces an existing handler; check `has_handler` first if a duplicate registration should be an error.

```python
from pyline import Command, CommandHandler, HandlerMediator, Query, QueryHandler

def build_mediator(user_repo: UserRepository) -> HandlerMediator:
    mediator = HandlerMediator(middlewares=[logging_middleware])
    handlers: list[tuple[type[Command | Query[Any]], CommandHandler[Any] | QueryHandler[Any, Any]]] = [
        (RegisterUserCommand, RegisterUserHandler(repository=user_repo)),
        (GetUserQuery, GetUserHandler()),
    ]
    for message, handler in handlers:
        if mediator.has_handler(message):
            raise RuntimeError(f"{message.__name__} is registered twice")
        mediator.register_handler(message, handler)
    return mediator
```

### Execution

```python
async def run() -> None:
    # mediator.send is fully typed and knows RegisterUserCommand returns None
    await mediator.send(RegisterUserCommand("alp", "alp@example.com"))
    
    # mediator.send is fully typed and knows GetUserQuery returns a dict
    user = await mediator.send(GetUserQuery(1))
```

### Middleware

Middlewares wrap every `send` call, for both commands and queries. Use them for cross-cutting concerns such as logging, transactions or caching. A middleware is any async callable taking the message and `call_next`:

```python
import time
from typing import Any

from pyline import CallNext, HandlerMediator, Message

async def logging_middleware(component: Message, call_next: CallNext) -> Any:
    started = time.perf_counter()
    try:
        return await call_next(component)
    finally:
        elapsed = (time.perf_counter() - started) * 1000
        print(f"{type(component).__name__} took {elapsed:.1f} ms")

mediator = HandlerMediator(middlewares=[logging_middleware])
```

- **Order:** the first middleware is the outermost. With `middlewares=[logging_middleware, uow]` logging runs first and measures the transaction too (see [Unit of Work](#unit-of-work-sessions-and-transactions)).
- **Control:** a middleware can change the result, raise, or return without calling `call_next` (for example a cache hit).
- **Errors:** `HandlerNotFoundError` for an unregistered message (resolution is by exact class) is raised before any middleware runs. `IncompatibleHandlerError` (a subclass of `HandlerNotFoundError`) means a handler is registered but is of the wrong kind, such as a query handler for a command.

`add_middleware` returns its argument, so it also works as a decorator: `@mediator.add_middleware`.

### Unit of Work: Sessions and Transactions

Handlers are created once and never receive a database session. The repository is what needs the session, and it takes it from the unit of work that a middleware opens around every `send`. Commit and rollback happen there too: neither handlers nor repositories commit.

| Part | Created | Knows |
|---|---|---|
| Handler | once, at startup | repository interfaces |
| Repository | once, at startup | the `UnitOfWork`; reads `uow.current` when it runs |
| `UnitOfWork` middleware | once, at startup | how to begin a unit (`begin`) |
| Session | per `send` | — |

`UnitOfWork(begin)` takes a function returning an async context manager that yields the session and commits or rolls back on exit. With SQLAlchemy that is `async_sessionmaker.begin`:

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
- **Owner task only:** `uow.current` raises `NoActiveUnitOfWorkError` outside a `send`, after the unit ended, and in other tasks or threads that inherit the context: `EventBus` handlers, `asyncio.gather` children, `asyncio.to_thread`. A session must not be shared between concurrent tasks. Event handlers that write to the database need their own unit of work (or an outbox, see [Limits of `EventBus`](#limits-of-eventbus)).
- **Independent instances:** each `UnitOfWork` has its own scope; use one per resource.

`examples/unit_of_work_usage.py` shows the flow with an in-memory session.

## 4. Advanced Pipelines

Pipelines chain several commands and queries into one flow, feeding each step from a shared context. They suit short, linear flows; read [Limits of `Pipe`](#limits-of-pipe) before using one for core business logic.

```python
from pyline import Pipe

pipe = Pipe(
    name="Full Registration Flow",
    context={"username": "new_user", "email": "new@site.com"},
    steps=[
        RegisterUserCommand,
        GetUserQuery # Assume this takes username from context
    ]
)

final_context = await pipe.run()
```

`run()` returns the final context of that run (also kept in `pipe.context`). Each run starts from a copy of the initial context: the dict you pass in is never changed, so the same pipe can be run again, or concurrently, and gives the same result each time. A run that fails leaves `pipe.context` at the last finished run.

### Automatic Result Propagation
If a step returns a result, it is automatically merged into the pipeline's `context`. Subsequent steps can then use these new values. The result can be of the following types:
- A dictionary (`dict`)
- A dataclass (safely serialized)
- Any standard Python object containing `__dict__`
- Any memory-optimized Python object using `__slots__`

If a step returns any other type or if required arguments for a step are missing from the `context`, a `PipelineError` will be raised to help you debug quickly.

### Limits of `Pipe`

The shared context is a plain `dict[str, Any]`, so a pipeline gives up the type safety the rest of pyline has:

- **Matched by name only.** Step fields are filled from context keys with the same name. A type checker cannot see that `GetUserQuery.user_id` is fed by the previous step, so renaming a field breaks the pipeline only at runtime.
- **Values are not checked.** A missing required key raises `PipelineError`, but a key holding the wrong type (`"42"` instead of `42`) is passed to the step as is.
- **Results overwrite.** Each result is merged into the context with `dict.update`; a later step silently replaces an earlier value with the same key.
- **No transaction or compensation.** Steps run one by one; if step 3 fails, the effects of steps 1 and 2 stay.

Use `Pipe` for short, linear flows in scripts, jobs or prototypes where steps naturally share field names. For core business flows, write one command handler that calls `mediator.send` with typed messages: the type checker then follows every value, and a middleware can wrap the whole flow in one transaction.

## 5. Event-Driven Architecture (Event Bus)

PyLine Core includes a lightweight `EventBus` to decouple components and handle side-effects asynchronously without blocking the main execution.

Every event gets an `event_id` (UUID) and an `occurred_on` timestamp. `occurred_on` is a timezone-aware UTC datetime, so compare it with `datetime.now(timezone.utc)`, never with a naive `datetime.now()`.

### Subclass Subscription Support
The `EventBus` supports subclass propagation. This means if you subscribe a handler to a base event class (such as `BaseEvent`), it will automatically trigger for all published subclasses of that event type. This is the opposite of `HandlerMediator`, which resolves commands and queries by their exact class (see [Message Resolution](architecture.md#message-resolution)):

```python
from pyline import BaseEvent, EventHandler, EventBus
from dataclasses import dataclass
import asyncio

@dataclass(frozen=True, kw_only=True)
class UserCreatedEvent(BaseEvent):
    user_id: int
    name: str

# EmailNotificationHandler listens to UserCreatedEvent
class EmailNotificationHandler(EventHandler[UserCreatedEvent]):
    async def handle(self, event: UserCreatedEvent) -> None:
        print(f"Sending welcome email to User {event.user_id} ({event.name})")

# GeneralLogger listens to all system events inheriting from BaseEvent
class GeneralLogger(EventHandler[BaseEvent]):
    async def handle(self, event: BaseEvent) -> None:
        print(f"Logging event {event.event_id} of type {type(event).__name__}")

async def run_event_bus() -> None:
    bus = EventBus()
    bus.subscribe(UserCreatedEvent, EmailNotificationHandler())
    bus.subscribe(BaseEvent, GeneralLogger())  # Will also catch UserCreatedEvent!
    
    # Publish event (runs in the background)
    bus.publish(UserCreatedEvent(user_id=1, name="Alp"))
    
    # Gracefully shut down and wait for all background tasks
    await bus.shutdown()
```

### Typed Subscriptions

`subscribe` binds the event type to the handler, like `register_handler` on the mediator. A handler can be subscribed to the event it declares, to a subclass of it, or (for `EventHandler[BaseEvent]`) to anything. A wrong pair is a type error, and pyline also rejects it at subscription time with `IncompatibleHandlerError`:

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
from typing import Any

from pyline import BaseEvent, EventBus, EventHandler

async def report(event: BaseEvent, handler: EventHandler[Any], error: Exception) -> None:
    metrics.increment("event_handler_errors", tags={"handler": type(handler).__name__})

bus = EventBus(on_error=report)
```

`on_error` may be a plain or an async function. If it raises, that error is logged as well and the bus keeps running.

### Limits of `EventBus`

`EventBus` is an in-process, in-memory bus. `publish` starts one `asyncio` task per handler and returns at once (fire and forget):

- **Events can be lost.** Nothing is stored. If the process crashes, restarts or is killed before a handler finishes, the event is gone. `shutdown(timeout=...)` cancels the handlers still running when the timeout passes.
- **Handler errors stay inside the bus.** An exception in a handler is logged (logger `pyline.event_bus`) and passed to `on_error` if set: the publisher is not told, other handlers still run, and there is no retry.
- **No ordering.** Handlers of one event run concurrently; do not rely on the order of handlers or of events.
- **Needs a running event loop.** Call `publish` from async code on the event loop; from synchronous code or another thread it raises `EventBusError`, whether or not anyone subscribes.
- **Closed after `shutdown()`.** Events published afterwards are dropped with a warning (`bus.closed` is `True`). `bus.start()` opens it again and keeps the subscriptions, for example between tests that share the module-level `event_bus`.
- **Not part of the mediator.** Event handlers do not pass through `HandlerMediator` middlewares, so a transaction middleware does not cover them.

Use it for side effects that may be lost or repeated by hand: notifications, cache invalidation, metrics, logging. When an event must not be lost (an order is placed, a payment is taken), use a **transactional outbox**: write the event to an outbox table in the same database transaction as the state change, and let a separate relay publish it to a durable broker (or run the handlers) with retries. The handler must then be idempotent, because the relay can deliver an event more than once.
