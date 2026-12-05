"""The step record, the registration decorator, ordering, and validation."""

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from nucleus.core.context import Context
from nucleus.core.platform_ import Host

"""Public API of this module."""
__all__ = ("Mode", "Scope", "Step", "register", "registered")


class Mode(StrEnum):
    """When a step runs: in every run, only in a full run, or only in a scoped one."""

    ANY = "any"
    FULL = "full"
    SCOPED = "scoped"


class Scope(StrEnum):
    """The hosts a step's timeout multiplier applies to."""

    ANY = "any"
    POSIX = "posix"
    WINDOWS = "windows"
    DARWIN = "darwin"
    LINUX = "linux"


@dataclass(frozen=True, slots=True)
class Step:
    """One provisioning step: its identity, applicability, deadline, and body."""

    id: str
    number: int
    name: str
    platform: Host | None
    mode: Mode
    requires: str | None
    timeout_multiplier: float
    timeout_scope: Scope
    run: Callable[[Context], int]


"""Every step registered so far, in registration order."""
_STEPS: list[Step] = []


def register(
    *,
    id: str,
    number: int,
    name: str,
    platform: Host | None = None,
    mode: Mode = Mode.ANY,
    requires: str | None = None,
    timeout_multiplier: float = 1.0,
    timeout_scope: Scope = Scope.ANY,
) -> Callable[[Callable[[Context], int]], Callable[[Context], int]]:
    """Return a decorator that records ``run`` as a step and returns it unchanged.

    Validation happens when the decorator is applied, which is the moment the
    record enters the registry, so a bad declaration fails at import time rather
    than at run time. A rejected registration adds nothing to the registry.
    """

    def decorator(run: Callable[[Context], int]) -> Callable[[Context], int]:
        """Validate and record ``run``, or raise ``ValueError`` before recording it."""
        _validate(id, number, name, timeout_multiplier)
        _STEPS.append(
            Step(
                id=id,
                number=number,
                name=name,
                platform=platform,
                mode=mode,
                requires=requires,
                timeout_multiplier=timeout_multiplier,
                timeout_scope=timeout_scope,
                run=run,
            )
        )
        return run

    return decorator


def registered() -> tuple[Step, ...]:
    """Return every registered step, ordered by number."""
    return tuple(sorted(_STEPS, key=lambda step: step.number))


def _validate(id: str, number: int, name: str, timeout_multiplier: float) -> None:
    """Raise ``ValueError`` when a declaration cannot join the registry."""
    if not id:
        raise ValueError("step id must not be empty")
    if not name:
        raise ValueError("step name must not be empty")
    if not timeout_multiplier > 0:
        raise ValueError(
            f"timeout multiplier must be greater than 0 (got {timeout_multiplier!r})"
        )
    if any(step.id == id for step in _STEPS):
        raise ValueError(f"duplicate step id {id!r}")
    if any(step.number == number for step in _STEPS):
        raise ValueError(f"duplicate step number {number}")
