import warnings
from dataclasses import MISSING, asdict, fields, is_dataclass
from typing import Any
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
    """

    def __init__(
        self,
        name: str,
        context: dict[str, Any],
        steps: list[type[Command | Query[Any]]],
        mediator: HandlerMediator | None = None,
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
                registered on. Omitting it falls back to the module-level
                `pyline.mediator` and is deprecated: it emits a
                `DeprecationWarning`, and 5.0 will require it.
        """
        self.initial_context: dict[str, Any] = dict(context)
        self.context: dict[str, Any] = dict(context)
        """The context of the last finished run (the initial context before any run)."""
        self.name: str = name
        self.steps: list[type[Command | Query[Any]]] = steps
        if mediator is None:
            warnings.warn(
                "Pipe without mediator= uses the module-level pyline.mediator; pass the "
                "mediator the steps are registered on. The default will be removed in 5.0.",
                DeprecationWarning,
                stacklevel=2,
            )
            # Imported here: the package creates the module-level mediator
            # after importing this module.
            from . import mediator as default_mediator
            mediator = default_mediator
        self.mediator: HandlerMediator = mediator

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
            PipelineError: If the step is not a dataclass or if required parameters are missing.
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
        return params

    async def run(self) -> dict[str, Any]:
        """
        Executes the pipeline steps sequentially.

        Starts from a copy of the initial context and merges each step's result
        into it. Logs progress and execution details.

        Returns:
            dict: The final context of this run, also stored in `self.context`.
        """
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
