"""The F1 lines ``nucleus svc`` writes, with the label the shell wrote.

``say``, ``error``, ``warn`` and ``notice`` in ``src/scripts/lib/lib.sh``
produced one line each; the grammar and the colour rules live in
:mod:`nucleus.core.output`, and this module only fixes the command label the
shell derived from ``svc.sh``.
"""

import sys
from typing import NoReturn

from nucleus.core import output
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = (
    "SvcError",
    "error",
    "error_line",
    "notice",
    "say",
    "warn",
)

"""The label every line carries; the shell derived it from ``svc.sh``."""
_PROGRAM = "svc"


class SvcError(Exception):
    """A condition the command reports as one F1 error and then abandons.

    The shell ran under ``set -e``, so an ``error`` call in a plain statement
    ended the run with status 1 while one inside a function whose result was
    tested only reported and returned. ``code`` carries the status, and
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


def warn(message: str, *, label: str | None = None) -> None:
    """Write one ``warning`` line to stderr and continue."""
    _emit(message, level=Level.WARNING, label=label)


def notice(message: str, *, label: str | None = None) -> None:
    """Write one ``[notice]`` line to stdout and continue."""
    _emit(message, level=Level.NOTICE, label=label)


def error(message: str) -> NoReturn:
    """Write one ``error`` line to stderr and abandon the run with status 1.

    Raises:
        SvcError: Always, so the caller unwinds to the exit-code boundary.
    """
    error_line(message)
    raise SvcError(message, 1, reported=True)


def error_line(message: str) -> None:
    """Write one ``error`` line to stderr without abandoning the run."""
    _emit(message, level=Level.ERROR, label=None)


def _emit(message: str, *, level: Level | None, label: str | None) -> None:
    """Write ``message`` at ``level`` under ``label`` or the command's own label."""
    output.emit(
        _PROGRAM if label is None else label,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
