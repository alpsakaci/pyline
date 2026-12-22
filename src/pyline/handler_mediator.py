from typing import Any, Callable, Iterable, TypeVar, overload
from ._generics import check_declared_type, declared_message_type
from .command import Command, CommandHandler, TCommand
from .query import Query, QueryHandler, TQuery
from .exceptions import HandlerNotFoundError, IncompatibleHandlerError
from .middleware import CallNext, Message, Middleware

TResult = TypeVar("TResult")
_T = TypeVar("_T")
_THandler = TypeVar("_THandler", bound="CommandHandler[Any] | QueryHandler[Any, Any]")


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
        self.handlers: dict[type[Command | Query[Any]], CommandHandler[Any] | QueryHandler[Any, Any]] = {}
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

    @overload
    def register_handler(
        self, component: type[TCommand], handler: CommandHandler[TCommand]
    ) -> None: ...

    @overload
    def register_handler(
        self, component: type[TQuery], handler: QueryHandler[TQuery, Any]
    ) -> None: ...

    def register_handler(
        self,
        component: type[Command | Query[Any]],
        handler: CommandHandler[Any] | QueryHandler[Any, Any],
    ) -> None:
        """
        Registers a handler for a specific command or query type.

        The message type and the handler are bound for type checkers: a
        `CommandHandler[CreateUser]` can only be registered for `CreateUser`
        (or a subclass of it), a `QueryHandler[GetUser, R]` only for `GetUser`.

        Args:
            component (type[Command | Query]): The class of the command or query.
            handler (CommandHandler | QueryHandler): The handler instance to register.

        Raises:
            IncompatibleHandlerError: If the handler declares the message type it handles
                (for example `CommandHandler[CreateUser]`) and `component` is
                not that type or a subclass of it; or if a query handler
                declares a result type (`QueryHandler[GetOrder, str]`) that the
                query's own (`GetOrder(Query[int])`) does not accept.
        """
        check_declared_type(component, handler)
        self.handlers[component] = handler

    def add_handler(self, handler: CommandHandler[Any] | QueryHandler[Any, Any]) -> None:
        """
        Registers a handler for the message type it declares.

        `add_handler(CreateUserHandler(users))` registers the handler for
        `CreateUser` when it is a `CommandHandler[CreateUser]`: the message
        type is read from the handler, so it cannot be paired with the wrong
        one. Prefer it to `register_handler` for handlers that declare their
        message type.

        Args:
            handler (CommandHandler | QueryHandler): A handler whose class
                declares its message type, such as `CommandHandler[CreateUser]`
                or `QueryHandler[GetUser, UserDto]`.

        Raises:
            IncompatibleHandlerError: If the handler does not declare a
                concrete message type (a bare `CommandHandler`, or one
                parameterized by a type variable), or if a query handler's
                declared result does not fit the query.
        """
        component = declared_message_type(handler, (CommandHandler, QueryHandler))
        if component is None or not issubclass(component, (Command, Query)):
            raise IncompatibleHandlerError(
                f"{type(handler).__name__} declares no message type; subclass "
                "CommandHandler[YourCommand] or QueryHandler[YourQuery, Result], "
                "or use register_handler(message_type, handler)"
            )
        self.register_handler(component, handler)

    def handler(self, cls: type[_THandler]) -> type[_THandler]:
        """
        Class decorator: creates the handler (with no arguments) and registers
        it for the message type it declares, like `add_handler`.

        The decorated class keeps its own type. For a handler that needs
        dependencies, call `add_handler(Handler(deps))` where the
        application is wired instead.

        Example:
            ```python
            @mediator.handler
            class CreateUserHandler(CommandHandler[CreateUser]):
                async def handle(self, command: CreateUser) -> None: ...
            ```

        Raises:
            IncompatibleHandlerError: As `add_handler`.
        """
        self.add_handler(cls())
        return cls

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

    def register(
        self, component: type[Command | Query[Any]], *args: Any, **kwargs: Any
    ) -> Callable[[_T], _T]:
        """
        A decorator to register a handler for a specific command or query type.

        The pairing of `component` and the handler is checked when the
        decorator runs, not by type checkers; `@mediator.handler` (which reads
        the message type from the handler) or `register_handler` are checked
        by both.

        Args:
            component (type[Command | Query]): The class of the command or query.
            *args: Positional arguments to pass to the handler constructor.
            **kwargs: Keyword arguments to pass to the handler constructor.

        Returns:
            A decorator function that registers the handler.
        """
        def decorator(handler: _T) -> _T:
            instance: Any = handler(*args, **kwargs) if isinstance(handler, type) else handler
            self.register_handler(component, instance)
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
            HandlerNotFoundError: If no handler is registered for the component's
                exact type (a handler registered for a base class is not used).
                Raised before any middleware runs.
            IncompatibleHandlerError: If the registered handler is of the other
                kind (a query handler for a command or the reverse).
        """
        self._resolve(component)
        call_next: CallNext = self._dispatch
        for middleware in reversed(self.middlewares):
            call_next = _link(middleware, call_next)
        return await call_next(component)

    def _resolve(self, component: Message) -> CommandHandler[Any] | QueryHandler[Any, Any]:
        # Exact class only, on purpose: a command or query has one handler, and
        # a subclass silently reaching its base's handler could drop the fields
        # it adds. EventBus differs: events fan out to base-class subscribers.
        component_type = component.__class__
        try:
            return self.handlers[component_type]
        except KeyError:
            pass
        message = f"No handler registered for {component_type.__name__}"
        base = next((b for b in component_type.__mro__[1:] if b in self.handlers), None)
        if base is not None:
            message += (
                f". A handler is registered for its base class {base.__name__}, but handlers"
                f" are resolved by exact type: register one for {component_type.__name__}"
                f" (the base's handler may serve it)"
            )
        raise HandlerNotFoundError(message)

    async def _dispatch(self, component: Message) -> Any:
        handler = self._resolve(component)
        if isinstance(component, Command) and isinstance(handler, CommandHandler):
            return await handler.handle(component)
        if isinstance(component, Query) and isinstance(handler, QueryHandler):
            return await handler.handle(component)
        raise IncompatibleHandlerError(
            f"Incompatible handler for {component.__class__.__name__}: "
            f"{type(handler).__name__} is not a "
            f"{'CommandHandler' if isinstance(component, Command) else 'QueryHandler'}"
        )


def _link(middleware: Middleware, call_next: CallNext) -> CallNext:
    """Binds a middleware to the rest of the chain."""
    async def step(component: Message) -> Any:
        return await middleware(component, call_next)
    return step
