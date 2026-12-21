import pytest
from dataclasses import dataclass
from pyline import Command, Query, QueryResult, CommandHandler, QueryHandler
from pyline.handler_mediator import HandlerMediator
from pyline.exceptions import HandlerNotFoundError

@dataclass
class DummyCommand(Command):
    data: str

class DummyCommandHandler(CommandHandler):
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
    
    with pytest.raises(HandlerNotFoundError) as exc_info:
        await mediator.send(DummyCommand(data="test"))
        
    assert "Incompatible handler for DummyCommand" in str(exc_info.value)


@pytest.mark.asyncio
async def test_register_decorator(mediator: HandlerMediator):
    @mediator.register(DummyCommand)
    class DecoratedHandler(CommandHandler):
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
    class InjectableHandler(CommandHandler):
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
    class InjectableHandler(CommandHandler):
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

    class RecordingHandler(CommandHandler):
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

    class BoomHandler(CommandHandler):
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
