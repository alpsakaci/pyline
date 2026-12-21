class PyLineError(Exception):
    """Base exception for all PyLine framework errors."""
    pass

class HandlerNotFoundError(PyLineError):
    """Raised when a handler cannot be found for a given command or query type."""
    pass

class PipelineError(PyLineError):
    """Raised when a pipeline configuration is invalid or execution fails."""
    pass

class IncompatibleHandlerError(HandlerNotFoundError, TypeError):
    """
    Raised when a handler exists but cannot handle the message.

    At registration: the handler declares a message type (for example
    `CommandHandler[CreateUser]`) that the registered type is not, nor a
    subclass of. On `send`: a command is registered to a query handler or the
    other way round. On `EventBus.subscribe`: the handler declares an event
    type (`EventHandler[UserCreated]`) that the subscribed type is not, nor a
    subclass of.

    Subclasses `HandlerNotFoundError`, which `send` raised for this case before
    4.0.0, and `TypeError`, so existing `except` clauses keep working.
    """
    pass

class NoActiveUnitOfWorkError(PyLineError):
    """
    Raised when `UnitOfWork.current` is read outside a unit of work.

    That is: outside a `send` wrapped by the `UnitOfWork` middleware, after
    the unit of work ended, or from another task (for example an `EventBus`
    handler started during the handler).
    """
    pass

class EventBusError(PyLineError, RuntimeError):
    """
    Raised when the event bus is used where it cannot work, such as
    `publish` called without a running event loop.

    Subclasses `RuntimeError`, which `asyncio` raised for this case before.
    """
    pass
