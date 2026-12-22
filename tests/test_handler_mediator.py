import pytest
from dataclasses import dataclass
from pyline import Command, Query, QueryResult, CommandHandler, QueryHandler
from pyline.handler_mediator import HandlerMediator
from pyline.exceptions import HandlerNotFoundError, IncompatibleHandlerError

@dataclass
class DummyCommand(Command):
    data: str

class DummyCommandHandler(CommandHandler[DummyCommand]):
    async def handle(self, command: DummyCommand) -> None:
        pass  # Dummy command does nothing for test

@dataclass
class DummyQuery(Query):
    req: str

@dataclass
class DummyQueryResult(QueryResult):
    res: str

class DummyQueryHandler(QueryHandler):
    async def handle(self, query: DummyQuery) -> DummyQueryResult:
        return DummyQueryResult(res=f"reply to {query.req}")

@dataclass
class UnregisteredCommand(Command):
    pass

@pytest.fixture
def mediator() -> HandlerMediator:
    return HandlerMediator()

@pytest.mark.asyncio
async def test_register_and_send_command(mediator: HandlerMediator):
    handler = DummyCommandHandler()
    mediator.register_handler(DummyCommand, handler)
    
    cmd = DummyCommand(data="test")
    result = await mediator.send(cmd)
    
    assert result is None

@pytest.mark.asyncio
async def test_register_and_send_query(mediator: HandlerMediator):
    handler = DummyQueryHandler()
    mediator.register_handler(DummyQuery, handler)
    
    query = DummyQuery(req="test")
    result = await mediator.send(query)
    
    assert isinstance(result, DummyQueryResult)
    assert result.res == "reply to test"

@pytest.mark.asyncio
async def test_send_unregistered_component_raises_error(mediator: HandlerMediator):
    cmd = UnregisteredCommand()
    
    with pytest.raises(HandlerNotFoundError) as exc_info:
        await mediator.send(cmd)
    
    assert "No handler registered for UnregisteredCommand" in str(exc_info.value)

@pytest.mark.asyncio
async def test_send_incompatible_handler_raises_error(mediator: HandlerMediator):
    # Registering a Command with a QueryHandler (shouldn't happen in normal use but covered for safety)
    mediator.register_handler(DummyCommand, DummyQueryHandler()) # type: ignore
    
    with pytest.raises(IncompatibleHandlerError) as exc_info:
        await mediator.send(DummyCommand(data="test"))

    assert "Incompatible handler for DummyCommand" in str(exc_info.value)
    assert "DummyQueryHandler is not a CommandHandler" in str(exc_info.value)
    # Since 5.0 a wrong handler is not reported as a missing one.
    assert not isinstance(exc_info.value, HandlerNotFoundError)


@pytest.mark.asyncio
async def test_send_query_to_command_handler_raises_incompatible(mediator: HandlerMediator):
    class LegacyCommandHandler(CommandHandler):  # bare: not checked at registration
        async def handle(self, command: Command) -> None:
            pass

    mediator.register_handler(DummyQuery, LegacyCommandHandler())  # type: ignore[misc]

    with pytest.raises(IncompatibleHandlerError, match="LegacyCommandHandler is not a QueryHandler"):
        await mediator.send(DummyQuery(req="x"))


@pytest.mark.asyncio
async def test_register_decorator(mediator: HandlerMediator):
    @mediator.register(DummyCommand)
    class DecoratedHandler(CommandHandler[DummyCommand]):
        def __init__(self):
            self.called = False
        async def handle(self, command: DummyCommand) -> None:
            self.called = True
            
    cmd = DummyCommand(data="decorator_test")
    handler = mediator.handlers[DummyCommand]
    assert isinstance(handler, DecoratedHandler)
    
    await mediator.send(cmd)
    assert handler.called is True


@pytest.mark.asyncio
async def test_register_decorator_non_class(mediator: HandlerMediator):
    handler = DummyCommandHandler()
    decorator = mediator.register(DummyCommand)
    decorated = decorator(handler)
    
    assert decorated is handler
    assert mediator.handlers[DummyCommand] is handler


@pytest.mark.asyncio
async def test_register_decorator_with_dependency_kwargs(mediator: HandlerMediator):
    class MockRepository:
        def __init__(self):
            self.saved_data = []

        def save(self, data: str):
            self.saved_data.append(data)

    repo = MockRepository()

    @mediator.register(DummyCommand, repository=repo)
    class InjectableHandler(CommandHandler[DummyCommand]):
        def __init__(self, repository: MockRepository):
            self.repository = repository

        async def handle(self, command: DummyCommand) -> None:
            self.repository.save(command.data)

    cmd = DummyCommand(data="repo_test")
    await mediator.send(cmd)

    assert repo.saved_data == ["repo_test"]


@pytest.mark.asyncio
async def test_register_decorator_with_dependency_args(mediator: HandlerMediator):
    class MockRepository:
        def __init__(self):
            self.saved_data = []

        def save(self, data: str):
            self.saved_data.append(data)

    repo = MockRepository()

    @mediator.register(DummyCommand, repo)
    class InjectableHandler(CommandHandler[DummyCommand]):
        def __init__(self, repository: MockRepository):
            self.repository = repository

        async def handle(self, command: DummyCommand) -> None:
            self.repository.save(command.data)

    cmd = DummyCommand(data="positional_test")
    await mediator.send(cmd)

    assert repo.saved_data == ["positional_test"]





# --- Middleware ---

@pytest.mark.asyncio
async def test_middlewares_run_in_registration_order_around_handler():
    calls: list[str] = []

    def make(name: str):
        async def middleware(component, call_next):
            calls.append(f"{name}:before")
            result = await call_next(component)
            calls.append(f"{name}:after")
            return result
        return middleware

    class RecordingHandler(CommandHandler[DummyCommand]):
        async def handle(self, command: DummyCommand) -> None:
            calls.append("handler")

    mediator = HandlerMediator(middlewares=[make("outer")])
    mediator.add_middleware(make("inner"))
    mediator.register_handler(DummyCommand, RecordingHandler())

    await mediator.send(DummyCommand(data="x"))

    assert calls == ["outer:before", "inner:before", "handler", "inner:after", "outer:after"]


@pytest.mark.asyncio
async def test_middleware_can_transform_query_result(mediator: HandlerMediator):
    @mediator.add_middleware
    async def upper(component, call_next):
        result = await call_next(component)
        return DummyQueryResult(res=result.res.upper())

    mediator.register_handler(DummyQuery, DummyQueryHandler())

    result = await mediator.send(DummyQuery(req="test"))

    assert result.res == "REPLY TO TEST"


@pytest.mark.asyncio
async def test_middleware_can_short_circuit(mediator: HandlerMediator):
    class FailingHandler(QueryHandler):
        async def handle(self, query: DummyQuery) -> DummyQueryResult:
            raise AssertionError("handler must not run")

    async def cache(component, call_next):
        return DummyQueryResult(res="cached")

    mediator.add_middleware(cache)
    mediator.register_handler(DummyQuery, FailingHandler())

    result = await mediator.send(DummyQuery(req="test"))

    assert result.res == "cached"


@pytest.mark.asyncio
async def test_middleware_sees_handler_exception(mediator: HandlerMediator):
    seen: list[Exception] = []

    class BoomHandler(CommandHandler[DummyCommand]):
        async def handle(self, command: DummyCommand) -> None:
            raise ValueError("boom")

    class RollbackMiddleware:
        async def __call__(self, component, next_step):
            try:
                return await next_step(component)
            except ValueError as exc:
                seen.append(exc)
                raise

    mediator.add_middleware(RollbackMiddleware())
    mediator.register_handler(DummyCommand, BoomHandler())

    with pytest.raises(ValueError, match="boom"):
        await mediator.send(DummyCommand(data="x"))

    assert len(seen) == 1


@pytest.mark.asyncio
async def test_middleware_can_filter_by_message_type(mediator: HandlerMediator):
    seen: list[str] = []

    async def commands_only(component, call_next):
        if isinstance(component, Command):
            seen.append(type(component).__name__)
        return await call_next(component)

    mediator.add_middleware(commands_only)
    mediator.register_handler(DummyCommand, DummyCommandHandler())
    mediator.register_handler(DummyQuery, DummyQueryHandler())

    await mediator.send(DummyCommand(data="x"))
    await mediator.send(DummyQuery(req="y"))

    assert seen == ["DummyCommand"]


@pytest.mark.asyncio
async def test_unregistered_component_raises_before_middleware(mediator: HandlerMediator):
    called = False

    async def middleware(component, call_next):
        nonlocal called
        called = True
        return await call_next(component)

    mediator.add_middleware(middleware)

    with pytest.raises(HandlerNotFoundError, match="No handler registered for UnregisteredCommand"):
        await mediator.send(UnregisteredCommand())

    assert called is False


def test_add_middleware_returns_middleware(mediator: HandlerMediator):
    async def middleware(component, call_next):
        return await call_next(component)

    assert mediator.add_middleware(middleware) is middleware
    assert mediator.middlewares == [middleware]


def test_has_handler(mediator: HandlerMediator):
    assert not mediator.has_handler(DummyCommand)
    mediator.register_handler(DummyCommand, DummyCommandHandler())
    assert mediator.has_handler(DummyCommand)
    assert not mediator.has_handler(DummyQuery)


def test_registered_types_in_registration_order(mediator: HandlerMediator):
    mediator.register_handler(DummyQuery, DummyQueryHandler())
    mediator.register_handler(DummyCommand, DummyCommandHandler())

    types = mediator.registered_types()
    assert types == [DummyQuery, DummyCommand]

    types.clear()
    assert mediator.registered_types() == [DummyQuery, DummyCommand]


def test_public_api_is_exported():
    import pyline

    for name in pyline.__all__:
        assert hasattr(pyline, name), name


@pytest.mark.asyncio
async def test_generic_command_handler_receives_its_command(mediator: HandlerMediator):
    received: list[DummyCommand] = []

    class TypedHandler(CommandHandler[DummyCommand]):
        async def handle(self, command: DummyCommand) -> None:
            received.append(command)

    mediator.register_handler(DummyCommand, TypedHandler())
    cmd = DummyCommand(data="typed")
    assert await mediator.send(cmd) is None
    assert received == [cmd]


@pytest.mark.asyncio
async def test_bare_command_handler_subclass_still_works(mediator: HandlerMediator):
    received: list[Command] = []

    class LegacyHandler(CommandHandler):
        async def handle(self, command: Command) -> None:
            received.append(command)

    mediator.register_handler(DummyCommand, LegacyHandler())
    cmd = DummyCommand(data="legacy")
    await mediator.send(cmd)
    assert received == [cmd]


@dataclass
class OtherCommand(Command):
    pass


@dataclass
class SubDummyCommand(DummyCommand):
    pass


def test_register_handler_rejects_undeclared_message_type(mediator: HandlerMediator):
    with pytest.raises(IncompatibleHandlerError, match="DummyCommandHandler handles DummyCommand, cannot be registered for OtherCommand"):
        mediator.register_handler(OtherCommand, DummyCommandHandler())  # type: ignore[misc]
    assert not mediator.has_handler(OtherCommand)


def test_register_decorator_rejects_undeclared_message_type(mediator: HandlerMediator):
    with pytest.raises(TypeError, match="cannot be registered for OtherCommand"):
        @mediator.register(OtherCommand)
        class WrongHandler(CommandHandler[DummyCommand]):
            async def handle(self, command: DummyCommand) -> None:
                pass


def test_register_handler_accepts_subclass_of_declared_type(mediator: HandlerMediator):
    mediator.register_handler(SubDummyCommand, DummyCommandHandler())
    assert mediator.has_handler(SubDummyCommand)


def test_register_handler_checks_inherited_and_generic_declarations(mediator: HandlerMediator):
    class BaseHandler(CommandHandler[DummyCommand]):
        async def handle(self, command: DummyCommand) -> None:
            pass

    class DerivedHandler(BaseHandler):
        pass

    with pytest.raises(TypeError):
        mediator.register_handler(OtherCommand, DerivedHandler())  # type: ignore[misc]

    @dataclass
    class GenericQuery(Query[list[str]]):
        pass

    class GenericQueryHandler(QueryHandler[GenericQuery, list[str]]):
        async def handle(self, query: GenericQuery) -> list[str]:
            return []

    mediator.register_handler(GenericQuery, GenericQueryHandler())
    with pytest.raises(TypeError):
        mediator.register_handler(DummyQuery, GenericQueryHandler())  # type: ignore[misc]


def test_register_handler_checks_generic_message_type(mediator: HandlerMediator):
    from typing import Generic, TypeVar
    T = TypeVar("T")

    @dataclass
    class Page(Query[list[T]], Generic[T]):
        pass

    class PageHandler(QueryHandler[Page[str], list[str]]):
        async def handle(self, query: Page[str]) -> list[str]:
            return []

    mediator.register_handler(Page, PageHandler())
    with pytest.raises(TypeError, match="PageHandler handles Page"):
        mediator.register_handler(DummyQuery, PageHandler())  # type: ignore[misc]


# --- Query result type checks at registration (PY-14) ---------------------

from typing import Any as _Any, Generic as _Generic, Literal, Optional as _Optional, TypeVar as _TypeVar


@dataclass
class CountOrders(Query[int]):
    pass


@dataclass
class CountPaidOrders(CountOrders):
    pass


@dataclass
class FindName(Query[_Optional[str]]):
    pass


@dataclass
class ListNames(Query[list[str]]):
    pass


def _query_handler(query: type, result: _Any) -> QueryHandler[_Any, _Any]:
    """Builds `class H(QueryHandler[query, result])` with a trivial handle."""
    async def handle(self: object, q: object) -> _Any:
        return None

    import types
    cls = types.new_class(
        f"{query.__name__}Handler",
        (QueryHandler[query, result],),
        exec_body=lambda ns: ns.update(handle=handle),
    )
    return cls()


@pytest.mark.parametrize(
    ("query", "result"),
    [
        (CountOrders, int),
        (CountOrders, bool),             # bool is an int
        (CountPaidOrders, int),          # Query[int] inherited from CountOrders
        (FindName, _Optional[str]),
        (FindName, str),                 # str fits str | None
        (FindName, type(None)),
        (ListNames, list[str]),
        (CountOrders, _Any),             # Any: not checked
        (CountOrders, _TypeVar("R")),    # type variable: not checked
        (CountOrders, Literal[1, 2]),    # special forms: not checked
    ],
    ids=lambda v: getattr(v, "__name__", repr(v)),
)
def test_query_result_type_accepted(mediator: HandlerMediator, query: type, result: _Any):
    mediator.register_handler(query, _query_handler(query, result))
    assert mediator.has_handler(query)


@pytest.mark.parametrize(
    ("query", "result", "message"),
    [
        (CountOrders, str, "returns str, but CountOrders is a Query[int]"),
        (CountPaidOrders, str, "but CountPaidOrders is a Query[int]"),
        (FindName, int, "returns int, but FindName is a Query[Optional[str]]"),
        (CountOrders, _Optional[int], "returns Optional[int], but CountOrders is a Query[int]"),
        (ListNames, list[int], "returns list[int], but ListNames is a Query[list[str]]"),
        (ListNames, dict[str, str], "but ListNames is a Query[list[str]]"),
    ],
    ids=lambda v: getattr(v, "__name__", repr(v)),
)
def test_query_result_type_rejected(mediator: HandlerMediator, query: type, result: _Any, message: str):
    import re
    with pytest.raises(IncompatibleHandlerError, match=re.escape(message)):
        mediator.register_handler(query, _query_handler(query, result))
    assert not mediator.has_handler(query)


def test_query_result_check_applies_to_decorator(mediator: HandlerMediator):
    with pytest.raises(IncompatibleHandlerError, match="returns str, but CountOrders"):
        @mediator.register(CountOrders)
        class WrongResultHandler(QueryHandler[CountOrders, str]):
            async def handle(self, query: CountOrders) -> str:
                return "many"


def test_generic_query_result_with_type_variable_is_not_checked(mediator: HandlerMediator):
    T = _TypeVar("T")

    @dataclass
    class Page(Query[list[T]], _Generic[T]):
        pass

    mediator.register_handler(Page, _query_handler(Page[str], list[str]))
    mediator.register_handler(Page, _query_handler(Page[str], list[int]))  # T unknown: allowed


@dataclass
class SubDummyCommand(DummyCommand):
    extra: str = ""


@pytest.mark.asyncio
async def test_subclass_message_is_not_resolved_to_base_handler(mediator: HandlerMediator):
    mediator.register_handler(DummyCommand, DummyCommandHandler())

    with pytest.raises(HandlerNotFoundError) as exc_info:
        await mediator.send(SubDummyCommand(data="x", extra="y"))

    message = str(exc_info.value)
    assert message.startswith("No handler registered for SubDummyCommand")
    assert "base class DummyCommand" in message
    assert not isinstance(exc_info.value, IncompatibleHandlerError)


@pytest.mark.asyncio
async def test_subclass_message_resolves_once_registered(mediator: HandlerMediator):
    handled: list[DummyCommand] = []

    class RecordingHandler(CommandHandler[DummyCommand]):
        async def handle(self, command: DummyCommand) -> None:
            handled.append(command)

    handler = RecordingHandler()
    mediator.register_handler(DummyCommand, handler)
    mediator.register_handler(SubDummyCommand, handler)

    command = SubDummyCommand(data="x", extra="y")
    await mediator.send(command)

    assert handled == [command]


@pytest.mark.asyncio
async def test_not_found_without_base_handler_has_no_hint(mediator: HandlerMediator):
    with pytest.raises(HandlerNotFoundError) as exc_info:
        await mediator.send(SubDummyCommand(data="x"))

    assert str(exc_info.value) == "No handler registered for SubDummyCommand"


# --- Registration by declared type (PY-47) ------------------------------------

@pytest.mark.asyncio
async def test_add_handler_registers_for_the_declared_type() -> None:
    mediator = HandlerMediator()
    mediator.add_handler(DummyCommandHandler())

    assert mediator.registered_types() == [DummyCommand]
    await mediator.send(DummyCommand(data="x"))


@pytest.mark.asyncio
async def test_handler_decorator_creates_registers_and_returns_the_class() -> None:
    from pyline import Query, QueryHandler

    @dataclass
    class Count(Query[int]):
        pass

    mediator = HandlerMediator()

    @mediator.handler
    class CountHandler(QueryHandler[Count, int]):
        async def handle(self, query: Count) -> int:
            return 3

    assert isinstance(CountHandler, type)
    assert await mediator.send(Count()) == 3


def test_add_handler_rejects_handler_without_declared_type() -> None:
    from typing import Any, Generic, TypeVar

    T = TypeVar("T", bound=Command)

    class Bare(CommandHandler):  # type: ignore[type-arg]
        async def handle(self, command: Any) -> None: ...

    class Generic_(CommandHandler[T], Generic[T]):
        async def handle(self, command: T) -> None: ...

    class NotAMessage:
        pass

    class Odd(CommandHandler[NotAMessage]):  # type: ignore[type-var]
        async def handle(self, command: Any) -> None: ...

    mediator = HandlerMediator()
    for handler in (Bare(), Generic_(), Odd()):
        with pytest.raises(IncompatibleHandlerError, match="declares no message type"):
            mediator.add_handler(handler)
    assert mediator.registered_types() == []


def test_add_handler_still_checks_the_query_result() -> None:
    from pyline import Query, QueryHandler

    @dataclass
    class Count(Query[int]):
        pass

    class Wrong(QueryHandler[Count, str]):
        async def handle(self, query: Count) -> str:
            return ""

    with pytest.raises(IncompatibleHandlerError, match="returns str, but Count is a Query\\[int\\]"):
        HandlerMediator().add_handler(Wrong())
