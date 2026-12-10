"""The F1 lines ``nucleus update`` writes, with the label the shell wrote.

``say``, ``error``, ``warn``, ``notice`` and ``nuc_done`` in
``src/scripts/lib/lib.sh`` produced one line each; the grammar and the colour
rules live in :mod:`nucleus.core.output`, and this module only fixes the command
label the shell derived from ``update.sh``.
"""

import sys
from typing import NoReturn

from nucleus.core import output
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = (
    "UpdateError",
    "done",
    "error",
    "error_line",
    "notice",
    "say",
    "warn",
)

"""The label every line carries; the shell derived it from ``update.sh``."""
_PROGRAM = "update"


class UpdateError(Exception):
    """A condition the command reports as one F1 error and then abandons.

    The shell ran under ``set -e``, so an ``error`` call in a plain statement
    ended the run with status 1 while one inside ``if ! command`` only reported
    and returned a status. ``code`` carries the status a helper produced, and
    ``reported`` marks a line that is already written.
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
        UpdateError: Always, so the caller unwinds to the exit-code boundary.
    """
    _emit(message, level=Level.ERROR, label=label)
    raise UpdateError(message, code, reported=True)


def error_line(message: str, *, label: str | None = None) -> None:
    """Write one ``error`` line to stderr without abandoning the run."""
    _emit(message, level=Level.ERROR, label=label)


def warn(message: str, *, label: str | None = None) -> None:
    """Write one ``warning`` line to stderr and continue."""
    _emit(message, level=Level.WARNING, label=label)


def notice(message: str, *, label: str | None = None) -> None:
    """Write one ``[notice]`` line to stdout."""
    _emit(message, level=Level.NOTICE, label=label)


def done(*, label: str | None = None) -> None:
    """Write the closing ``done`` line ``nuc_done`` writes."""
    _emit("done", level=None, label=label)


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
