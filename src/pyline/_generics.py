"""
Type checks done at registration and subscription time.

Internal: used by `HandlerMediator.register_handler` and `EventBus.subscribe`
to compare the message or event type a handler declares in its generic base
(`CommandHandler[CreateUser]`, `QueryHandler[GetUser, R]`,
`EventHandler[UserCreated]`) with what it is wired to.
"""
import types
from typing import Any, TypeVar, Union, get_args, get_origin

from .command import CommandHandler
from .exceptions import IncompatibleHandlerError
from .query import Query, QueryHandler


def generic_args(cls: type, origins: tuple[type, ...]) -> tuple[Any, ...]:
    """
    Returns the type arguments of the first base of `cls` (or of its ancestors)
    that parameterizes one of `origins`, such as `(CreateUser,)` for
    `class H(CommandHandler[CreateUser])`. Empty when none is parameterized.
    """
    for klass in cls.__mro__:
        for base in klass.__dict__.get("__orig_bases__", ()):
            if get_origin(base) in origins:
                return get_args(base)
    return ()


def check_declared_type(component: type, handler: object) -> None:
    """
    Rejects a handler registered for a message type it does not declare, and
    a query handler whose declared result the query does not accept.
    """
    handler_args = generic_args(type(handler), (CommandHandler, QueryHandler))
    if not handler_args:
        return

    declared = get_origin(handler_args[0]) or handler_args[0]
    if isinstance(declared, type) and not issubclass(component, declared):
        raise IncompatibleHandlerError(
            f"{type(handler).__name__} handles {declared.__name__}, "
            f"cannot be registered for {component.__name__}"
        )

    if len(handler_args) == 2:
        query_args = generic_args(component, (Query,))
        if query_args and not _result_compatible(handler_args[1], query_args[0]):
            raise IncompatibleHandlerError(
                f"{type(handler).__name__} returns {_type_name(handler_args[1])}, "
                f"but {component.__name__} is a Query[{_type_name(query_args[0])}]"
            )


def _result_compatible(actual: Any, declared: Any) -> bool:
    """
    Tells whether a handler returning `actual` satisfies a query declaring
    `declared`. Conservative: True whenever the answer is not certain (`Any`,
    type variables, forward references, `Literal`, `Annotated`, ...).
    """
    actual, declared = _none_to_type(actual), _none_to_type(declared)
    if _unknown(actual) or _unknown(declared) or actual == declared:
        return True

    actual_members, declared_members = _union_members(actual), _union_members(declared)
    if actual_members or declared_members:
        return all(
            any(_result_compatible(a, d) for d in declared_members or (declared,))
            for a in actual_members or (actual,)
        )

    actual_origin = get_origin(actual) or actual
    declared_origin = get_origin(declared) or declared
    if not isinstance(actual_origin, type) or not isinstance(declared_origin, type):
        return True
    if not issubclass(actual_origin, declared_origin):
        return False

    actual_args, declared_args = get_args(actual), get_args(declared)
    if not actual_args or not declared_args or len(actual_args) != len(declared_args):
        return True
    return all(_result_compatible(a, d) for a, d in zip(actual_args, declared_args))


def _none_to_type(tp: Any) -> Any:
    return type(None) if tp is None else tp


def _unknown(tp: Any) -> bool:
    return tp is Any or isinstance(tp, (TypeVar, str)) or tp is Ellipsis


def _union_members(tp: Any) -> tuple[Any, ...]:
    if get_origin(tp) in (Union, types.UnionType):
        return get_args(tp)
    return ()


def _type_name(tp: Any) -> str:
    if isinstance(tp, type) and not get_args(tp):
        return tp.__name__
    return repr(tp).replace("typing.", "")


def declared_message_type(handler: object, origins: tuple[type, ...]) -> type | None:
    """
    The message or event class a handler declares in its first generic
    argument, such as `UserCreated` for `EventHandler[UserCreated]`; None for a
    bare handler or one parameterized by a type variable.
    """
    args = generic_args(type(handler), origins)
    if not args:
        return None
    declared = get_origin(args[0]) or args[0]
    return declared if isinstance(declared, type) else None
