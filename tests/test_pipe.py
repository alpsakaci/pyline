import pytest
from dataclasses import dataclass
from typing import Any
from pyline.command import Command, CommandHandler
from pyline.query import Query, QueryResult, QueryHandler
from pyline.handler_mediator import HandlerMediator
from pyline.pipe import Pipe
from pyline.exceptions import PipelineError

@dataclass
class Step1Command(Command):
    initial_val: int

class Step1CommandHandler(CommandHandler[Step1Command]):
    async def handle(self, command: Step1Command) -> None:
        pass # Command returns nothing, modifies state in real app, but here we just pass

@dataclass
class Step2Query(Query):
    initial_val: int

@dataclass
class Step2QueryResult(QueryResult):
    processed_val: int

class Step2QueryHandler(QueryHandler):
    async def handle(self, query: Step2Query) -> Step2QueryResult:
        return Step2QueryResult(processed_val=query.initial_val * 2)

@dataclass
class Step3Command(Command):
    processed_val: int

class Step3CommandHandler(CommandHandler[Step3Command]):
    async def handle(self, command: Step3Command) -> None:
        pass  # Dummy handler for Step 3

class NonDataclassCommand(Command):
    pass

@pytest.fixture
def mediator() -> HandlerMediator:
    m = HandlerMediator()
    m.register_handler(Step1Command, Step1CommandHandler())
    m.register_handler(Step2Query, Step2QueryHandler())
    m.register_handler(Step3Command, Step3CommandHandler())
    return m

@pytest.mark.asyncio
async def test_pipe_execution_success(mediator: HandlerMediator):
    context: dict[str, Any] = {"initial_val": 5}
    pipe = Pipe(
        name="TestPipe",
        context=context,
        steps=[Step1Command, Step2Query, Step3Command],
        mediator=mediator
    )
    
    result = await pipe.run()

    assert result == {"initial_val": 5, "processed_val": 10}
    assert pipe.context == result
    assert context == {"initial_val": 5}  # the caller's dict is not changed

@pytest.mark.asyncio
async def test_pipe_raises_pipeline_error_for_non_dataclass(mediator: HandlerMediator):
    context: dict[str, Any] = {}
    pipe = Pipe(
        name="ErrorPipe",
        context=context,
        steps=[NonDataclassCommand],
        mediator=mediator
    )
    
    with pytest.raises(PipelineError) as exc_info:
        await pipe.run()
        
    assert "Step NonDataclassCommand must be a dataclass" in str(exc_info.value)

@pytest.mark.asyncio
async def test_pipe_uses_default_mediator():
    from pyline import mediator as default_mediator
    
    # We will register a dummy step to the default mediator just for this test
    @dataclass
    class DefaultMedQuery(Query):
        val: int
    
    @dataclass
    class DefaultMedQueryResult(QueryResult):
        out: int

    class DefaultMedQueryHandler(QueryHandler):
        async def handle(self, query: DefaultMedQuery) -> DefaultMedQueryResult:
            return DefaultMedQueryResult(out=query.val)
            
    default_mediator.register_handler(DefaultMedQuery, DefaultMedQueryHandler())
    
    context = {"val": 42}
    with pytest.warns(DeprecationWarning, match="Pipe without mediator= uses the module-level pyline.mediator"):
        pipe = Pipe("DefaultMedPipe", context, [DefaultMedQuery])
    assert pipe.mediator is default_mediator
    result = await pipe.run()

    assert result["out"] == 42


@pytest.mark.asyncio
async def test_pipe_logging(mediator: HandlerMediator, caplog):
    import logging
    caplog.set_level(logging.INFO)
    context: dict[str, Any] = {"val": 10}
    
    @dataclass
    class LogQuery(Query):
        val: int
        
    class LogQueryHandler(QueryHandler):
        async def handle(self, query: LogQuery) -> None: # QueryResult should really be returned, but None tests the if result is not None branch
            return None
            
    mediator.register_handler(LogQuery, LogQueryHandler())
    
    pipe = Pipe("LogPipe", context, [LogQuery], mediator=mediator)
    await pipe.run()
    
    assert "Running pipe: LogPipe" in caplog.text
    assert "Running step 1 of 1" in caplog.text
    assert "Step 1 completed." in caplog.text
    assert "Pipe LogPipe completed." in caplog.text

@pytest.mark.asyncio
async def test_pipe_missing_context_param(mediator: HandlerMediator):
    @dataclass
    class MissingParamQuery(Query):
        required_val: int
        
    class MissingParamQueryHandler(QueryHandler):
        async def handle(self, query: MissingParamQuery) -> None:
            return None
            
    mediator.register_handler(MissingParamQuery, MissingParamQueryHandler())
    
    context: dict[str, Any] = {} # Missing 'required_val'
    pipe = Pipe("MissingParamPipe", context, [MissingParamQuery], mediator=mediator)
    
    with pytest.raises(PipelineError) as exc_info:
        await pipe.run()
    assert "is missing required parameters in context: required_val" in str(exc_info.value)


@pytest.mark.asyncio
async def test_pipe_different_result_types(mediator: HandlerMediator):
    # 1. Dict result
    @dataclass
    class DictQuery(Query):
        val: int
    class DictQueryHandler(QueryHandler):
        async def handle(self, query: DictQuery) -> dict:
            return {"dict_val": query.val + 1}
            
    # 2. Slots result
    class SlotsResult:
        __slots__ = ["slots_val"]
        def __init__(self, slots_val):
            self.slots_val = slots_val
            
    @dataclass
    class SlotsQuery(Query):
        val: int
    class SlotsQueryHandler(QueryHandler):
        async def handle(self, query: SlotsQuery) -> SlotsResult:
            return SlotsResult(slots_val=query.val + 2)

    # 3. Standard result with __dict__
    class StandardResult:
        def __init__(self, dict_object_val):
            self.dict_object_val = dict_object_val
            
    @dataclass
    class StandardQuery(Query):
        val: int
    class StandardQueryHandler(QueryHandler):
        async def handle(self, query: StandardQuery) -> StandardResult:
            return StandardResult(dict_object_val=query.val + 3)

    # 4. Unsupported result type
    @dataclass
    class UnsupportedQuery(Query):
        pass
    class UnsupportedQueryHandler(QueryHandler):
        async def handle(self, query: UnsupportedQuery) -> list:
            return [1, 2, 3] # List is unsupported

    mediator.register_handler(DictQuery, DictQueryHandler())
    mediator.register_handler(SlotsQuery, SlotsQueryHandler())
    mediator.register_handler(StandardQuery, StandardQueryHandler())
    mediator.register_handler(UnsupportedQuery, UnsupportedQueryHandler())
    
    # Run pipeline with dict, slots, and standard __dict__ object
    context = {"val": 10}
    pipe = Pipe("ResultTypesPipe", context, [DictQuery, SlotsQuery, StandardQuery], mediator=mediator)
    result = await pipe.run()

    assert result["dict_val"] == 11
    assert result["slots_val"] == 12
    assert result["dict_object_val"] == 13
    
    # Run pipeline with unsupported result type
    pipe_err = Pipe("ErrorPipe", {}, [UnsupportedQuery], mediator=mediator)
    with pytest.raises(PipelineError) as exc_info:
        await pipe_err.run()
    assert "returned an unsupported result type" in str(exc_info.value)


@dataclass
class IncrementQuery(Query[dict[str, int]]):
    x: int


class IncrementQueryHandler(QueryHandler[IncrementQuery, dict[str, int]]):
    async def handle(self, query: IncrementQuery) -> dict[str, int]:
        return {"x": query.x + 1}


@pytest.fixture
def increment_mediator() -> HandlerMediator:
    m = HandlerMediator()
    m.register_handler(IncrementQuery, IncrementQueryHandler())
    return m


@pytest.mark.asyncio
async def test_pipe_runs_are_repeatable(increment_mediator: HandlerMediator):
    pipe = Pipe("Twice", {"x": 1}, [IncrementQuery, IncrementQuery], mediator=increment_mediator)

    assert await pipe.run() == {"x": 3}
    assert await pipe.run() == {"x": 3}


@pytest.mark.asyncio
async def test_pipe_does_not_follow_later_changes_to_caller_dict(increment_mediator: HandlerMediator):
    context = {"x": 1}
    pipe = Pipe("Copy", context, [IncrementQuery], mediator=increment_mediator)
    context["x"] = 100

    assert await pipe.run() == {"x": 2}
    assert context == {"x": 100}


@pytest.mark.asyncio
async def test_concurrent_runs_of_one_pipe_are_isolated():
    import asyncio

    @dataclass
    class SlowIncrement(Query[dict[str, int]]):
        x: int

    class SlowIncrementHandler(QueryHandler[SlowIncrement, dict[str, int]]):
        async def handle(self, query: SlowIncrement) -> dict[str, int]:
            await asyncio.sleep(0)
            return {"x": query.x + 1}

    m = HandlerMediator()
    m.register_handler(SlowIncrement, SlowIncrementHandler())
    pipe = Pipe("Concurrent", {"x": 1}, [SlowIncrement, SlowIncrement], mediator=m)

    assert await asyncio.gather(pipe.run(), pipe.run(), pipe.run()) == [{"x": 3}] * 3


@pytest.mark.asyncio
async def test_failed_run_keeps_last_finished_context(increment_mediator: HandlerMediator):
    @dataclass
    class NeedsY(Query[dict[str, int]]):
        y: int

    pipe = Pipe("Fails", {"x": 1}, [IncrementQuery, NeedsY], mediator=increment_mediator)
    with pytest.raises(PipelineError):
        await pipe.run()

    assert pipe.context == {"x": 1}


def test_pipe_is_not_abstract():
    from abc import ABC
    assert not issubclass(Pipe, ABC)



def test_context_to_params_defaults_to_pipe_context(increment_mediator: HandlerMediator):
    pipe = Pipe("Params", {"x": 7, "unused": 1}, [IncrementQuery], mediator=increment_mediator)

    assert pipe.context_to_params(IncrementQuery) == {"x": 7}
    assert pipe.context_to_params(IncrementQuery, {"x": 8}) == {"x": 8}


def test_pipe_is_exported_from_package_root():
    import pyline
    from pyline.pipe import Pipe as ModulePipe

    assert pyline.Pipe is ModulePipe
    assert "Pipe" in pyline.__all__


def test_pipe_with_mediator_does_not_warn():
    import warnings as w
    from pyline import HandlerMediator

    with w.catch_warnings():
        w.simplefilter("error")
        Pipe("explicit", {}, [], mediator=HandlerMediator())


def test_pipe_module_does_not_import_the_global_mediator():
    import pyline.pipe

    assert not hasattr(pyline.pipe, "default_mediator")
    assert not hasattr(pyline.pipe, "mediator")
