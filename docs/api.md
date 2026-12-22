# API Reference

Everything below is importable from the package root, for example `from pyline import HandlerMediator`. Generated from the docstrings in the source.

## Mediator

::: pyline.handler_mediator.HandlerMediator

### Module-level Instances

`pyline.mediator` (a `HandlerMediator`) and `pyline.event_bus` (an `EventBus`) are created when `pyline` is imported and shared by the whole process. They suit small scripts and keep older code working. Applications should build their own instances in one place and pass them on: see [Your Own Mediator Instance](usage.md#your-own-mediator-instance). No part of the library depends on them: a `Pipe` created without `mediator=` still falls back to `pyline.mediator`, but that is deprecated and will be removed in 5.0.

## Messages and Handlers

::: pyline.command.Command

::: pyline.command.CommandHandler

::: pyline.query.Query

::: pyline.query.QueryHandler

::: pyline.query.QueryResult

## Middleware

::: pyline.middleware.Middleware

::: pyline.middleware.Message

::: pyline.middleware.CallNext

::: pyline.middleware.EventMiddleware

::: pyline.middleware.EventCallNext

## Unit of Work

::: pyline.unit_of_work.UnitOfWork

::: pyline.unit_of_work.AfterCommit

::: pyline.unit_of_work.BeforeCommit

## Event Bus

::: pyline.event_bus.EventBus

::: pyline.event_bus.EventErrorHandler

::: pyline.base_event.BaseEvent

::: pyline.event_handler.EventHandler

## Outbox

::: pyline.outbox.OutboxStore

::: pyline.outbox.OutboxRelay

::: pyline.outbox.InMemoryOutboxStore

## Pipeline

::: pyline.pipe.Pipe

## Exceptions

See [Errors and Logging](errors.md) for when each one is raised.

::: pyline.exceptions.PyLineError

::: pyline.exceptions.HandlerNotFoundError

::: pyline.exceptions.IncompatibleHandlerError

::: pyline.exceptions.NoActiveUnitOfWorkError

::: pyline.exceptions.EventBusError

::: pyline.exceptions.PipelineError
