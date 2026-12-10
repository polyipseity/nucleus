"""The F1 lines ``nucleus apply`` writes, with the labels the shell wrote.

``say``, ``error``, ``warn``, ``notice`` and ``nuc_done`` in
``src/scripts/lib/lib.sh`` produced one line each; the grammar and the colour
rules live in :mod:`nucleus.core.output`, and this module only fixes the
command label the shell derived from the script name.
"""

import sys
from typing import NoReturn

from nucleus.core import output
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = (
    "ApplyError",
    "die",
    "done",
    "error",
    "notice",
    "say",
    "warn",
)

"""The label every line carries when the caller names no other."""
_PROGRAM = "apply"


class ApplyError(Exception):
    """A condition the command reports as one F1 error and then abandons.

    The shell has no exception type for this: with ``set -e`` in force, an
    ``error`` call inside an ``if`` body ends the run with status 1, so every
    such call reaches this exception instead. ``code`` carries the status a
    helper that returned a specific value after reporting used to produce.
    """

    def __init__(self, message: str, code: int = 1, *, reported: bool = False) -> None:
        """Hold the message, the status, and whether the line is already written."""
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


def done(*, label: str | None = None) -> None:
    """Write the closing ``done`` line ``nuc_done`` writes."""
    _emit("done", level=None, label=label)


def die(message: str, *, label: str | None = None) -> NoReturn:
    """Write one ``error`` line and abandon the run, as ``die`` does."""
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
