from typing import Any, Awaitable, Callable, Protocol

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
    function or an object with an async `__call__`.

    Example:
        ```python
        async def logging_middleware(component, call_next):
            print(f"-> {type(component).__name__}")
            result = await call_next(component)
            print(f"<- {type(component).__name__}")
            return result
        ```
    """

    def __call__(self, component: Message, call_next: CallNext) -> Awaitable[Any]: ...
