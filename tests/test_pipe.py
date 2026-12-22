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

def test_pipe_requires_a_mediator():
    with pytest.raises(TypeError, match="mediator"):
        Pipe("NoMediator", {}, [])  # type: ignore[call-arg]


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


def test_pipe_module_does_not_import_the_global_mediator():
    import pyline.pipe

    assert not hasattr(pyline.pipe, "default_mediator")
    assert not hasattr(pyline.pipe, "mediator")


# --- Wiring check and value types (PY-47) ---------------------------------------

from typing import Any as _Any, Literal as _Literal, NewType as _NewType, Protocol as _Protocol, TypedDict as _TypedDict, TypeVar as _TypeVar


@dataclass
class Placed(Command):
    order_id: int


@dataclass
class PriceDto:
    price: float


@dataclass
class GetPrice(Query[PriceDto]):
    order_id: int


@dataclass
class Charge(Command):
    order_id: int
    price: float


class PriceDict(_TypedDict):
    price: float


@dataclass
class GetPriceDict(Query[PriceDict]):
    order_id: int


@dataclass
class GetAnything(Query[dict[str, _Any]]):
    order_id: int


def _wired_mediator(log: list[str]) -> HandlerMediator:
    m = HandlerMediator()

    class PlacedHandler(CommandHandler[Placed]):
        async def handle(self, command: Placed) -> None:
            log.append("placed")

    class PriceHandler(QueryHandler[GetPrice, PriceDto]):
        async def handle(self, query: GetPrice) -> PriceDto:
            return PriceDto(price=9.5)

    class PriceDictHandler(QueryHandler[GetPriceDict, PriceDict]):
        async def handle(self, query: GetPriceDict) -> PriceDict:
            return {"price": 3}

    class AnythingHandler(QueryHandler[GetAnything, dict[str, _Any]]):
        async def handle(self, query: GetAnything) -> dict[str, _Any]:
            return {"price": "free"}

    class ChargeHandler(CommandHandler[Charge]):
        async def handle(self, command: Charge) -> None:
            log.append(f"charged {command.price}")

    for handler in (PlacedHandler(), PriceHandler(), PriceDictHandler(), AnythingHandler(), ChargeHandler()):
        m.add_handler(handler)
    return m


@pytest.mark.asyncio
async def test_check_follows_declared_results() -> None:
    log: list[str] = []
    m = _wired_mediator(log)
    for query in (GetPrice, GetPriceDict):
        pipe = Pipe("ok", {"order_id": 1}, [Placed, query, Charge], mediator=m)
        pipe.check()
        await pipe.run()
    assert log == ["placed", "charged 9.5", "placed", "charged 3"]  # an int is fine for a float


@pytest.mark.asyncio
async def test_miswired_pipe_fails_before_any_step_runs() -> None:
    log: list[str] = []
    pipe = Pipe("no price", {"order_id": 1}, [Placed, Charge], mediator=_wired_mediator(log))

    with pytest.raises(PipelineError, match="Step 'Charge' is missing required parameters in context: price"):
        pipe.check()
    with pytest.raises(PipelineError, match="Charge"):
        await pipe.run()
    assert log == []  # Placed did not run


def test_check_rejects_non_dataclass_step() -> None:
    class NotADataclass(Command):
        pass

    with pytest.raises(PipelineError, match="Step NotADataclass must be a dataclass"):
        Pipe("x", {}, [NotADataclass], mediator=HandlerMediator()).check()


@pytest.mark.asyncio
async def test_undeclared_result_stops_the_check_and_values_are_checked_when_run() -> None:
    log: list[str] = []
    pipe = Pipe("loose", {"order_id": 1}, [GetAnything, Charge], mediator=_wired_mediator(log))
    pipe.check()  # GetAnything may provide "price": cannot tell

    with pytest.raises(PipelineError, match="Step 'Charge' expects price of type float, got str: 'free'"):
        await pipe.run()
    assert log == []


@pytest.mark.asyncio
async def test_wrong_initial_value_type_is_reported() -> None:
    pipe = Pipe("bad id", {"order_id": "1"}, [Placed], mediator=_wired_mediator([]))
    with pytest.raises(PipelineError, match="expects order_id of type int, got str: '1'"):
        await pipe.run()


UserId = _NewType("UserId", int)
T = _TypeVar("T")


class Named(_Protocol):
    name: str


@pytest.mark.parametrize(
    ("hint", "good", "bad"),
    [
        (int | None, None, "x"),
        (_Literal["a", "b"], "a", "c"),
        (UserId, 5, "5"),
        (list[int], [1], (1,)),
        (complex, 1.5, "1"),
        (type(None), None, 0),
    ],
)
def test_conforms(hint: _Any, good: _Any, bad: _Any) -> None:
    from pyline.pipe import _conforms

    assert _conforms(good, hint) and not _conforms(bad, hint)


@pytest.mark.parametrize("hint", [_Any, T, Named, "Unresolved"])
def test_conforms_accepts_what_it_cannot_check(hint: _Any) -> None:
    from pyline.pipe import _conforms

    assert _conforms(object(), hint)


def test_unresolvable_annotations_are_not_checked() -> None:
    from pyline.pipe import _check_types

    @dataclass
    class Later(Command):
        value: "NotDefinedAnywhere"  # type: ignore[name-defined]  # noqa: F821

    _check_types(Later, {"value": object()})


def test_hint_names() -> None:
    from pyline.pipe import _hint_name

    assert _hint_name(int) == "int"
    assert _hint_name(int | None) == "int | None"
    assert _hint_name(_Literal["a"]) == "Literal['a']"


def test_context_to_params_rejects_non_dataclass_step() -> None:
    class Plain(Command):
        pass

    with pytest.raises(PipelineError, match="Step Plain must be a dataclass"):
        Pipe("x", {}, [], mediator=HandlerMediator()).context_to_params(Plain)
