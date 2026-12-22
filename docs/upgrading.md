# Upgrading to 5.0

PyLine 5.0 removes what 4.x kept for backward compatibility: global instances, the implicit mediator of `Pipe`, and an exception hierarchy that reported a wrong handler as a missing one. It also completes the outbox protocol. Most applications change a few lines in their composition root.

## Build Your Own Instances

`pyline.mediator` and `pyline.event_bus` no longer exist. `from pyline import mediator` raises `ImportError`; `from pyline import event_bus` now imports the module, so `event_bus.publish(...)` raises `AttributeError`.

<!-- docs-test: skip (4.x code, shown for comparison) -->
```python
# 4.x
from pyline import event_bus, mediator

@mediator.register(CreateUser)
class CreateUserHandler(CommandHandler[CreateUser]): ...
```

Create them once, where the application is wired, and pass them on:

```python
from dataclasses import dataclass

from pyline import Command, CommandHandler, EventBus, HandlerMediator

mediator = HandlerMediator()
events = EventBus()

@dataclass
class CreateUser(Command):
    name: str

@mediator.register(CreateUser)
class CreateUserHandler(CommandHandler[CreateUser]):
    async def handle(self, command: CreateUser) -> None:
        print(f"creating {command.name}")

assert mediator.has_handler(CreateUser)
```

Tests that relied on the shared bus being restarted with `event_bus.start()` build a new `EventBus` per test instead.

## Pass `mediator=` to `Pipe`

`Pipe(name, context, steps)` without a mediator emitted a `DeprecationWarning` in 4.2; in 5.0 the argument is required:

```python
from pyline import Pipe

pipe = Pipe("Create", {"name": "alp"}, [CreateUser], mediator=mediator)
```

## `IncompatibleHandlerError` Is Not a `HandlerNotFoundError`

A handler of the wrong kind (registered for another message type, a query handler for a command, an event handler subscribed to another event) raises `IncompatibleHandlerError`, now a direct subclass of `PyLineError` and `TypeError`. Code that caught both cases with `except HandlerNotFoundError` should name both, or catch `PyLineError`:

```python
from pyline import HandlerNotFoundError, IncompatibleHandlerError, PyLineError

assert not issubclass(IncompatibleHandlerError, HandlerNotFoundError)
assert issubclass(IncompatibleHandlerError, (PyLineError, TypeError))
```

## Outbox Stores Implement `mark_failed`

`OutboxStore` has a fourth method. The relay calls it with the events whose handlers failed `max_attempts` times (10 by default, `OutboxRelay(max_attempts=...)`), so they no longer block the outbox. Set them aside so `pending` skips them, for example with a `failed_at` column:

```python
from collections.abc import Sequence
from uuid import UUID

class MyOutboxStore:
    def __init__(self) -> None:
        self.failed: set[UUID] = set()

    async def mark_failed(self, event_ids: Sequence[UUID]) -> None:
        self.failed.update(event_ids)  # and make pending() skip them
```

See [Durable Events](usage.md#durable-events-transactional-outbox) and the [recipe](recipes.md#durable-events-outbox).

## Checklist

- [ ] No `from pyline import mediator` or `event_bus` (search for `pyline import` and `pyline.mediator`).
- [ ] Every `Pipe(...)` passes `mediator=`.
- [ ] `except HandlerNotFoundError` clauses that also meant a wrong handler name `IncompatibleHandlerError`.
- [ ] Outbox stores implement `mark_failed`, and `pending` skips failed events.
- [ ] Pin `pyline-core>=5,<6`.
