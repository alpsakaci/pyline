# Changelog

All notable changes to this project will be documented in this file.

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
