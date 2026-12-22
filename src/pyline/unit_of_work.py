import asyncio
import inspect
import logging
from contextlib import AbstractAsyncContextManager
from contextvars import ContextVar
from typing import Any, Awaitable, Callable, Generic, TypeVar

from .base_event import BaseEvent
from .exceptions import NoActiveUnitOfWorkError
from .middleware import Message

T = TypeVar("T")

logger = logging.getLogger(__name__)

AfterCommit = Callable[[], Awaitable[None] | None]
"""A callback run after a unit of work commits: a plain or an async function."""

BeforeCommit = Callable[[], Awaitable[None] | None]
"""A callback run inside a unit of work, just before it commits: a plain or an async function."""


class _Scope(Generic[T]):
    """One unit of work in progress: its value, the task that owns it and
    the callbacks to run just before and once it commits."""

    __slots__ = ("value", "task", "before_commit", "after_commit")

    def __init__(self, value: T, task: "asyncio.Task[Any] | None") -> None:
        self.value = value
        self.task = task
        self.before_commit: list[BeforeCommit] = []
        self.after_commit: list[AfterCommit] = []


class UnitOfWork(Generic[T]):
    """
    Runs every `send` inside a unit of work and hands its value to repositories.

    `UnitOfWork` is a middleware. For each `send` it enters `begin()`, an async
    context manager that starts the work and yields its value (typically a
    database session), and exits it when the handler returns or raises. The
    context manager decides what exit means: SQLAlchemy's
    `async_sessionmaker.begin` commits on success and rolls back on error.

    Handlers do not see the value. Repositories receive the `UnitOfWork`
    once, at startup, and read `current` when they run::

        uow = UnitOfWork(session_factory.begin)          # UnitOfWork[AsyncSession]
        mediator = HandlerMediator(middlewares=[uow])

        class SqlUserRepository(UserRepository):
            def __init__(self, uow: UnitOfWork[AsyncSession]) -> None:
                self.uow = uow

            async def add(self, user: User) -> None:
                self.uow.current.add(UserRow.from_domain(user))

    Rules:

    - A `send` made while a unit of work is open (a handler sending another
      command through the same mediator) joins it: one transaction, committed
      or rolled back by the outermost `send`.
    - The value belongs to the task that called `send`. Other tasks and
      threads that inherit a copy of the context (`EventBus` handlers started
      during the handler, `asyncio.gather` children, `asyncio.to_thread`) get
      `NoActiveUnitOfWorkError` from `current`: a session must not be used
      concurrently, nor after its transaction ended.
    - Each `UnitOfWork` instance is independent; use one per resource.
    - `after_commit(callback)` defers work (cache invalidation, notifying
      another system) until the outermost unit has committed; it is dropped
      if the unit rolls back.
    - `before_commit(callback)` runs work inside the transaction, after the
      handler returned and just before the commit (writing events to an
      outbox); if it raises, the unit rolls back.
    - It is also an event middleware: `EventBus(middlewares=[uow])` runs each
      event handler in a unit of its own (handlers run in their own tasks,
      so they never join the publisher's unit).

    Args:
        begin: Called once per unit of work; returns an async context manager
            that yields the value repositories need.
    """

    def __init__(self, begin: Callable[[], AbstractAsyncContextManager[T]]) -> None:
        self._begin = begin
        self._scope: ContextVar[_Scope[T] | None] = ContextVar(
            f"pyline_unit_of_work_{id(self)}", default=None
        )

    @property
    def active(self) -> bool:
        """True inside a unit of work owned by the current task."""
        return self._own_scope() is not None

    @property
    def current(self) -> T:
        """
        The value yielded by `begin()` for the unit of work in progress.

        Raises:
            NoActiveUnitOfWorkError: Outside a `send` wrapped by this unit of
                work, after it ended, or in a task other than the one that
                called `send`.
        """
        scope = self._own_scope()
        if scope is None:
            raise NoActiveUnitOfWorkError(
                "No active unit of work: read it from code run by HandlerMediator.send "
                "with this UnitOfWork as middleware, in the same task"
            )
        return scope.value

    def after_commit(self, callback: AfterCommit) -> None:
        """
        Runs `callback` once the unit of work in progress has committed.

        Inside a nested `send` it waits for the outermost unit, which owns
        the transaction. Callbacks run in the order they were added, in the
        task that called `send`, after the unit ended (so `current` is no
        longer readable) and before `send` returns. If the unit rolls back,
        or committing fails, they are dropped. A callback that raises is
        logged and does not stop the others; `send` still returns normally,
        because the data is already committed.

        Args:
            callback: A function taking no arguments; plain or async.

        Raises:
            NoActiveUnitOfWorkError: Outside a unit of work owned by the
                current task, like `current`: deferring work to a commit
                that is not coming (or belongs to another task) is a bug.
        """
        scope = self._own_scope()
        if scope is None:
            raise NoActiveUnitOfWorkError(
                "No active unit of work: after_commit must be called from code run by "
                "HandlerMediator.send with this UnitOfWork as middleware, in the same task"
            )
        scope.after_commit.append(callback)

    def before_commit(self, callback: BeforeCommit) -> None:
        """
        Runs `callback` inside the unit of work in progress, just before it commits.

        Callbacks run once the outermost `send` has returned, in the order
        they were added (a callback may add more), in the task that called
        `send` and with `current` still readable: work done there is part of
        the transaction. If a callback raises, the error propagates, the unit
        rolls back, and the remaining callbacks and all `after_commit`
        callbacks are skipped. They do not run if the handler raised.

        Args:
            callback: A function taking no arguments; plain or async.

        Raises:
            NoActiveUnitOfWorkError: Outside a unit of work owned by the
                current task, like `current`.
        """
        scope = self._own_scope()
        if scope is None:
            raise NoActiveUnitOfWorkError(
                "No active unit of work: before_commit must be called from code run by "
                "HandlerMediator.send with this UnitOfWork as middleware, in the same task"
            )
        scope.before_commit.append(callback)

    async def __call__(
        self, component: Message | BaseEvent, call_next: Callable[[Any], Awaitable[Any]]
    ) -> Any:
        if self._own_scope() is not None:
            return await call_next(component)

        completed = False
        async with self._begin() as value:
            scope = _Scope(value, _current_task())
            token = self._scope.set(scope)
            try:
                result = await call_next(component)
                await _run_before_commit(scope.before_commit)
                completed = True
            finally:
                self._scope.reset(token)
        # Leaving `begin()` without an error means the unit committed. A
        # context manager that swallowed the handler's error did not.
        if completed:
            await _run_after_commit(scope.after_commit)
            return result
        return None

    def _own_scope(self) -> "_Scope[T] | None":
        scope = self._scope.get()
        # Another task (EventBus handler, gather child) or a thread
        # (asyncio.to_thread) may carry a copy of this context: not the owner.
        if scope is None or scope.task is not _current_task():
            return None
        return scope


async def _run_before_commit(callbacks: list[BeforeCommit]) -> None:
    index = 0
    while index < len(callbacks):  # a callback may add more
        outcome = callbacks[index]()
        if inspect.isawaitable(outcome):
            await outcome
        index += 1


async def _run_after_commit(callbacks: list[AfterCommit]) -> None:
    for callback in callbacks:
        try:
            outcome = callback()
            if inspect.isawaitable(outcome):
                await outcome
        except Exception:
            logger.error(
                f"Error in after_commit callback {getattr(callback, '__qualname__', callback)!r}",
                exc_info=True,
            )


def _current_task() -> "asyncio.Task[Any] | None":
    try:
        return asyncio.current_task()
    except RuntimeError:  # no running event loop
        return None
