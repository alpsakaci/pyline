# Testing

<!-- docs-test: pytest -->

PyLine's pieces are plain objects created in one place, so tests build exactly what they need: a handler with fake dependencies, a fresh mediator, a unit of work over a fake session, an event bus of their own. The examples on this page form one test module and run with `pytest` on every change.

## Setup

Handlers are async, so the tests need [pytest-asyncio](https://pytest-asyncio.readthedocs.io/). With `asyncio_mode = "auto"`, every `async def test_...` runs on an event loop without a marker:

```toml
# pyproject.toml
[tool.pytest.ini_options]
asyncio_mode = "auto"
```

## The Code Under Test

A small piece of an application: registering a user writes to a repository inside a unit of work, publishes an event, and sends a welcome email after the commit.

```python
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import pytest

from pyline import (
    BaseEvent,
    Command,
    CommandHandler,
    EventBus,
    EventHandler,
    HandlerMediator,
    UnitOfWork,
)


@dataclass
class RegisterUser(Command):
    name: str


@dataclass(frozen=True, kw_only=True)
class UserRegistered(BaseEvent):
    name: str


@dataclass
class Session:
    """What the application's database session looks like to repositories."""
    added: list[str] = field(default_factory=list)


class UserRepository:
    def __init__(self, uow: UnitOfWork[Session]) -> None:
        self.uow = uow

    async def add(self, name: str) -> None:
        self.uow.current.added.append(name)


class Mailer:
    def __init__(self) -> None:
        self.sent: list[str] = []

    def welcome(self, name: str) -> None:
        self.sent.append(name)


class RegisterUserHandler(CommandHandler[RegisterUser]):
    def __init__(self, users: UserRepository, uow: UnitOfWork[Session], bus: EventBus, mailer: Mailer) -> None:
        self.users, self.uow, self.bus, self.mailer = users, uow, bus, mailer

    async def handle(self, command: RegisterUser) -> None:
        if not command.name:
            raise ValueError("name is required")
        await self.users.add(command.name)
        self.uow.after_commit(lambda: self.mailer.welcome(command.name))
        self.bus.publish(UserRegistered(name=command.name))
```

## A Fake Unit of Work

`UnitOfWork` takes any function returning an async context manager, so a test passes one that yields a fake session and records whether it committed or rolled back:

```python
class FakeDatabase:
    def __init__(self) -> None:
        self.committed: list[Session] = []
        self.rolled_back: list[Session] = []

    @asynccontextmanager
    async def begin(self) -> AsyncIterator[Session]:
        session = Session()
        try:
            yield session
        except BaseException:
            self.rolled_back.append(session)
            raise
        self.committed.append(session)
```

## A Fresh Mediator per Test

Build the application the way the composition root does, from fixtures. Each test gets new instances, so registrations, middlewares and subscriptions never leak between tests. Avoid the module-level `pyline.mediator` in code under test for the same reason.

```python
@dataclass
class App:
    mediator: HandlerMediator
    bus: EventBus
    db: FakeDatabase
    mailer: Mailer


@pytest.fixture
async def app() -> AsyncIterator[App]:
    db, mailer, bus = FakeDatabase(), Mailer(), EventBus()
    uow = UnitOfWork(db.begin)
    mediator = HandlerMediator(middlewares=[uow])
    mediator.register_handler(RegisterUser, RegisterUserHandler(UserRepository(uow), uow, bus, mailer))
    yield App(mediator, bus, db, mailer)
    await bus.shutdown()
```

## Testing a Command

Send the command and check what was committed. Rollbacks are tested the same way: the error propagates out of `send`, and the fake database shows the rolled-back session.

```python
async def test_register_user_commits_and_sends_welcome_mail(app: App) -> None:
    await app.mediator.send(RegisterUser("alp"))

    assert [s.added for s in app.db.committed] == [["alp"]]
    assert app.mailer.sent == ["alp"]  # after_commit ran


async def test_invalid_user_rolls_back_and_sends_nothing(app: App) -> None:
    with pytest.raises(ValueError, match="name is required"):
        await app.mediator.send(RegisterUser(""))

    assert app.db.committed == []
    assert len(app.db.rolled_back) == 1
    assert app.mailer.sent == []  # after_commit callbacks are dropped on rollback
```

A handler can also be tested without the mediator, by calling `handle` directly. Code that reads `uow.current` then needs a unit of work around it; going through `send` as above is usually simpler.

## Testing Events

`publish` only starts background tasks. Wait for them with `wait_for_completion()` before asserting. Event handler errors never reach the publisher, so collect them with `on_error` and fail the test on them; otherwise a broken handler only shows up in the log.

```python
class RecordingHandler(EventHandler[UserRegistered]):
    def __init__(self) -> None:
        self.names: list[str] = []

    async def handle(self, event: UserRegistered) -> None:
        self.names.append(event.name)


async def test_registration_publishes_event(app: App) -> None:
    recorder = RecordingHandler()
    app.bus.subscribe(UserRegistered, recorder)

    await app.mediator.send(RegisterUser("alp"))
    await app.bus.wait_for_completion()

    assert recorder.names == ["alp"]


async def test_event_handler_errors_are_reported() -> None:
    errors: list[Exception] = []

    def collect(event: BaseEvent, handler: EventHandler[Any], error: Exception) -> None:
        errors.append(error)

    class Broken(EventHandler[UserRegistered]):
        async def handle(self, event: UserRegistered) -> None:
            raise RuntimeError("mail server down")

    bus = EventBus(on_error=collect)
    bus.subscribe(UserRegistered, Broken())
    bus.publish(UserRegistered(name="alp"))
    await bus.wait_for_completion()

    assert [str(e) for e in errors] == ["mail server down"]
```

## Tips

- **Shared module-level `event_bus`:** after a test calls `shutdown()`, call `event_bus.start()` (in a fixture) so the next test can publish again; subscriptions are kept.
- **Type-check your tests:** handlers, `send` and `subscribe` are typed, so running `mypy --strict` on the test suite catches a test that sends the wrong message or expects the wrong result type.
- **Errors:** see [Errors and Logging](errors.md) for what each exception means.
