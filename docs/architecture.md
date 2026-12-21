# Architecture & Patterns

PyLine Core is built on proven software engineering patterns to ensure maintainability and testability at scale.

## Command Query Responsibility Segregation (CQRS)

By separating "writes" (Commands) from "reads" (Queries), PyLine allows you to optimize each path independently. 

- **Commands**: Encapsulate the "what" and "how" of state changes.
- **Queries**: Encapsulate the "what" of data retrieval.

## The Mediator Pattern

The `HandlerMediator` centralizes communication. Instead of components depending on dozens of handlers, they only depend on the `mediator`. This reduces coupling and makes it trivial to swap handler implementations without changing the call site.

### Message Resolution

Commands and queries are point-to-point, events are broadcast, and the two follow different rules on purpose:

- **`HandlerMediator` resolves by exact class.** A command or query has exactly one handler, chosen by `type(message)`; a handler registered for a base class is not used for a subclass, which raises `HandlerNotFoundError` (the message names the base that has a handler). A subclass usually adds fields or meaning; routing it silently to the base's handler would ignore them. To reuse the base's handler, register it for the subclass too: one line, and visible.
- **`EventBus` delivers by `isinstance`.** An event is a fact that any number of subscribers may react to, so a handler subscribed to a base event (even `BaseEvent`) receives every subclass. Subscribing to a base class is how you say "all of these".

## Middleware

Every `send` passes through the mediator's middleware chain before it reaches the handler. The first middleware is the outermost. The chain belongs to a mediator instance, so a command bus and a query bus can use different chains.

## Unit of Work

Handlers and repositories are created once, at startup, and never receive a database session. The `UnitOfWork` middleware opens one unit (for example a SQLAlchemy session and transaction) per `send`, commits when the handler returns and rolls back when it raises. Repositories read the session through `uow.current`, which is bound to the task running the `send`: nested sends join the same unit, other tasks cannot use it. See [Unit of Work](usage.md#unit-of-work-sessions-and-transactions).

## Pipeline Orchestration

The `Pipe` component implements a sequential orchestration pattern: it runs a list of command and query classes in order, feeding each from a shared context. It fits short, linear flows in scripts, jobs and prototypes. It is not a transaction: if a step fails, the effects of earlier steps stay. Each step is its own `send`, so with a `UnitOfWork` middleware each step commits on its own. For core business flows, one command handler that sends typed messages is the better fit (see [Limits of `Pipe`](usage.md#limits-of-pipe)).

### Context Isolation
Each `run()` starts from a copy of the initial `context` and returns its own final context. The caller's dict is never changed, and runs of the same `Pipe`, one after another or concurrently, do not interfere with each other.

### Parameter Mapping Strategy
PyLine uses Python's `dataclasses.fields` to inspect the requirements of each step and extracts the context keys with matching names. This avoids passing every parameter through a chain of functions by hand, at a price: the mapping is by name only and values are not type-checked, so a renamed field or a wrong value type shows up at runtime, not in the type checker.

## Event-Driven Architecture (Publish/Subscribe)

The `EventBus` provides a mechanism for decoupling components via asynchronous events. 

### Background Execution
When an event is published via `bus.publish()`, registered `EventHandler`s are executed in background tasks using `asyncio.create_task()`. Publishing never blocks the main execution flow, which suits side effects like sending emails or tracking metrics. The bus is in memory and fire-and-forget: handler errors are logged and passed to an optional `on_error` hook, not raised to the publisher, and there is no retry.

### Graceful Shutdown
The event bus tracks pending background tasks and provides a `shutdown()` method to "drain" them, with an optional timeout. Without a timeout it waits for every pending handler; with one, the handlers still running when it expires are cancelled. Nothing is persisted, so events whose handlers have not finished are lost if the process crashes or is killed. Events that must not be lost need a transactional outbox (see [Limits of `EventBus`](usage.md#limits-of-eventbus)).

## Type Safety & Overloads

PyLine uses Python's typing system on the mediator and event bus paths and is checked with `mypy --strict`:
- `mediator.send` uses `@overload`: sending a `Command` returns `None`, sending a `Query[TResult]` returns `TResult`.
- Handlers are generic in their message: `CommandHandler[TCommand]`, `QueryHandler[TQuery, TResult]`.
- `register_handler` binds the message type to the handler, so a wrong pair is a type error; the `@register` decorator is checked at registration time instead.
- `EventBus.subscribe` binds the event type to an `EventHandler[TEvent]` the same way, and rejects a wrong pair at subscription time too.
- Registration also rejects a query handler whose declared result the query does not accept (`QueryHandler[CountOrders, str]` for a `Query[int]`). Type checkers cannot express this, so it is checked at registration, not by mypy.

A type checker then catches wrong messages, results and registrations before the code runs, and registration catches the rest at startup. One place is not covered: a `Pipe` passes values through an untyped `dict`.
