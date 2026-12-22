# PyLine Core

PyLine Core is a small, typed, async mediator for Python. Your code sends commands and queries; PyLine routes each one to its handler through a chain of middlewares, with a unit of work for database transactions and an in-process event bus for side effects.

```bash
pip install pyline-core
```

```python
import asyncio
from dataclasses import dataclass

from pyline import HandlerMediator, Query, QueryHandler


@dataclass
class Greet(Query[str]):
    name: str


class GreetHandler(QueryHandler[Greet, str]):
    async def handle(self, query: Greet) -> str:
        return f"Hello, {query.name}!"


mediator = HandlerMediator()
mediator.register_handler(Greet, GreetHandler())

print(asyncio.run(mediator.send(Greet("Alp"))))  # Hello, Alp!  (typed as str)
```

## Why PyLine Core?

- **One way in.** Callers depend on the mediator, not on dozens of handlers. Handlers are plain classes with their dependencies in the constructor, easy to test in isolation.
- **Typed end to end.** `send` returns the result type the query declares, and a handler wired to the wrong message is a `mypy --strict` error and a registration error.
- **Middleware.** Logging, metrics, caching and transactions wrap every message in one place.
- **Unit of work.** A built-in middleware opens a database session per message, commits or rolls back, and runs `after_commit` callbacks; repositories read the session, handlers never see it.
- **Events.** An in-process `EventBus` runs side effects in the background, with typed subscriptions and an error hook. It is not durable: see its [limits](usage.md#limits-of-eventbus).
- **Small.** No runtime dependencies, about a thousand lines of code, 100% test coverage.

## Core Concepts

| Concept | What it is |
|---|---|
| Command | A request to change state. One handler, returns nothing. |
| Query | A request for data, `Query[TResult]`. One handler, returns `TResult`. |
| `HandlerMediator` | Routes each message to its handler through the middlewares. |
| Middleware | An async function around every `send`: `(message, call_next)`. |
| `UnitOfWork` | A middleware that runs each `send` in a transaction. |
| Event, `EventBus` | Something that happened; any number of handlers react in the background. |
| `Pipe` | Runs a sequence of messages over a shared dict, for scripts and short flows. |

## Where to Go Next

- [Getting Started](getting-started.md): install and build a first application step by step.
- [Usage Guide](usage.md): every feature in detail.
- [Testing](testing.md): test handlers, transactions and events.
- [Integration Recipe](recipes.md): FastAPI and SQLAlchemy.
- [AI Agents](ai-agents.md): the guide that ships with the package for coding agents.
- [Errors and Logging](errors.md): what each error means and what PyLine logs.
- [Architecture](architecture.md): the design decisions.
- [API Reference](api.md) and [Changelog](changelog.md).
