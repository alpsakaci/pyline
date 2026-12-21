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
from pyline import Query
from dataclasses import dataclass

@dataclass
class GetUserQuery(Query[dict]):
    user_id: int
```

## 2. Implementing Handlers

Handlers contain the actual business logic. Query handlers inherit from `QueryHandler[TQuery, TResult]`.

```python
from pyline import CommandHandler, QueryHandler

class RegisterUserHandler(CommandHandler):
    async def handle(self, command: RegisterUserCommand) -> None:
        # DB logic here...
        print(f"User {command.username} registered.")

class GetUserHandler(QueryHandler[GetUserQuery, dict]):
    async def handle(self, query: GetUserQuery) -> dict:
        # DB retrieval here...
        return {"id": query.user_id, "username": "alp"}
```

## 3. Using the Mediator

The mediator is the bridge between your messages and handlers. You can register handlers either by decorating them with `@mediator.register` or registering them manually.

### Decorator Registration (Recommended)

```python
from pyline import mediator

@mediator.register(RegisterUserCommand)
class RegisterUserHandler(CommandHandler):
    async def handle(self, command: RegisterUserCommand) -> None:
        pass

@mediator.register(GetUserQuery)
class GetUserHandler(QueryHandler[GetUserQuery, dict]):
    async def handle(self, query: GetUserQuery) -> dict:
        return {"id": query.user_id}
```

### Dependency Injection via Decorator

Dependencies (such as repositories, services, or configurations) can be passed directly into `@mediator.register(...)` as positional or keyword arguments. They will be passed to the handler's constructor:

```python
user_repo = UserRepository()

@mediator.register(RegisterUserCommand, repository=user_repo)
class RegisterUserHandler(CommandHandler):
    def __init__(self, repository: UserRepository):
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

### Your Own Mediator Instance

`from pyline import mediator` is a module-level instance shared by the whole process; it stays for small scripts and backward compatibility. Applications should create their own `HandlerMediator` in one place (the composition root) and pass it on:

- **Isolation:** each test builds a fresh mediator, so registrations and middlewares never leak between tests.
- **Separate chains:** middlewares belong to an instance, so commands and queries can use different chains (for example a transaction only around commands) with two mediators.
- **Inspection:** `has_handler(SomeCommand)` and `registered_types()` tell what is registered. `register_handler` silently replaces an existing handler; check `has_handler` first if a duplicate registration should be an error.

```python
from pyline import HandlerMediator

def build_mediator(user_repo: UserRepository) -> HandlerMediator:
    mediator = HandlerMediator(middlewares=[logging_middleware])
    for message, handler in [
        (RegisterUserCommand, RegisterUserHandler(repository=user_repo)),
        (GetUserQuery, GetUserHandler()),
    ]:
        if mediator.has_handler(message):
            raise RuntimeError(f"{message.__name__} is registered twice")
        mediator.register_handler(message, handler)
    return mediator
```

### Execution

```python
async def run():
    # mediator.send is fully typed and knows RegisterUserCommand returns None
    await mediator.send(RegisterUserCommand("alp", "alp@example.com"))
    
    # mediator.send is fully typed and knows GetUserQuery returns a dict
    user = await mediator.send(GetUserQuery(1))
```
```

### Middleware

Middlewares wrap every `send` call, for both commands and queries. Use them for cross-cutting concerns such as logging, transactions or caching. A middleware is any async callable taking the message and `call_next`:

```python
import time
from pyline import Command, HandlerMediator

async def logging_middleware(component, call_next):
    started = time.perf_counter()
    try:
        return await call_next(component)
    finally:
        elapsed = (time.perf_counter() - started) * 1000
        print(f"{type(component).__name__} took {elapsed:.1f} ms")

class TransactionalMiddleware:
    def __init__(self, unit_of_work):
        self.unit_of_work = unit_of_work

    async def __call__(self, component, call_next):
        if not isinstance(component, Command):  # queries skip the transaction
            return await call_next(component)
        async with self.unit_of_work:
            return await call_next(component)

mediator = HandlerMediator(middlewares=[logging_middleware])
mediator.add_middleware(TransactionalMiddleware(unit_of_work))
```

- **Order:** the first middleware is the outermost. Here logging runs first and measures the transaction too.
- **Control:** a middleware can change the result, raise, or return without calling `call_next` (for example a cache hit).
- **Errors:** `HandlerNotFoundError` for an unregistered message is raised before any middleware runs.

`add_middleware` returns its argument, so it also works as a decorator: `@mediator.add_middleware`.

## 4. Advanced Pipelines

Pipelines are the most powerful feature of PyLine. They allow you to chain multiple steps.

```python
from pyline.pipe import Pipe

pipe = Pipe(
    name="Full Registration Flow",
    context={"username": "new_user", "email": "new@site.com"},
    steps=[
        RegisterUserCommand,
        GetUserQuery # Assume this takes username from context
    ]
)

await pipe.run()
```

### Automatic Result Propagation
If a step returns a result, it is automatically merged into the pipeline's `context`. Subsequent steps can then use these new values. The result can be of the following types:
- A dictionary (`dict`)
- A dataclass (safely serialized)
- Any standard Python object containing `__dict__`
- Any memory-optimized Python object using `__slots__`

If a step returns any other type or if required arguments for a step are missing from the `context`, a `PipelineError` will be fırst raised to help you debug quickly.

## 5. Event-Driven Architecture (Event Bus)

PyLine Core includes a lightweight `EventBus` to decouple components and handle side-effects asynchronously without blocking the main execution.

### Subclass Subscription Support
The `EventBus` supports subclass propagation. This means if you subscribe a handler to a base event class (such as `BaseEvent`), it will automatically trigger for all published subclasses of that event type:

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

async def run_event_bus():
    bus = EventBus()
    bus.subscribe(UserCreatedEvent, EmailNotificationHandler())
    bus.subscribe(BaseEvent, GeneralLogger())  # Will also catch UserCreatedEvent!
    
    # Publish event (runs in the background)
    bus.publish(UserCreatedEvent(user_id=1, name="Alp"))
    
    # Gracefully shut down and wait for all background tasks
    await bus.shutdown()
```
