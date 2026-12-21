# Welcome to PyLine Core

PyLine Core is a lightweight, typed Python micro-framework designed to simplify the implementation of the **Command Query Responsibility Segregation (CQRS)** pattern and **Pipeline Orchestration**.

## Why PyLine Core?

In implementation-heavy projects, logic often becomes scattered and difficult to test. PyLine Core provides a structured foundation that:

- **Decouples Logic**: Commands and Queries are separated from their execution logic.
- **Typed Messaging**: `send`, handlers and registrations are checked with `mypy --strict` (pipelines are the exception: their context is an untyped dict).
- **Middleware and Unit of Work**: Wrap every message with logging, caching or a transaction; repositories get the session, handlers stay free of it.
- **Simplifies Orchestration**: Pipelines chain commands and queries for short, linear flows.
- **Event-Driven Architecture**: In-memory, fire-and-forget `EventBus` with Publish/Subscribe and graceful shutdown, for side effects that may be lost.
- **Maintains Leaness**: Zero external runtime dependencies in the core package.

## Core Concepts

### Mediator Pattern
The `HandlerMediator` acts as a central post office. You register handlers for specific message types (Commands or Queries), and the mediator ensures they reach their destination.

### Middleware and Unit of Work
Middlewares wrap every `send` (logging, caching, transactions). The built-in `UnitOfWork` middleware opens a session per `send`, commits or rolls back, and lets repositories read it; handlers are created once and never see a session.

### Pipelines
The `Pipe` component allows you to define a sequence of steps. Each step can be a Command or a Query. The pipeline handles:
1. **Context Management**: A dictionary passed between steps; each run works on its own copy.
2. **Auto-Mapping**: Context keys are mapped to step parameters by name (not type-checked).
3. **Result Collection**: Step results are merged back into the context, and `run()` returns the final context.

A pipeline is not a transaction and gives up type checking between steps; see [Limits of `Pipe`](usage.md#limits-of-pipe).

### Event Bus (Publish/Subscribe)
The `EventBus` allows components to broadcast events (like `UserCreatedEvent`) to multiple background handlers asynchronously, decoupling side effects from your main business logic. It keeps nothing on disk: see [Limits of `EventBus`](usage.md#limits-of-eventbus) before using it for events that must not be lost.

## Navigation
- [Get Started](usage.md)
- [Architecture Deep-Dive](architecture.md)
- [API Reference](api.md)
