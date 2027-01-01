"""The F1 lines ``nucleus apply`` writes. The grammar and the colour rules live in
:mod:`nucleus.core.output`, and this module fixes the command label.
"""

import sys
from pathlib import Path
from typing import NoReturn

from nucleus.core import output
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = (
    "ApplyError",
    "die",
    "done",
    "error",
    "log_path",
    "notice",
    "say",
    "warn",
)

"""The label every line carries when the caller names no other."""
_PROGRAM = "apply"


class ApplyError(Exception):
    """A condition the command reports as one F1 error and then abandons.

    An ``error`` call raises this exception so the run abandons with status
    ``code``. ``code`` carries a child process's status when one reported it.
    """

    def __init__(self, message: str, code: int = 1, *, reported: bool = False) -> None:
        """Hold the message, the status, and whether the line is already written.

        Raises:
            ValueError: When ``message`` is empty or whitespace only, so no failure
                summary can format a bare ``: ;``.
        """
        if not message.strip():
            raise ValueError("ApplyError message must not be empty")
        super().__init__(message)
        self.code = code
        self.reported = reported


def say(message: str, *, label: str | None = None) -> None:
    """Write one unlevelled line to stdout."""
    _emit(message, level=None, label=label)


def error(message: str, *, label: str | None = None, code: int = 1) -> NoReturn:
    """Write one ``error`` line to stderr and abandon the run with ``code``.

    Raises:
        ApplyError: Always, so the caller unwinds to the exit-code boundary.
    """
    _emit(message, level=Level.ERROR, label=label)
    raise ApplyError(message, code, reported=True)


def warn(message: str, *, label: str | None = None) -> None:
    """Write one ``warning`` line to stderr and continue."""
    _emit(message, level=Level.WARNING, label=label)


def notice(message: str, *, label: str | None = None) -> None:
    """Write one ``[notice]`` line to stdout."""
    _emit(message, level=Level.NOTICE, label=label)


def done(
    *,
    label: str | None = None,
    elapsed: float | None = None,
    log: Path | None = None,
) -> None:
    """Write the closing ``done`` line, carrying elapsed time and log path when given."""
    parts: list[str] = []
    if elapsed is not None:
        parts.append(f"in {output.result_duration(elapsed)}")
    if log is not None:
        parts.append(f"full log: {log}")
    message = "done" if not parts else f"done {', '.join(parts)}"
    _emit(message, level=None, label=label)


def log_path(path: Path, *, opening: bool) -> None:
    """Write the run-log path announcement before or after the phases."""
    if opening:
        say(f"writing the full log to {path}")
        return
    say(f"full log at {path}")


def die(message: str, *, label: str | None = None) -> NoReturn:
    """Write one ``error`` line and abandon the run with status 1."""
    error(message, label=label, code=1)


def _emit(message: str, *, level: Level | None, label: str | None) -> None:
    """Write ``message`` at ``level`` under ``label`` or the program name."""
    output.emit(
        label or _PROGRAM,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
