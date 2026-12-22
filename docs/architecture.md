# Architecture & Patterns

This page explains the patterns PyLine is built on and the decisions behind its behaviour: why it works the way it does, where the [Usage Guide](usage.md) shows how.

## Overview

PyLine has two paths. Commands and queries are **point-to-point**: one message, one handler, a result for the caller. Events are **broadcast**: any number of handlers react in the background, and the publisher does not wait. Both paths run through a middleware chain, and one `UnitOfWork` can serve both.

```mermaid
flowchart LR
    caller([Caller]) -->|send| M[HandlerMediator]
    M --> MW1[Middleware] --> UOW1[UnitOfWork] --> H[Handler]
    H --> R[(Repository<br/>reads uow.current)]
    H -. publish .-> B[EventBus]
    UOW1 -. commit .-> B
    UOW1 -. before commit .-> O[(Outbox table)]
    O --> RL[OutboxRelay] -->|deliver| B
    B --> EM1[Event middleware] --> UOW2[UnitOfWork] --> EH1[Event handler]
    B --> EM2[Event middleware] --> UOW3[UnitOfWork] --> EH2[Event handler]
```

1. `send` runs the mediator's middlewares, outermost first; the `UnitOfWork` middleware opens a transaction, and the handler does its work through repositories.
2. An event published by the handler is held by the bus until that transaction commits (`EventBus(unit_of_work=uow)`), and dropped if it rolls back.
3. After the commit, each subscribed handler runs in its own task, through the bus's event middlewares; with the `UnitOfWork` among them, each in its own transaction.

## Command Query Responsibility Segregation (CQRS)

Writes (commands) and reads (queries) are separate messages with separate handlers, so each path can be optimized on its own: a command bus with a transaction, a query bus reading from a replica, each a `HandlerMediator` with its own middlewares.

- **Commands** change state and return nothing. A caller that needs the new entity's id generates it and passes it in (see the [recipe](recipes.md)).
- **Queries** return data, typed by `Query[TResult]`, and change nothing.

## The Mediator Pattern

The `HandlerMediator` centralizes communication. Instead of depending on dozens of handlers, callers depend on the mediator and the message types. Handlers can be replaced, decorated by middlewares, or tested on their own without touching the callers.

### Message Resolution

Commands and queries are point-to-point, events are broadcast, and the two follow different rules on purpose:

- **`HandlerMediator` resolves by exact class.** A command or query has exactly one handler, chosen by `type(message)`; a handler registered for a base class is not used for a subclass, which raises `HandlerNotFoundError` (the message names the base that has a handler). A subclass usually adds fields or meaning; routing it silently to the base's handler would ignore them. To reuse the base's handler, register it for the subclass too: one line, and visible.
- **`EventBus` delivers by `isinstance`.** An event is a fact that any number of subscribers may react to, so a handler subscribed to a base event (even `BaseEvent`) receives every subclass. Subscribing to a base class is how you say "all of these".

## Middleware

Every `send` passes through the mediator's middleware chain before it reaches the handler, and every event handler run passes through the bus's event middleware chain. Both chains have the same shape, `(message, call_next)`, and the first middleware is the outermost. A chain belongs to an instance, so a command bus, a query bus and an event bus can each have their own.

## Unit of Work

Handlers and repositories are created once, at startup, and never receive a database session. The `UnitOfWork` middleware opens one unit (for example a SQLAlchemy session and transaction) per `send`, commits when the handler returns and rolls back when it raises. Repositories read the session through `uow.current`, which is bound to the task running the `send`: nested sends join the same unit, other tasks cannot use it. Work that must wait for the commit (cache invalidation, notifications) is registered with `uow.after_commit` and runs only after the outermost unit commits. See [Unit of Work](usage.md#unit-of-work-sessions-and-transactions).

The same `UnitOfWork` instance is also an event middleware, and the event bus can wait for its commits, which ties the two paths together without either depending on the other's internals.

## Event Pipeline

The `EventBus` decouples side effects from the code that causes them.

### Background Execution
When an event is published, each subscribed handler runs in a background task created with `asyncio.create_task()`. Publishing never blocks the publisher, which suits side effects like sending emails or tracking metrics. Handler errors are logged and passed to an optional `on_error` hook, not raised to the publisher, and there is no retry.

### Events After Commit
With `EventBus(unit_of_work=uow)`, an event published inside a unit of work is registered as an `after_commit` callback instead of being dispatched: it reaches its handlers only once the outermost unit commits, and never if it rolls back. Outside a unit, it is dispatched at once. This makes "publish from the handler" safe by default: a handler cannot announce a change that did not happen, and event handlers can read what was committed.

### Transactional Outbox
With `EventBus(unit_of_work=uow, outbox=store)`, an event published inside a unit is written to the store by a `before_commit` callback: inside the same transaction as the data, so both commit or neither does. An `OutboxRelay` reads pending events, delivers them with `EventBus.deliver` (which waits for the handlers) and marks them dispatched; it is woken by the commit and also polls, so events left by a stopped process are delivered on the next start. Delivery is at least once and handlers must be idempotent; failed events are retried with exponential backoff without holding up the others, and an event that keeps failing is set aside after `max_attempts` (`mark_failed`).

`OutboxStore` is a protocol of four methods that the application implements on its own database. PyLine opens no connection, defines no table and chooses no serialization format: it keeps no runtime dependencies, and any storage that can write the event atomically with the data fits. See [Durable Events](usage.md#durable-events-transactional-outbox).

### Graceful Shutdown
The bus tracks its background tasks and `shutdown()` drains them, with an optional timeout after which the handlers still running are cancelled. Without an outbox nothing is persisted, so events whose handlers have not finished are lost if the process crashes or is killed.

## Pipeline Orchestration

The `Pipe` component runs a list of command and query classes in order, feeding each from a shared context. It fits short, linear flows in scripts, jobs and prototypes. It is not a transaction: if a step fails, the effects of earlier steps stay. Each step is its own `send`, so with a `UnitOfWork` middleware each step commits on its own. For core business flows, one command handler that sends typed messages is the better fit (see [Limits of `Pipe`](usage.md#limits-of-pipe)).

### Context Isolation
Each `run()` starts from a copy of the initial `context` and returns its own final context. The caller's dict is never changed, and runs of the same `Pipe`, one after another or concurrently, do not interfere with each other.

### Parameter Mapping Strategy
PyLine uses Python's `dataclasses.fields` to inspect the requirements of each step and extracts the context keys with matching names. This avoids passing every parameter through a chain of functions by hand, at a price: the mapping is by name only and values are not type-checked, so a renamed field or a wrong value type shows up at runtime, not in the type checker.

## Type Safety & Overloads

PyLine uses Python's typing system on the mediator and event bus paths and is checked with `mypy --strict`:

- `mediator.send` uses `@overload`: sending a `Command` returns `None`, sending a `Query[TResult]` returns `TResult`.
- Handlers are generic in their message: `CommandHandler[TCommand]`, `QueryHandler[TQuery, TResult]`, `EventHandler[TEvent]`.
- `add_handler(handler)` and `@mediator.handler` read the message type from the handler itself, so there is no pair to get wrong; `register_handler(type, handler)` binds the two for type checkers, and `@register(type)` is checked when it runs.
- `EventBus.subscribe` binds the event type to an `EventHandler[TEvent]` the same way, and rejects a wrong pair at subscription time too.
- Registration also rejects a query handler whose declared result the query does not accept (`QueryHandler[CountOrders, str]` for a `Query[int]`). Type checkers cannot express this, so it is checked at registration, not by mypy.
- Middlewares and event middlewares are protocols with positional parameters, so plain functions and classes fit them under any parameter names.

A type checker then catches wrong messages, results and registrations before the code runs, and registration catches the rest at startup. `Pipe` passes values through a `dict`, which type checkers cannot follow; `Pipe.check()` follows the fields of declared results instead, before any step runs, and values are checked against field types as each step starts.

## Design Decisions

| Decision | Why | Rejected alternative |
|---|---|---|
| Commands and queries resolve by exact class; events by `isinstance`. | A message has one intended handler and a subclass usually adds meaning; an event is a fact many may react to. | Falling back along the class hierarchy for messages: silently routes a subclass to a handler that ignores what it adds. |
| Middleware chains belong to an instance, not to message types. | Separate buses (commands, queries, events) are the unit of configuration; a middleware that cares about types checks with `isinstance`. | Registering middlewares per message type: more API, and the same effect with a second mediator. |
| Handlers and repositories are created once; the session comes from the unit of work. | Lifetimes stay simple (everything is built at startup), handlers stay free of infrastructure, and the transaction boundary is in one place. | A handler factory per `send`: pushes per-request lifetimes through every handler and every registration. |
| The unit of work is bound to the task that called `send`. | A session must not be used concurrently; event handlers, `gather` children and threads must open their own. | Plain context propagation: child tasks would share and outlive the session. |
| Events published in a unit are dispatched after commit. | Handlers never react to changes that were rolled back, and can read what was committed. | Dispatching at once: correct only if every publisher remembers `after_commit`. |
| Event handlers get their own middleware chain, and `UnitOfWork` fits both chains. | Logging, metrics and transactions apply to event handlers the same way, without coupling the bus to the mediator. | Sending events through the mediator: mixes point-to-point and broadcast semantics. |
| No global instances: every `HandlerMediator` and `EventBus` is built by the application (removed in 5.0, after a deprecation in 4.2). | Hidden global state makes tests leak and wiring invisible; a `Pipe` or a bus that silently used a global could run against the wrong registrations. | Keeping module-level instances for scripts: one line (`HandlerMediator()`) saves nothing and teaches the pattern applications must not use. |
| The outbox is a protocol the application implements; PyLine runs the flow (write before commit, relay, retry). | PyLine stays free of runtime dependencies and of any database; the store is a few lines on the storage the application already has, SQL or not. | Shipping a SQLAlchemy (or other) outbox: ties every user to one library and its versions. |
| PyLine's errors signal programming mistakes; handler errors pass through unchanged. | Mistakes should fail tests or startup; business errors belong to the application. | Wrapping handler errors in a PyLine type: hides the application's own exceptions from its callers. |
