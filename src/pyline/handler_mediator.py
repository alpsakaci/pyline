from typing import Any, Iterable, overload, TypeVar
from pyline import Command, Query, CommandHandler, QueryHandler
from .exceptions import HandlerNotFoundError
from .middleware import CallNext, Message, Middleware

TResult = TypeVar("TResult")


class HandlerMediator:
    """
    Mediator component that manages the registration and resolution of handlers.
    
    Acts as a central registry where Commands and Queries are mapped to their
    respective Handlers. Every `send` call passes through the registered
    middlewares before reaching the handler.

    Args:
        middlewares: Middlewares to wrap every `send` call with. The first one
            is the outermost: it runs first before the handler and last after it.
    """
    def __init__(self, middlewares: Iterable[Middleware] = ()) -> None:
        self.handlers: dict[type[Command | Query[Any]], CommandHandler | QueryHandler[Any, Any]] = {}
        self.middlewares: list[Middleware] = list(middlewares)

    def add_middleware(self, middleware: Middleware) -> Middleware:
        """
        Appends a middleware to the chain, inside the ones already added.

        Returns the middleware unchanged, so it can be used as a decorator.

        Args:
            middleware (Middleware): The middleware to add.

        Returns:
            The given middleware.
        """
        self.middlewares.append(middleware)
        return middleware

    def register_handler(
        self,
        component: type[Command | Query[Any]],
        handler: CommandHandler | QueryHandler[Any, Any],
    ) -> None:
        """
        Registers a handler for a specific command or query type.

        Args:
            component (type[Command | Query]): The class of the command or query.
            handler (CommandHandler | QueryHandler): The handler instance to register.
        """
        self.handlers[component] = handler

    def has_handler(self, component: type[Command | Query[Any]]) -> bool:
        """
        Tells whether a handler is registered for a command or query type.

        Useful for rejecting duplicate registrations, which `register_handler`
        silently replaces.

        Args:
            component (type[Command | Query]): The class of the command or query.

        Returns:
            True if a handler is registered for exactly this type.
        """
        return component in self.handlers

    def registered_types(self) -> list[type[Command | Query[Any]]]:
        """
        Lists the command and query types that have a handler, in registration order.

        Returns:
            A new list; changing it does not affect the mediator.
        """
        return list(self.handlers)

    def register(self, component: type[Command | Query[Any]], *args: Any, **kwargs: Any) -> Any:
        """
        A decorator to register a handler for a specific command or query type.

        Args:
            component (type[Command | Query]): The class of the command or query.
            *args: Positional arguments to pass to the handler constructor.
            **kwargs: Keyword arguments to pass to the handler constructor.

        Returns:
            A decorator function that registers the handler.
        """
        def decorator(handler: Any) -> Any:
            if isinstance(handler, type):
                instance = handler(*args, **kwargs)
                self.register_handler(component, instance)
            else:
                self.register_handler(component, handler)
            return handler
        return decorator
    
    @overload
    async def send(self, component: Command) -> None: ...

    @overload
    async def send(self, component: Query[TResult]) -> TResult: ...

    async def send(self, component: Command | Query[Any]) -> Any:
        """
        Sends a command or query to its registered handler.

        Args:
            component (Command | Query): The command or query to execute.

        Returns:
            The result of the handler execution.

        Raises:
            HandlerNotFoundError: If no handler is registered for the component
                type. Raised before any middleware runs.
        """
        self._resolve(component)
        call_next: CallNext = self._dispatch
        for middleware in reversed(self.middlewares):
            call_next = _link(middleware, call_next)
        return await call_next(component)

    def _resolve(self, component: Message) -> CommandHandler | QueryHandler[Any, Any]:
        try:
            return self.handlers[component.__class__]
        except KeyError:
            raise HandlerNotFoundError(f"No handler registered for {component.__class__.__name__}")

    async def _dispatch(self, component: Message) -> Any:
        handler = self._resolve(component)
        if isinstance(component, Command) and isinstance(handler, CommandHandler):
            return await handler.handle(component)
        if isinstance(component, Query) and isinstance(handler, QueryHandler):
            return await handler.handle(component)
        raise HandlerNotFoundError(f"Incompatible handler for {component.__class__.__name__}")


def _link(middleware: Middleware, call_next: CallNext) -> CallNext:
    """Binds a middleware to the rest of the chain."""
    async def step(component: Message) -> Any:
        return await middleware(component, call_next)
    return step
