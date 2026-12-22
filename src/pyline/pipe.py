import types
from dataclasses import MISSING, asdict, fields, is_dataclass
from typing import Any, Literal, NewType, TypeVar, Union, get_args, get_origin, get_type_hints
from ._generics import generic_args
from .command import Command
from .query import Query
from .handler_mediator import HandlerMediator
from .exceptions import PipelineError
import logging

logger = logging.getLogger(__name__)


class Pipe:
    """
    Orchestrates a sequence of Commands and Queries.

    Executes a list of steps sequentially, sharing a context dictionary between them.
    Output of one step (QueryResult) can be input to the next step.

    Every `run()` starts from a copy of the initial context: the caller's dict is
    never changed, and running the same pipe again (or concurrently) gives the
    same result as the first run.

    Before the first step, `run()` calls `check()`: a step whose required
    fields neither the context nor an earlier step's declared result provides
    fails the run before anything is sent. Before each step, the values taken
    from the context are checked against the step's field types.
    """

    def __init__(
        self,
        name: str,
        context: dict[str, Any],
        steps: list[type[Command | Query[Any]]],
        mediator: HandlerMediator,
    ):
        """
        Initializes a new Pipe.

        Args:
            name (str): The name of the pipeline (for logging).
            context (dict): Initial shared context data. Copied: later changes
                to the given dict do not affect the pipe, and runs do not
                change it.
            steps (list[Command | Query]): List of Command/Query classes (not instances) to execute.
            mediator (HandlerMediator): The mediator the steps' handlers are
                registered on.
        """
        self.initial_context: dict[str, Any] = dict(context)
        self.context: dict[str, Any] = dict(context)
        """The context of the last finished run (the initial context before any run)."""
        self.name: str = name
        self.steps: list[type[Command | Query[Any]]] = steps
        self.mediator: HandlerMediator = mediator

    def check(self) -> None:
        """
        Checks, without sending anything, that every step can get its required fields.

        A field is provided by the initial context or by the result of an
        earlier query whose declared result type lists its fields (a
        dataclass or a TypedDict, as in `Query[UserDto]`). After a query whose
        result type does not (`Query[dict[str, Any]]`), later steps are not
        checked here, only when they run.

        Raises:
            PipelineError: If a step is not a dataclass, or a required field of
                a step is provided by nothing before it.
        """
        available = set(self.initial_context)
        for step in self.steps:
            if not is_dataclass(step):
                raise PipelineError(f"Step {step.__name__} must be a dataclass")
            missing = [
                f.name for f in fields(step)
                if f.name not in available and f.default is MISSING and f.default_factory is MISSING
            ]
            if missing:
                raise PipelineError(
                    f"Step '{step.__name__}' is missing required parameters in context: {', '.join(missing)}"
                )
            if issubclass(step, Query):
                provided = _result_fields(step)
                if provided is None:
                    return
                available |= provided

    def context_to_params(
        self, step: type[Command | Query[Any]], context: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """
        Maps context data to the parameters of a step (dataclass).

        Args:
            step (Command | Query): The step class to prepare parameters for.
            context (dict, optional): The context to read. Defaults to `self.context`.

        Returns:
            dict: A dictionary of parameters extracted from the context.

        Raises:
            PipelineError: If the step is not a dataclass, if required
                parameters are missing, or if a value does not fit its field's
                type.
        """
        if not is_dataclass(step):
            raise PipelineError(f"Step {step.__name__} must be a dataclass")

        if context is None:
            context = self.context
        step_fields = fields(step)
        missing_keys = [
            f.name
            for f in step_fields
            if f.name not in context
            and f.default is MISSING
            and f.default_factory is MISSING
        ]
        if missing_keys:
            raise PipelineError(
                f"Step '{step.__name__}' is missing required parameters in context: {', '.join(missing_keys)}"
            )

        step_keys = [f.name for f in step_fields]
        params = {key: context[key] for key in step_keys if key in context}
        _check_types(step, params)
        return params

    async def run(self) -> dict[str, Any]:
        """
        Executes the pipeline steps sequentially.

        Starts from a copy of the initial context and merges each step's result
        into it. Logs progress and execution details.

        Returns:
            dict: The final context of this run, also stored in `self.context`.

        Raises:
            PipelineError: From `check()` before any step runs; or when a step
                gets a value of the wrong type, a required value is missing,
                or a step returns an unsupported result.
        """
        self.check()
        context = dict(self.initial_context)
        logger.info(f"Running pipe: {self.name}")
        for idx, step in enumerate(self.steps):
            logger.info(f"Running step {idx + 1} of {len(self.steps)}")
            result = await self.mediator.send(step(**self.context_to_params(step, context)))
            if result is not None:
                if isinstance(result, dict):
                    context.update(result)
                elif is_dataclass(result) and not isinstance(result, type):
                    context.update(asdict(result))
                elif hasattr(result, "__dict__"):
                    context.update(result.__dict__)
                elif hasattr(result, "__slots__"):
                    slots_dict = {
                        slot: getattr(result, slot)
                        for slot in result.__slots__
                        if hasattr(result, slot)
                    }
                    context.update(slots_dict)
                else:
                    raise PipelineError(
                        f"Step {step.__name__} returned an unsupported result type: {type(result).__name__}. "
                        "Result must be a dict, dataclass, or object with __dict__ or __slots__."
                    )
            logger.info(f"Step {idx + 1} completed.")
        logger.info(f"Pipe {self.name} completed.")
        self.context = context
        return context


def _result_fields(step: type[Query[Any]]) -> set[str] | None:
    """The fields a query's declared result provides, or None when unknown."""
    args = generic_args(step, (Query,))
    result = args[0] if args else None
    if isinstance(result, type) and is_dataclass(result):
        return {f.name for f in fields(result)}
    if isinstance(result, type) and issubclass(result, dict) and hasattr(result, "__total__"):
        return set(result.__annotations__)  # a TypedDict
    return None


def _check_types(step: type, params: dict[str, Any]) -> None:
    """Raises PipelineError when a value does not fit the type of its field."""
    try:
        hints = get_type_hints(step)
    except Exception:  # unresolvable annotations: nothing to check against
        return
    for name, value in params.items():
        hint = hints.get(name, Any)
        if not _conforms(value, hint):
            raise PipelineError(
                f"Step '{step.__name__}' expects {name} of type {_hint_name(hint)}, "
                f"got {type(value).__name__}: {value!r}"
            )


def _conforms(value: Any, hint: Any) -> bool:
    """
    Whether a value fits a type hint, checked shallowly and leniently: the
    outer type only (`list[int]` checks for a list), ints for floats, and
    True for anything it cannot check (Any, type variables, protocols, ...).
    """
    if hint is Any or isinstance(hint, TypeVar):
        return True
    if hint is None or hint is type(None):
        return value is None
    origin = get_origin(hint)
    if origin is Union or origin is types.UnionType:
        return any(_conforms(value, arg) for arg in get_args(hint))
    if origin is Literal:
        return value in get_args(hint)
    if isinstance(hint, NewType):
        return _conforms(value, hint.__supertype__)
    if origin is not None:
        hint = origin
    if hint is float:
        return isinstance(value, (int, float))
    if hint is complex:
        return isinstance(value, (int, float, complex))
    if not isinstance(hint, type):
        return True
    try:
        return isinstance(value, hint)
    except TypeError:  # protocols that are not runtime checkable, and the like
        return True


def _hint_name(hint: Any) -> str:
    return hint.__name__ if isinstance(hint, type) else str(hint).replace("typing.", "")
