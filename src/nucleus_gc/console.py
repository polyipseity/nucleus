"""The F1 lines ``nucleus gc`` writes. The grammar and the colour rules live in
:mod:`nucleus.core.output`, and this module fixes the command label.

Inside a :func:`step`, every line carries the active step's label and an
explicit ``label`` argument is ignored; outside a step the explicit ``label``
wins, falling back to the program name.
"""

import sys
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import NoReturn

from nucleus.core import output, stream
from nucleus.core.identity import GC, Identity
from nucleus.core.output import Level
from nucleus.core.progress import Progress

"""Public API of this module."""
__all__ = (
    "GcError",
    "StepState",
    "die",
    "done",
    "dry_run",
    "error",
    "error_line",
    "notice",
    "say",
    "state",
    "step",
    "warn",
)

"""The label every line carries outside a step."""
_PROGRAM = GC.name


@dataclass(frozen=True, slots=True)
class StepState:
    """The active step's console label and the child-stream runtime it shares."""

    label: str
    progress: Progress | None = None
    report: stream.Report | None = None
    stage: str = ""


"""The active step, or ``None`` while the command runs outside a step."""
_STATE: StepState | None = None


def state() -> StepState | None:
    """Return the active step's state, or ``None`` at the command level."""
    return _STATE


@contextmanager
def step(
    identity: Identity,
    progress: Progress | None = None,
    report: stream.Report | None = None,
    stage: str = "",
) -> Generator[StepState]:
    """Label the lines and child streams of the enclosed work with ``identity``.

    ``stage`` names the run stage the step's children report under, and defaults
    to the step's own id; an apply step passes its phase stage instead.
    """
    global _STATE
    previous = _STATE
    active = StepState(identity.name, progress, report, stage or identity.id)
    _STATE = active
    try:
        yield active
    finally:
        _STATE = previous


class GcError(Exception):
    """A condition the command reports as one F1 error and then abandons.

    An ``error`` call raises this exception so the run abandons with status
    ``code``. ``code`` carries a helper's specific status when it reported one.
    """

    def __init__(self, message: str, code: int = 1, *, reported: bool = False) -> None:
        """Hold the message, the status, and whether the line is already written."""
        super().__init__(message)
        self.code = code
        self.reported = reported


def say(message: str, *, label: str | None = None) -> None:
    """Write one unlevelled line to stdout.

    Inside a :func:`step` the active step label takes precedence over ``label``.
    """
    _emit(message, level=None, label=label)


def error(message: str, *, label: str | None = None, code: int = 1) -> NoReturn:
    """Write one ``error`` line to stderr and abandon the run with ``code``.

    Inside a :func:`step` the active step label takes precedence over ``label``.

    Raises:
        GcError: Always, so the caller unwinds to the exit-code boundary.
    """
    _emit(message, level=Level.ERROR, label=label)
    raise GcError(message, code, reported=True)


def warn(message: str, *, label: str | None = None) -> None:
    """Write one ``warning`` line to stderr and continue.

    Inside a :func:`step` the active step label takes precedence over ``label``.
    """
    _emit(message, level=Level.WARNING, label=label)


def error_line(message: str, *, label: str | None = None) -> None:
    """Write one ``error`` line to stderr without abandoning the run.

    Inside a :func:`step` the active step label takes precedence over ``label``.

    WHY this exists: a step may record an error line and still continue to the
    closing ``failed steps`` report. The line stays an error and the step still
    fails; only the unwinding differs.
    """
    _emit(message, level=Level.ERROR, label=label)


def notice(message: str, *, label: str | None = None) -> None:
    """Write one ``[notice]`` line to stdout.

    Inside a :func:`step` the active step label takes precedence over ``label``.
    """
    _emit(message, level=Level.NOTICE, label=label)


def dry_run(message: str, *, label: str | None = None) -> None:
    """Write one ``[dry-run]`` line to stdout and change nothing.

    Inside a :func:`step` the active step label takes precedence over ``label``.
    """
    _emit(message, level=Level.DRY_RUN, label=label)


def done(*, label: str | None = None, elapsed: float | None = None) -> None:
    """Write the closing ``done`` line, carrying the elapsed time when given.

    Inside a :func:`step` the active step label takes precedence over ``label``.
    """
    message = (
        "done" if elapsed is None else f"done in {output.result_duration(elapsed)}"
    )
    _emit(message, level=None, label=label)


def die(message: str, *, label: str | None = None) -> NoReturn:
    """Write one ``error`` line and abandon the run with status 1.

    Inside a :func:`step` the active step label takes precedence over ``label``.
    """
    error(message, label=label, code=1)


def _emit(message: str, *, level: Level | None, label: str | None) -> None:
    """Write ``message`` at ``level`` under the active step, ``label``, or the program name.

    The active step label wins inside :func:`step`, so an explicit ``label`` is
    ignored there; pass ``label`` only for lines written outside a step.
    """
    active = _STATE
    resolved = active.label if active is not None else label or _PROGRAM
    output.emit(
        resolved,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
