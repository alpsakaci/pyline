import asyncio
from contextlib import AbstractAsyncContextManager
from contextvars import ContextVar
from typing import Any, Callable, Generic, TypeVar

from .exceptions import NoActiveUnitOfWorkError
from .middleware import CallNext, Message

T = TypeVar("T")


class _Scope(Generic[T]):
    """One unit of work in progress: its value and the task that owns it."""

    __slots__ = ("value", "task")

    def __init__(self, value: T, task: "asyncio.Task[Any] | None") -> None:
        self.value = value
        self.task = task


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

    async def __call__(self, component: Message, call_next: CallNext) -> Any:
        if self._own_scope() is not None:
            return await call_next(component)

        async with self._begin() as value:
            token = self._scope.set(_Scope(value, _current_task()))
            try:
                return await call_next(component)
            finally:
                self._scope.reset(token)

    def _own_scope(self) -> "_Scope[T] | None":
        scope = self._scope.get()
        # Another task (EventBus handler, gather child) or a thread
        # (asyncio.to_thread) may carry a copy of this context: not the owner.
        if scope is None or scope.task is not _current_task():
            return None
        return scope


def _current_task() -> "asyncio.Task[Any] | None":
    try:
        return asyncio.current_task()
    except RuntimeError:  # no running event loop
        return None
