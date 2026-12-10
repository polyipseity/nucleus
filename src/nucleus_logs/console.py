"""The F1 lines ``nucleus logs`` writes, with the label the shell wrote.

``say``, ``error``, ``warn`` and ``dry_run`` in ``src/scripts/lib/lib.sh``
produced one line each; the grammar and the colour rules live in
:mod:`nucleus.core.output`, and this module only fixes the command label the
shell derived from ``logs.sh``.
"""

import sys
from typing import NoReturn

from nucleus.core import output
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = (
    "LogsError",
    "dry_run",
    "error",
    "error_line",
    "say",
    "warn",
)

"""The label every line carries; the shell derived it from ``logs.sh``."""
_PROGRAM = "logs"


class LogsError(Exception):
    """A condition the command reports as one F1 error and then abandons.

    The shell has no exception type for this: ``set -e`` in force meant an
    ``error`` call ended the run with status 1, so every such call reaches this
    exception instead. ``code`` carries the status a caller asked for, and
    ``reported`` marks a line that is already written.
    """

    def __init__(self, message: str, code: int = 1, *, reported: bool = False) -> None:
        """Hold the message, the status, and whether the line is already written."""
        super().__init__(message)
        self.code = code
        self.reported = reported


def say(message: str) -> None:
    """Write one unlevelled line to stdout."""
    _emit(message, level=None)


def warn(message: str) -> None:
    """Write one ``warning`` line to stderr and continue."""
    _emit(message, level=Level.WARNING)


def dry_run(message: str) -> None:
    """Write one ``[dry-run]`` line to stdout and change nothing."""
    _emit(message, level=Level.DRY_RUN)


def error(message: str) -> NoReturn:
    """Write one ``error`` line to stderr and abandon the run with status 1.

    Raises:
        LogsError: Always, so the caller unwinds to the exit-code boundary.
    """
    _emit(message, level=Level.ERROR)
    raise LogsError(message, 1, reported=True)


def error_line(message: str) -> None:
    """Write one ``error`` line to stderr without abandoning the run.

    WHY this exists: the shell printed a usage error's line, then the usage
    text, then exited; a raising call would write the line after the usage.
    """
    _emit(message, level=Level.ERROR)


def _emit(message: str, *, level: Level | None) -> None:
    """Write ``message`` at ``level`` under the command's own label."""
    output.emit(
        _PROGRAM,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
