from typing import Any, Awaitable, Callable, Protocol

from .base_event import BaseEvent
from .command import Command
from .query import Query

Message = Command | Query[Any]
"""A command or query flowing through the mediator."""

CallNext = Callable[[Message], Awaitable[Any]]
"""Invokes the rest of the chain (the next middleware, finally the handler)."""


class Middleware(Protocol):
    """
    A step that wraps every `HandlerMediator.send` call.

    A middleware receives the command or query and `call_next`. It may run code
    before and after `await call_next(component)`, change the result, raise, or
    skip the handler by returning without calling `call_next`. The same chain
    runs for commands and queries; check the type with `isinstance` to act on
    only one of them.

    Any async callable with this signature works: a plain `async def`
    function or an object with an async `__call__`. The parameters are
    positional, so they may have any names (`message`, `next_`, ...).

    Example:
        ```python
        async def logging_middleware(component, call_next):
            print(f"-> {type(component).__name__}")
            result = await call_next(component)
            print(f"<- {type(component).__name__}")
            return result
        ```
    """

    def __call__(self, component: Message, call_next: CallNext, /) -> Awaitable[Any]: ...


EventCallNext = Callable[[BaseEvent], Awaitable[None]]
"""Runs the rest of an event chain (the next event middleware, finally the event handler)."""


class EventMiddleware(Protocol):
    """
    A step that wraps every event handler run on an `EventBus`.

    The same shape as `Middleware`, for events: it receives the event and
    `call_next`, and runs once around each handler that receives the event,
    in that handler's background task. Use it for logging, metrics, tracing,
    or a transaction per handler (`UnitOfWork` is both a `Middleware` and an
    `EventMiddleware`). An error it raises is handled like a handler error:
    logged and passed to the bus's `on_error`.

    Example:
        ```python
        async def log_events(event, call_next):
            print(f"handling {type(event).__name__}")
            await call_next(event)
        ```
    """

    def __call__(self, event: BaseEvent, call_next: EventCallNext, /) -> Awaitable[Any]: ...
