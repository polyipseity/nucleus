"""The ``nucleus svc health`` verbs: one record operation per invocation.

The record format has one owner, :mod:`nucleus_svc.health_records`, and Windows
reads the same files. The read and clear half is :mod:`nucleus_svc.health`, the
verdict ``nucleus svc list`` and ``unblock`` already answer with. This module is
the argv surface the POSIX activation scripts and their suites use, so a caller
learns a command instead of sourcing a shell library that would be a second copy
of the format.

``is-blocked`` answers by status (0 blocked, 1 not); the rest print one value or
write one transition.
"""

from collections.abc import Callable, Mapping, Sequence

from nucleus_svc import console, health, health_records

"""Public API of this module."""
__all__ = ("run",)


def run(arguments: Sequence[str]) -> int:
    """Answer one health question, or write one block, and return its status."""
    if not arguments:
        console.error_line(f"health needs a verb ({', '.join(sorted(_VERBS))})")
        return 2
    verb, rest = arguments[0], tuple(arguments[1:])
    declared = _VERBS.get(verb)
    if declared is None:
        console.error_line(
            f"unknown health verb '{verb}' ({', '.join(sorted(_VERBS))})"
        )
        return 2
    arity, handler = declared
    if len(rest) != arity:
        console.error_line(f"health {verb} takes {arity} argument(s), got {len(rest)}")
        return 2
    return handler(rest)


def _clear(rest: tuple[str, ...]) -> int:
    """Clear block state and restart history, leaving the record stopped."""
    health.clear(rest[0])
    return 0


def _field(rest: tuple[str, ...]) -> int:
    """Print one field of the instance's record, empty when the record is absent."""
    print(health.field(rest[0], rest[1]))
    return 0


def _is_blocked(rest: tuple[str, ...]) -> int:
    """Answer by status: 0 when a block from this boot still stands, 1 otherwise."""
    return 0 if health.is_blocked(rest[0]) else 1


def _set_blocked(rest: tuple[str, ...]) -> int:
    """Block the instance with a failure class and the remedy an operator applies."""
    health_records.set_blocked(rest[0], rest[1], rest[2])
    return 0


def _state_file(rest: tuple[str, ...]) -> int:
    """Print the file holding the instance's record."""
    print(health_records.state_file(rest[0]))
    return 0


"""Every verb, with the argument count it takes and the operation it performs."""
_VERBS: Mapping[str, tuple[int, Callable[[tuple[str, ...]], int]]] = {
    "clear": (1, _clear),
    "field": (2, _field),
    "is-blocked": (1, _is_blocked),
    "set-blocked": (3, _set_blocked),
    "state-file": (1, _state_file),
}
