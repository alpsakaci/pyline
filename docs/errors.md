# Errors and Logging

PyLine's own errors point at a programming mistake: a missing registration, a handler wired to the wrong message, code that runs outside a unit of work. They are meant to fail a test or the application's startup, not to be caught and handled at runtime. Errors raised by your handlers pass through `send` unchanged.

## Exceptions

Every PyLine exception derives from `PyLineError`, so `except PyLineError` catches all of them.

| Exception | Also a | Raised by | Means |
|---|---|---|---|
| `HandlerNotFoundError` | | `send` | No handler is registered for the message's exact class. |
| `IncompatibleHandlerError` | `PyLineError`, `TypeError` | `register_handler`, `@register`, `send`, `EventBus.subscribe` | A handler cannot handle the message or event it is wired to. |
| `NoActiveUnitOfWorkError` | | `UnitOfWork.current`, `UnitOfWork.after_commit` | Called outside a unit of work owned by the current task. |
| `EventBusError` | `RuntimeError` | `EventBus.publish` | No running event loop. |
| `PipelineError` | | `Pipe.run` | A step cannot be built from the context, or returned an unusable result. |

The examples below trigger each error; they run on every change, so the messages shown are the real ones.

```python
import asyncio
from dataclasses import dataclass

from pyline import (
    BaseEvent,
    Command,
    CommandHandler,
    EventBus,
    EventBusError,
    EventHandler,
    HandlerMediator,
    HandlerNotFoundError,
    IncompatibleHandlerError,
    NoActiveUnitOfWorkError,
    Pipe,
    PipelineError,
    PyLineError,
    Query,
    QueryHandler,
    UnitOfWork,
)


@dataclass
class CreateUser(Command):
    name: str


@dataclass
class CreateAdmin(CreateUser):
    pass


@dataclass
class CountUsers(Query[int]):
    pass


class CreateUserHandler(CommandHandler[CreateUser]):
    async def handle(self, command: CreateUser) -> None:
        pass


mediator = HandlerMediator()
mediator.register_handler(CreateUser, CreateUserHandler())
```

### HandlerNotFoundError

`send` resolves a message by its exact class. A subclass of a registered message needs its own registration; when a base class has a handler, the message says so:

```python
async def send_unregistered() -> None:
    try:
        await mediator.send(CreateAdmin("root"))
    except HandlerNotFoundError as error:
        assert str(error) == (
            "No handler registered for CreateAdmin. A handler is registered for its base class "
            "CreateUser, but handlers are resolved by exact type: register one for CreateAdmin "
            "(the base's handler may serve it)"
        )
    else:
        raise AssertionError("expected HandlerNotFoundError")

asyncio.run(send_unregistered())
```

**Fix:** register a handler for that class, for example `mediator.register_handler(CreateAdmin, CreateUserHandler())`. To catch missing registrations at startup instead of on the first request, check `mediator.has_handler(...)` for every message your application sends, in a test.

### IncompatibleHandlerError

A handler is wired to something it cannot handle. It has four sources:

1. **Wrong message type at registration.** A handler that declares its message type (`CommandHandler[CreateUser]`) is registered for a type that is not that one or a subclass of it.
2. **Wrong result type at registration.** A query handler declares a result the query does not accept (`QueryHandler[CountUsers, str]` for a `Query[int]`).
3. **Wrong kind on `send`.** A bare (undeclared) handler of the other kind is registered: a query handler for a command, or the reverse.
4. **Wrong event at subscription.** `EventBus.subscribe` gets a handler declared for another event (`EventHandler[UserCreated]` for `OrderPlaced`), or for a subclass subscribed to its base.

Type checkers catch 1 (with `register_handler`) and 4 before the code runs. Case 2 cannot be expressed in Python's type system, so it is caught only at registration, as below; the runtime checks also cover the `@register` decorator and untyped code.

```python
class CountUsersAsText(QueryHandler[CountUsers, str]):
    async def handle(self, query: CountUsers) -> str:
        return "42"

try:
    mediator.register_handler(CountUsers, CountUsersAsText())  # passes mypy, fails here
except IncompatibleHandlerError as error:
    assert str(error) == "CountUsersAsText returns str, but CountUsers is a Query[int]"
else:
    raise AssertionError("expected IncompatibleHandlerError")
```

It is a `TypeError`, not a `HandlerNotFoundError` (it was one before 5.0): a handler exists, but it is the wrong one.

### NoActiveUnitOfWorkError

`uow.current` and `uow.after_commit` work only inside a `send` that runs through the `UnitOfWork` middleware, in the task that called `send`. Event handlers, `asyncio.gather` children and `asyncio.to_thread` run in other tasks or threads, so they get this error too: a session must not be shared between concurrent tasks.

```python
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

class Session:
    pass

@asynccontextmanager
async def begin() -> AsyncIterator[Session]:
    yield Session()

uow = UnitOfWork(begin)

try:
    uow.current  # not inside a send
except NoActiveUnitOfWorkError as error:
    assert str(error) == (
        "No active unit of work: read it from code run by HandlerMediator.send "
        "with this UnitOfWork as middleware, in the same task"
    )
else:
    raise AssertionError("expected NoActiveUnitOfWorkError")
```

**Fix:** read the session only from code that a `send` runs (repositories called by handlers). An event handler that writes to the database sends a command, which opens its own unit of work.

### EventBusError

`publish` needs a running event loop, because it starts the handlers as tasks on it. From synchronous code or another thread it raises `EventBusError` (also a `RuntimeError`), whether or not anyone subscribes:

```python
@dataclass(frozen=True, kw_only=True)
class UserCreated(BaseEvent):
    name: str

try:
    EventBus().publish(UserCreated(name="alp"))  # no running loop here
except EventBusError as error:
    assert str(error) == (
        "Cannot publish UserCreated: no running event loop. "
        "Call publish from async code running on the event loop."
    )
else:
    raise AssertionError("expected EventBusError")
```

A closed bus (after `shutdown()`) does not raise: it logs a warning and drops the event, so handlers that publish while the application shuts down do not fail. `bus.start()` opens it again.

### PipelineError

`Pipe.run` raises it when a step is not a dataclass, when a required field of a step is missing from the context, and when a step returns something that cannot be merged into the context (not a dict, dataclass, or object with `__dict__` or `__slots__`). Errors raised by the step's handler propagate unchanged.

```python
pipe = Pipe("signup", context={}, steps=[CreateUser], mediator=mediator)

try:
    asyncio.run(pipe.run())
except PipelineError as error:
    assert str(error) == "Step 'CreateUser' is missing required parameters in context: name"
else:
    raise AssertionError("expected PipelineError")
```

### Catching Everything

```python
errors: tuple[type[PyLineError], ...] = (
    HandlerNotFoundError, IncompatibleHandlerError, NoActiveUnitOfWorkError, EventBusError, PipelineError,
)
assert all(issubclass(error, PyLineError) for error in errors)
```

## Logging

PyLine logs with the standard `logging` module, under the `pyline` logger, and never configures handlers itself. Configure the level per logger:

```python
import logging

logging.getLogger("pyline").setLevel(logging.WARNING)       # warnings and errors only
logging.getLogger("pyline.pipe").setLevel(logging.INFO)     # step-by-step pipeline progress
```

| Logger | Level | When |
|---|---|---|
| `pyline.event_bus` | `ERROR` | An event handler raised (with traceback), or `on_error` itself raised. |
| `pyline.event_bus` | `WARNING` | An event was published to a closed bus and dropped, or `deliver` was called on a closed bus (the outbox event stays pending); `shutdown(timeout=...)` expired and running handlers are cancelled. |
| `pyline.event_bus` | `INFO` | Shutdown progress: waiting for handlers, all done, remaining handlers cancelled. |
| `pyline.event_bus` | `DEBUG` | Each handler run. |
| `pyline.unit_of_work` | `ERROR` | An `after_commit` callback raised (with traceback). The data is committed; the other callbacks still run. |
| `pyline.outbox` | `ERROR` | An event failed `max_attempts` deliveries and was set aside with `mark_failed`; or a store method raised inside `OutboxRelay.run` (with traceback) and the pass is retried after `interval`. |
| `pyline.pipe` | `INFO` | A pipeline started, each step started and finished, the pipeline finished. |

`HandlerMediator` does not log: errors from `send` reach the caller, and a middleware is the place to log every message (see [Middleware](usage.md#middleware)).

Event handler errors are only logged unless the bus has an `on_error` hook; in production, pass one that reports to your error tracker or metrics (see [Handling Handler Errors](usage.md#handling-handler-errors)).
