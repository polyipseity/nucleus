"""The step and outcome records, the registry, and the tokens a run shares.

A command owns one registry, so two commands whose step numbers overlap never
see each other's steps: ``nucleus check`` registers its thirteen and
``nucleus test`` its four, and each reads only its own table. The record carries
every field a command may declare, and a command reads only the fields it
declares. Every step carries a kebab-case id for code and a display name for
the console and log.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from nucleus.core.identity import Identity
from nucleus.core.platform_ import Host

"""Public API of this module."""
__all__ = (
    "Mode",
    "Outcome",
    "Registry",
    "Scope",
    "Status",
    "Step",
)


class Mode(StrEnum):
    """Which runs a step applies to: every run, only a full one, or only a scoped one."""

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


class Status(StrEnum):
    """A step's verdict: it passed, it failed, or it was not selected."""

    PASS = "pass"
    FAIL = "fail"
    SKIP = "skip"


"""The prerequisite tokens a step may declare; no token is the empty tuple."""
_REQUIREMENTS = frozenset({"deployed-host", "network", "nix", "sops-machine-key"})


@dataclass(frozen=True, slots=True)
class Step[ContextT]:
    """One step: its identity, applicability, deadline, tools, and body.

    ``run`` receives the run's context and the caller's positional paths. ``id``
    is the kebab-case handle a command selects and streams by, and ``name`` is
    the display name every console and log line prints. ``requires`` names the
    prerequisite tokens the run must satisfy, each of which skips the step when
    the command's predicate reports it unmet, ``multiplier`` scales the run's
    base deadline within ``scope`` on ``platform``, and ``tools`` are the
    commands a run must find before it starts the step. ``prepare`` runs once
    per run before dispatch, which is how the configuration eval provisions its
    CI key before the prerequisite that gates it is asked.
    """

    number: int
    name: str
    run: Callable[[ContextT, tuple[str, ...]], int]
    id: str = ""
    mode: Mode = Mode.ANY
    requires: tuple[str, ...] = ()
    multiplier: float = 1.0
    scope: Scope = Scope.ANY
    platform: Host | None = None
    tools: tuple[str, ...] = ()
    prepare: Callable[[Path], int] | None = None


@dataclass(frozen=True, slots=True)
class Outcome[ContextT]:
    """One step's verdict, the detail behind it, and how long it took."""

    step: Step[ContextT]
    status: Status
    detail: str
    seconds: float


class Registry[ContextT]:
    """One command's steps, keyed by the number each one claims.

    Registration happens at import time, so a bad declaration fails loudly
    instead of disappearing from a run.
    """

    def __init__(self) -> None:
        """Start with an empty table."""
        self._steps: dict[int, Step[ContextT]] = {}

    def register(self, step: Step[ContextT]) -> None:
        """Record ``step``, or raise ``ValueError`` before recording anything.

        The number must fit the two-digit form every step uses, the id must be a
        required kebab-case handle without a digit, the name must be a display
        name outside Title Case, the multiplier must be positive, every
        prerequisite must be a known token, and neither a number nor an id
        another step claims may be reused.
        """
        _validate(step, self._steps)
        self._steps[step.number] = step

    def registered(self) -> tuple[Step[ContextT], ...]:
        """Return every registered step, ordered by number."""
        return tuple(sorted(self._steps.values(), key=lambda step: step.number))


def _validate[ContextT](
    step: Step[ContextT], existing: Mapping[int, Step[ContextT]]
) -> None:
    """Raise ``ValueError`` when ``step`` cannot join ``existing``."""
    if not 1 <= step.number <= 99:
        raise ValueError(f"step number must be 1-99, got {step.number}")
    if not step.id:
        raise ValueError(f"step {step.number:02d} must carry a kebab-case id")
    if any(character.isdigit() for character in step.id):
        raise ValueError(f"step id '{step.id}' contains a forbidden digit")
    Identity(step.id, step.name)
    if not step.multiplier > 0:
        raise ValueError(
            f"timeout multiplier must be greater than 0, got {step.multiplier!r}"
        )
    expected = "|".join(sorted(_REQUIREMENTS))
    for token in step.requires:
        if token not in _REQUIREMENTS:
            raise ValueError(f"unknown requires token '{token}', expected {expected}")
    owner = existing.get(step.number)
    if owner is not None:
        raise ValueError(
            f"step number {step.number:02d} is already registered by {owner.name!r}"
        )
    if any(other.id == step.id for other in existing.values()):
        raise ValueError(f"step id '{step.id}' is already registered")
