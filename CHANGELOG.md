# Changelog

All notable changes to this project will be documented in this file.

## [5.2.0] - 2026-12-23
### Added
- `pyline/AGENTS.md`: a guide for AI coding agents in projects that use PyLine (rules, a complete example, surprising behaviour, errors, testing), shipped in the package so it matches the installed version. The [AI Agents](https://alpsakaci.github.io/pyline/ai-agents/) page shows it and how to point an agent at it.
- `AGENTS.md` (and `CLAUDE.md`, which imports it) at the repository root, for agents working on PyLine itself.

## [5.1.0] - 2026-12-22
### Added
- `HandlerMediator.add_handler(handler)`: registers a handler for the message type it declares (`CommandHandler[CreateUser]` → `CreateUser`), so the two cannot be mismatched; `IncompatibleHandlerError` for a handler that declares none.
- `@mediator.handler`: class decorator that creates the handler and registers it like `add_handler`; the decorated class keeps its own type.
- `Pipe.check()`: verifies, without sending anything, that each step's required fields come from the initial context or from the declared result (dataclass or `TypedDict`) of an earlier query. `run()` calls it first, so a mis-wired pipe fails before any step runs.
- `OutboxRelay(backoff=1.0, max_backoff=300.0)`: failed events are retried after an exponential backoff, and `run` wakes up when a retry is due. `OutboxRelay.next_retry_in()`.
- `OutboxFailureCounter` protocol: a store with `record_failure(event_id)` counts failed deliveries itself, so the count survives restarts and is shared by relays in several processes.
- CI `recipe` job: the FastAPI + SQLAlchemy recipe is type-checked and run end to end on SQLite (`tests/test_recipe.py`), including two relays and an expired lease.

### Changed
- `Pipe` checks each value taken from the context against the step's field type (outer type only; an `int` is accepted for a `float`) and raises `PipelineError` naming the field, where a wrong value used to reach the handler.
- `OutboxRelay` tries each pending event at most once per `dispatch_pending`, and events waiting for a retry no longer hold up the others: it reads past them instead of ending the pass.
- `@mediator.register(...)` keeps the decorated class's type for type checkers (it returned `Any`).

### Documentation
- Registration with `add_handler` and `@mediator.handler` (README, usage, recipe); `Pipe.check()` and value checks.
- Outbox: backoff, failure counting in the store, and a lease column (`claimed_until`) in the recipe's store so several processes can run relays.

## [5.0.0] - 2026-12-22
Removes what 4.x kept for backward compatibility and completes the outbox. See [Upgrading to 5.0](https://alpsakaci.github.io/pyline/upgrading/).

### Removed
- **Breaking:** the module-level instances `pyline.mediator` and `pyline.event_bus` (and their `__all__` entries). Build a `HandlerMediator` and an `EventBus` in the composition root; `pyline.event_bus` now names the module.
- **Breaking:** the implicit mediator of `Pipe`: `mediator=` is required (deprecated in 4.2.0).

### Changed
- **Breaking:** `IncompatibleHandlerError` subclasses `PyLineError` and `TypeError`, no longer `HandlerNotFoundError`: a wrong handler is not a missing one.
- **Breaking:** `OutboxStore` has a fourth method, `mark_failed(event_ids)`.

### Added
- `OutboxRelay(max_attempts=10)`: an event whose handlers failed that many deliveries is set aside with `OutboxStore.mark_failed` and logged (logger `pyline.outbox`), so events that keep failing no longer block the outbox. A batch whose events were all delivered or set aside no longer ends the pass. `InMemoryOutboxStore.failed`.
- GitHub releases: the publish workflow creates one per tag, with the CHANGELOG section as notes and the built files as assets; it fails before publishing if the CHANGELOG has no section for the version.

### Documentation
- Upgrading to 5.0 guide.
- Outbox: delivery order corrected (a failed event stays pending while the rest of its batch goes on), set-aside events, `failed_at` in the SQLAlchemy store of the recipe.
- No page uses global instances; the architecture decision on globals records their removal.

## [4.2.0] - 2026-12-22
### Added
- `UnitOfWork.after_commit(callback)`: runs a plain or async callback once the outermost unit of work has committed, in registration order, before `send` returns; dropped if the unit rolls back or committing fails. For cache invalidation and notifications that must not happen before the data is committed, also from nested sends. A failing callback is logged and the others still run. Raises `NoActiveUnitOfWorkError` outside a unit of work owned by the current task. Type alias `AfterCommit`.

- `EventBus(unit_of_work=uow)`: an event published inside a unit of work is dispatched only after the unit commits, and dropped if it rolls back; outside a unit it is dispatched at once. Handlers can publish directly, and event handlers never react to changes that did not happen. Without the argument, nothing changes.
- Event middlewares: `EventBus(middlewares=[...])` and `EventBus.add_middleware`, with the same `(event, call_next)` shape as message middlewares, run around each event handler in its task; an error in one is reported like a handler error. New protocol `EventMiddleware` and alias `EventCallNext`.
- `UnitOfWork` is an event middleware too: `EventBus(middlewares=[uow])` runs each event handler in a unit of its own.
- Transactional outbox, with no new dependency: `EventBus(unit_of_work=uow, outbox=store)` writes events published inside a unit to `store` in the same transaction, just before the commit; `OutboxRelay(store, bus)` delivers them, at least once, and marks them dispatched. `OutboxStore` is a protocol (`add`, `pending`, `mark_dispatched`) the application implements on its own database; `InMemoryOutboxStore` serves tests.
- `UnitOfWork.before_commit(callback)`: runs inside the transaction, after the handler, just before the commit; an error rolls the unit back. `BeforeCommit` alias.
- `EventBus.deliver(event)`: runs the event's handlers and waits for them, returning whether all succeeded. `EventBus.wait_for_outbox(timeout)`: waits for a commit that wrote to the outbox.

### Deprecated
- Creating a `Pipe` without `mediator=` (it falls back to the module-level `pyline.mediator`) emits a `DeprecationWarning`; 5.0 will require the argument. No part of the library then depends on the module-level instances.

### Fixed
- The `Middleware` protocol's parameters are positional-only, so a middleware may name them freely: `async def timing(message, call_next)` or `__call__(self, msg, nxt)` now pass `mypy --strict` (before, anything but `component` was a type error, although the mediator always calls middlewares positionally).

### Changed
- Bumped package version to `4.2.0`.
- CI builds the docs with `mkdocs build --strict` on every push and pull request, not only when deploying.
- The registration and subscription type checks live in an internal module (`pyline._generics`); `event_bus` no longer imports private helpers of `handler_mediator`.
- The docs tests fail on `DeprecationWarning`, so the documentation cannot teach deprecated calls.

### Documentation
- Every example in the README and the docs is run and type-checked with `mypy --strict` in CI (`tests/test_docs.py`); examples that need a database or a web framework are marked as skipped with a reason. This found and fixed examples that did not run (undefined names, top-level `await`, a `Pipe` example that raised `PipelineError`) and a wrong claim about type-checking query results.
- New pages: Getting Started (a complete first application), Testing (fresh mediators, a fake unit of work, events; its tests run with pytest), an Integration Recipe for FastAPI and SQLAlchemy (checked by hand with `mypy --strict` and run on SQLite), Errors and Logging (every exception with its real message, every logger and level), and the Changelog.
- API reference: type aliases (`Message`, `CallNext`, `AfterCommit`, `EventErrorHandler`), the module-level instances, signatures with annotations; grouped by topic.
- Architecture: an overview diagram of both paths, an Event Pipeline section (events after commit, event middlewares) and a Design Decisions table with the reason and the rejected alternative for each.
- Usage guide: Durable Events (outbox) section, runnable, with an idempotent handler and the delivery guarantees.
- FastAPI recipe: a SQLAlchemy `OutboxStore` (table, JSON serialization, event type mapping) and starting the relay in the lifespan, run end to end on SQLite.
- Usage guide: Event Middlewares and Publishing After Commit sections, both runnable. The FastAPI recipe publishes from the handler and gives event handlers their own transactions (re-checked with mypy and on SQLite).
- Site: light and dark themes, copy buttons on code, edit links, admonitions, search suggestions. README: PyPI and docs badges, links to every guide.
- Usage guide: After Commit section; the examples now form one program that runs from top to bottom. The Unit of Work example sends a welcome email after commit.

## [4.1.0] - 2026-12-21
### Added
- `EventBus.subscribe` is typed like `register_handler`: `subscribe(type[TEvent], EventHandler[TEvent])`. A handler can be subscribed to the event it declares, a subclass of it, or (`EventHandler[BaseEvent]`) anything; a wrong pair such as `subscribe(OrderPlaced, EventHandler[UserCreated]())` is a type error and raises `IncompatibleHandlerError` at subscription time. Before, it was accepted and failed on the first `publish`, only in the log. Bare `EventHandler` subclasses are not checked.
- `EventBus(on_error=...)`: called with the event, the handler and the exception when an event handler raises, after the error is logged. Plain or async function; an error in the hook is logged too. Type alias `EventErrorHandler`.
- `EventBus.unsubscribe(event_type, handler)`, returns whether the subscription existed.
- `Pipe` is exported from the package root: `from pyline import Pipe`.

### Changed
- `pyline.pipe` no longer imports the module-level `mediator` at import time; a `Pipe` created without `mediator=` still uses it.
- Examples pass `mypy --strict`; CI type-checks and runs them.
- GitHub Actions updated to Node 24 versions (`checkout@v7`, `setup-python@v7`, `upload-artifact@v7`, `download-artifact@v8`).
- Bumped package version to `4.1.0`.

### Documentation
- The docs site is built with MkDocs and deployed to GitHub Pages from Actions: [alpsakaci.github.io/pyline](https://alpsakaci.github.io/pyline/). Before, Pages served the raw Markdown through Jekyll and the API reference did not render. README links point to the site.
- Usage guide: Typed Subscriptions and Handling Handler Errors sections.

## [4.0.0] - 2026-12-21
### Upgrading from 3.x
Three changes can break existing code; everything else is additive:
- `BaseEvent.occurred_on` is timezone-aware UTC: compare it with `datetime.now(timezone.utc)`, not `datetime.now()`.
- `Pipe.run()` no longer changes the dict passed to `Pipe(...)`: read results from its return value or `pipe.context`.
- `EventBus.publish` without a running event loop raises `EventBusError` instead of doing nothing.

### Added
- `UnitOfWork[T]` middleware: runs every `send` inside a unit of work opened by a `begin()` async context manager (for example SQLAlchemy `async_sessionmaker.begin`, which commits on success and rolls back on error). Handlers are created once and never receive the session; repositories receive the `UnitOfWork` and read `uow.current`. Nested sends join the outer unit; other tasks and threads (`EventBus` handlers, `asyncio.gather` children, `asyncio.to_thread`) cannot read it.
- `NoActiveUnitOfWorkError`, raised by `UnitOfWork.current` outside a unit of work.
- `EventBus.start()` opens a bus again after `shutdown()` (subscriptions are kept), and `EventBus.closed` tells whether it is shut down. Before, a shut-down bus, including the module-level `event_bus`, stayed closed for the life of the process.
- `EventBusError` (a `PyLineError` and `RuntimeError`).
- `examples/unit_of_work_usage.py`.
- `IncompatibleHandlerError`, exported from `pyline`: a handler exists but cannot handle the message. It subclasses `HandlerNotFoundError` (raised for this case before) and `TypeError`, so existing `except` clauses keep working.

### Changed
- `CommandHandler` is now generic in the command type: `CommandHandler[TCommand]` (`TCommand` bound to `Command`), like `QueryHandler[TQuery, TResult]`. A handler can declare `async def handle(self, command: CreateUser) -> None` and pass `mypy --strict` without the Liskov override error or an `isinstance` check. Bare `class X(CommandHandler)` subclasses keep working unchanged.
- `HandlerMediator.register_handler` binds the message type to the handler with overloads: `type[TCommand]` ↔ `CommandHandler[TCommand]`, `type[TQuery]` ↔ `QueryHandler[TQuery, TResult]`. A wrong pair such as `register_handler(CreateUser, GetUserHandler())` is now a type error, not a failure on the first `send`.
- `register_handler` and `@register` raise `IncompatibleHandlerError` when a query handler's declared result type does not fit the query's (`QueryHandler[CountOrders, str]` for `CountOrders(Query[int])`). Subtypes and `X | None` are accepted; `Any`, type variables and special forms such as `Literal` are not checked.
- `register_handler` and `@register` raise `IncompatibleHandlerError` (a `TypeError`) when a handler that declares its message type (`CommandHandler[X]` / `QueryHandler[X, R]`) is registered for a type that is not `X` or a subclass of `X`. Bare `CommandHandler`/`QueryHandler` subclasses are not checked. Pairing a command with a bare query handler (or the reverse) still fails on `send`, now with `IncompatibleHandlerError` naming the handler.
- **Behaviour change:** `BaseEvent.occurred_on` now defaults to a timezone-aware UTC datetime (`datetime.now(timezone.utc)`) instead of naive local time, so events compare and serialize correctly across servers. Code that compares it with a naive datetime (for example `datetime.now()`) now gets `TypeError`; compare with `datetime.now(timezone.utc)`, or pass `occurred_on=` explicitly.
- `Query` is covariant in its result type, so `await mediator.send(query)` type-checks where any result is accepted (inside an f-string, `print`, a variable typed `object`). Before, mypy reported `expected "Query[object]"`.
- **Behaviour change:** `Pipe.run()` works on a copy of the initial context and returns the final context (it returned `None`). The dict passed to `Pipe(...)` is no longer changed, and running the same pipe again starts from the initial context instead of the previous run's results. `pipe.context` still holds the last finished run's context. Code that read results from the dict it passed in should use the return value (or `pipe.context`).
- **Behaviour change:** `EventBus.publish` without a running event loop (synchronous code, another thread) raises `EventBusError` with a clear message, also when nobody subscribes. Before, it raised asyncio's `RuntimeError` only if a handler was subscribed, and silently did nothing otherwise. Publishing to a closed bus still only logs a warning.
- `EventBus.wait_for_completion` uses `asyncio.get_running_loop()`, the recommended call inside coroutines, instead of `get_event_loop()`.
- `HandlerNotFoundError` for a subclass of a registered command or query now names the base class that has a handler and says to register one for the subclass. Resolution stays by exact class (unchanged); the architecture page explains why it differs from the `EventBus`, which delivers to base-class subscribers.
- `Pipe` no longer inherits from `ABC` (it had no abstract methods); subclassing still works.
- Bumped package version to `4.0.0`: a major release, because of the behaviour changes marked above (`occurred_on`, `Pipe.run()`, `EventBus.publish` without a loop).

### Packaging
- Packaging moved from `setup.py` to PEP 621 `pyproject.toml` (setuptools); the version is defined once, as `pyline.__version__`.
- `pyline.__version__` added.
- Releases are published to PyPI from GitHub Actions on a `v*` tag with trusted publishing (OIDC); the workflow checks that the tag matches the version.
- CI runs on Python 3.10 to 3.13 and checks `mypy --strict src`.

### Tests
- `tests/typecheck/` holds files checked with `mypy --strict` by `tests/test_typecheck.py`; `# E: <code>` marks the lines that must fail.

### Documentation
- Registration type checks in the usage guide.
- README links to the docs, CONTRIBUTING and LICENSE are absolute GitHub URLs, so they work on the PyPI project page.
- Message Resolution section on the architecture page: why the mediator resolves commands and queries by exact class while the `EventBus` delivers to base-class subscribers.
- Architecture page, docs home and README no longer overstate guarantees: `EventBus` shutdown can cancel and the bus loses events on a crash, `Pipe` is untyped and not a transaction, and type checking covers the mediator path. Architecture page gained Middleware and Unit of Work sections.
- Limits of `EventBus` (in-memory, fire-and-forget, errors only logged; use a transactional outbox for events that must not be lost) and of `Pipe` (untyped dict context) in the usage guide and README.
- `occurred_on` is timezone-aware UTC.
- README and usage guide examples use `CommandHandler[...]` and are fully annotated for `mypy --strict`.

## [3.4.0] - 2026-12-21
### Added
- `HandlerMediator.has_handler(type)` and `HandlerMediator.registered_types()` to inspect registrations (for example to reject duplicates, which `register_handler` still silently replaces).
- `__all__` in the `pyline` package, so type checkers in strict mode (`mypy --strict`, no implicit re-export) accept `from pyline import Command, ...`.
- `Message`, `PyLineError`, `HandlerNotFoundError` and `PipelineError` exported from `pyline`.

### Documentation
- Using your own `HandlerMediator` instance in applications instead of the module-level `mediator`.

## [3.3.0] - 2026-12-21
### Added
- Middleware support for `HandlerMediator`: pass `middlewares=[...]` to the constructor or call `add_middleware()` (also usable as a decorator). Middlewares are async callables `(component, call_next)` that wrap every `send` call for commands and queries, in registration order (first is outermost).
- `Middleware` protocol and `CallNext` type exported from `pyline`.

### Changed
- Bumped package version to `3.3.0`.

## [3.2.0] - 2026-07-30
### Added
- Dependency injection support in `@mediator.register(*args, **kwargs)` decorator, allowing arguments to be passed directly to handler constructors during registration.

### Changed
- Bumped package version to `3.2.0`.

## [3.1.0] - 2026-06-14
### Added
- Type-safe Generic `Query` and generic `@overload` for `HandlerMediator.send` to preserve return types at compile-time.
- `@mediator.register` decorator for registering handlers on classes and instances/methods.
- Robust step result handling in `Pipe` (supports dictionaries, dataclasses, objects with `__dict__` or `__slots__`).
- Detailed validation for missing required context parameters in `Pipe`, raising a descriptive `PipelineError`.
- Subclass event listener propagation support in `EventBus` allowing handlers to listen to base event classes.

### Changed
- Bumped package version to `3.1.0`.

## [3.0.0] - 2026-02-26
### Added
- Background `EventBus` implementation using the Publish/Subscribe pattern.
- `BaseEvent` and `EventHandler` abstract base classes.
- Graceful shutdown and nested event handling capabilities for the Event Bus.
- Package version updated to `3.0.0`.


## [2.2.1] - 2026-02-25
### Changed
- Refactored to `src-layout` for better package isolation.
- Relocated `main.py` to `examples/simple_usage.py`.
- Updated package version to `2.2.1`.

### Added
- Comprehensive test suite (100% coverage).
- `CONTRIBUTING.md` and `CHANGELOG.md`.
- `pyproject.toml`, `.editorconfig`, and `.pre-commit-config.yaml`.
- Type overloads for `HandlerMediator`.
