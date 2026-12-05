"""Expected failures carried as values, so a signature states what can go wrong."""

from dataclasses import dataclass

"""Public API of this module."""
__all__ = ("Err", "Ok", "Result", "is_ok", "unwrap")


@dataclass(frozen=True, slots=True)
class Ok[T]:
    """A successful outcome holding a value."""

    value: T


@dataclass(frozen=True, slots=True)
class Err[E]:
    """A failed outcome holding an error."""

    error: E


type Result[T, E] = Ok[T] | Err[E]


def is_ok[T, E](result: Result[T, E]) -> bool:
    """Return whether ``result`` is an :class:`Ok` rather than an :class:`Err`."""
    return isinstance(result, Ok)


def unwrap[T, E](result: Result[T, E]) -> T:
    """Return the value of an :class:`Ok`, or raise ``ValueError`` carrying an :class:`Err` error."""
    if isinstance(result, Ok):
        return result.value
    raise ValueError(result.error)
