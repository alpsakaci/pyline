# PyLine Core

[![CI](https://github.com/alpsakaci/pyline/actions/workflows/ci.yml/badge.svg)](https://github.com/alpsakaci/pyline/actions)
[![PyPI](https://img.shields.io/pypi/v/pyline-core.svg)](https://pypi.org/project/pyline-core/)
[![Docs](https://img.shields.io/badge/docs-alpsakaci.github.io%2Fpyline-indigo.svg)](https://alpsakaci.github.io/pyline/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/release/python-3100/)

A small, typed, async mediator for Python: commands and queries routed to their handlers through middlewares, with a unit of work for database transactions and an in-process event bus. **Documentation: [alpsakaci.github.io/pyline](https://alpsakaci.github.io/pyline/)**.

## Key Features

- **CQRS Implementation**: Strong separation between Commands (write) and Queries (read).
- **Mediator Pattern**: Decouple components with a centralized handler registration.
- **Middleware**: Wrap every command and query with logging, transactions or caching.
- **Unit of Work**: A built-in middleware opens a session per `send`, commits or rolls back; repositories read it, handlers never see it.
- **Pipeline Orchestration**: Run short sequences of commands and queries with a shared context, result mapping and required-parameter validation.
- **Event-Driven Architecture**: In-memory, fire-and-forget `EventBus` with Publish/Subscribe, subclass event propagation, and graceful shutdown.
- **Typed**: `send`, handlers and registrations are checked with `mypy --strict`; generic queries return their declared result type. Pipelines are the exception (untyped context).
- **Small**: No runtime dependencies; every example in this README and in the docs is run and type-checked in CI.

## Installation

```bash
pip install pyline-core
```

## Quick Start

### 1. Define Components and Register Handlers

Create a `HandlerMediator` and register each handler with `@mediator.handler`: the mediator reads the message type from the handler's base class (`CommandHandler[CreateUserCommand]`), so they cannot be mismatched. Define the expected return type for Queries by inheriting from `Query[TResult]`.

```python
from dataclasses import dataclass
from typing import Any

from pyline import Command, Query, CommandHandler, QueryHandler, HandlerMediator

mediator = HandlerMediator()

@dataclass
class CreateUserCommand(Command):
    name: str

@mediator.handler
class CreateUserCommandHandler(CommandHandler[CreateUserCommand]):
    async def handle(self, command: CreateUserCommand) -> None:
        print(f"Creating user: {command.name}")

@dataclass
class GetUserQuery(Query[dict[str, Any]]):
    name: str

@mediator.handler
class GetUserQueryHandler(QueryHandler[GetUserQuery, dict[str, Any]]):
    async def handle(self, query: GetUserQuery) -> dict[str, Any]:
        return {"id": 1, "name": query.name}
```

### 2. Execute Messages

```python
import asyncio

async def main() -> None:
    # mediator.send is typed: it returns None for Commands
    await mediator.send(CreateUserCommand(name="Alp"))

    # mediator.send knows GetUserQuery returns a dict
    user = await mediator.send(GetUserQuery(name="Alp"))
    print(user)

asyncio.run(main())
```

### 3. Add Middleware

Wrap every `send` call with cross-cutting logic (logging, transactions, caching). The first middleware is the outermost:

```python
from pyline import CallNext, Message

async def logging_middleware(component: Message, call_next: CallNext) -> Any:
    print(f"-> {type(component).__name__}")
    result = await call_next(component)
    print(f"<- {type(component).__name__}")
    return result

mediator.add_middleware(logging_middleware)
```

### 4. Unit of Work

Handlers are created once and never receive a database session. `UnitOfWork` is a middleware that opens one per `send` (commit on success, rollback on error); repositories read it through `uow.current`:

<!-- docs-test: skip (needs SQLAlchemy and a database; see the Unit of Work guide) -->
```python
from sqlalchemy.ext.asyncio import AsyncSession

from pyline import HandlerMediator, UnitOfWork

uow = UnitOfWork(session_factory.begin)  # e.g. SQLAlchemy async_sessionmaker

class SqlUserRepository:
    def __init__(self, uow: UnitOfWork[AsyncSession]) -> None:
        self.uow = uow

    async def add(self, user: User) -> None:
        self.uow.current.add(UserRow(name=user.name))

app_mediator = HandlerMediator(middlewares=[uow])
```

Nested sends join the same unit; other tasks (such as `EventBus` handlers) cannot use it. `uow.after_commit(callback)` defers work such as cache invalidation until the outermost unit has committed. See [Unit of Work](https://alpsakaci.github.io/pyline/usage/#unit-of-work-sessions-and-transactions).

### 5. Build Instances in One Place

PyLine has no global instances. Create your mediators and event bus once, in the composition root, and pass them on: tests get fresh, isolated instances and middlewares stay scoped to each. `has_handler()` and `registered_types()` show what is registered. See [Your Own Mediator Instance](https://alpsakaci.github.io/pyline/usage/#your-own-mediator-instance).

## Advanced: Pipeline Orchestration

Chain multiple commands and queries into a single workflow with shared context. Results from steps (dicts, dataclasses, objects with `__dict__` or `__slots__`) are automatically mapped and merged back into the context:

```python
from pyline import Pipe

pipe = Pipe(
    name="Registration Flow",
    context={"name": "John Doe"},
    steps=[CreateUserCommand, GetUserQuery],
    mediator=mediator,
)

# Returns the final context; the dict passed in is not changed.
# Raises a descriptive PipelineError if required context parameters are missing.
final_context = asyncio.run(pipe.run())
print(final_context["id"])
```

The context is a plain `dict`: steps are fed by field name and values are not type-checked. Use `Pipe` for short flows and scripts; for core business flows prefer one command handler that sends typed messages. See [Limits of `Pipe`](https://alpsakaci.github.io/pyline/usage/#limits-of-pipe).

## Event-Driven Architecture (Event Bus)

PyLine Core includes a lightweight `EventBus` supporting subclass propagation to decouple components and handle side-effects asynchronously:

```python
from pyline import BaseEvent, EventHandler, EventBus

@dataclass(frozen=True, kw_only=True)
class UserCreatedEvent(BaseEvent):
    user_id: int
    name: str

# EmailNotificationHandler listens specifically to UserCreatedEvent
class EmailNotificationHandler(EventHandler[UserCreatedEvent]):
    async def handle(self, event: UserCreatedEvent) -> None:
        print(f"Sending welcome email to User {event.user_id} ({event.name})")

# GeneralLogger listens to all events inheriting from BaseEvent
class GeneralLogger(EventHandler[BaseEvent]):
    async def handle(self, event: BaseEvent) -> None:
        print(f"Logging event {event.event_id} of type {type(event).__name__}")

async def publish_events() -> None:
    bus = EventBus()
    bus.subscribe(UserCreatedEvent, EmailNotificationHandler())
    bus.subscribe(BaseEvent, GeneralLogger())  # Will also trigger for UserCreatedEvent!
    
    # Publish event (runs in the background)
    bus.publish(UserCreatedEvent(user_id=1, name="Alp"))

    # Gracefully shut down and wait for all background tasks
    await bus.shutdown()

asyncio.run(publish_events())
```

`EventBus` is in-memory and fire-and-forget: if the process stops, pending events are lost, and handler errors are logged and passed to an optional `on_error` hook, never to the publisher. For events that must not be lost, `EventBus(unit_of_work=uow, outbox=store)` writes them to your database in the same transaction as the data and an `OutboxRelay` delivers them, at least once; you implement the four-method `OutboxStore` on any database. See [Durable Events](https://alpsakaci.github.io/pyline/usage/#durable-events-transactional-outbox) and [Limits of `EventBus`](https://alpsakaci.github.io/pyline/usage/#limits-of-eventbus).

## Documentation

[alpsakaci.github.io/pyline](https://alpsakaci.github.io/pyline/): [Getting Started](https://alpsakaci.github.io/pyline/getting-started/), [Usage Guide](https://alpsakaci.github.io/pyline/usage/), [Testing](https://alpsakaci.github.io/pyline/testing/), [FastAPI and SQLAlchemy recipe](https://alpsakaci.github.io/pyline/recipes/), [AI Agents](https://alpsakaci.github.io/pyline/ai-agents/), [Errors and Logging](https://alpsakaci.github.io/pyline/errors/), [API Reference](https://alpsakaci.github.io/pyline/api/) and the [Changelog](https://alpsakaci.github.io/pyline/changelog/).

## Contributing

Contributions are welcome! Please see [CONTRIBUTING.md](https://github.com/alpsakaci/pyline/blob/main/CONTRIBUTING.md) for local development setup and standards.

## License

MIT. See [LICENSE](https://github.com/alpsakaci/pyline/blob/main/LICENSE) for details.
