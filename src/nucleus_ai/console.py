"""The F1 lines ``nucleus ai`` writes, with the label the shell derived.

``say``, ``error``, ``warn``, ``dry_run`` and ``notice`` in
``src/scripts/lib/lib.sh`` produced one line each; the grammar and the colour
rules live in :mod:`nucleus.core.output`, and this module only fixes the command
label the shell derived from the script name.
"""

import sys
from typing import NoReturn

from nucleus.core import output
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = (
    "AiError",
    "dry_run",
    "error",
    "error_line",
    "notice",
    "say",
    "warn",
)

"""The label every line carries; the shell derived it from ``ai.sh``."""
_PROGRAM = "ai"


class AiError(Exception):
    """A condition the command reports as one F1 error and then abandons.

    The shell has no exception type for this: with ``set -e`` in force an
    ``error`` call ended the run with status 1, so every such call reaches this
    exception instead. ``code`` carries the status a child process reported,
    ``reported`` marks a line that is already written, and ``usage`` asks the
    dispatcher to follow the line with the usage text on stderr.
    """

    def __init__(
        self,
        message: str,
        code: int = 1,
        *,
        reported: bool = False,
        usage: bool = False,
    ) -> None:
        """Hold the message, the status, and what the dispatcher still owes."""
        super().__init__(message)
        self.code = code
        self.reported = reported
        self.usage = usage


def say(message: str) -> None:
    """Write one unlevelled line to stdout."""
    _emit(message, level=None)


def error(message: str) -> NoReturn:
    """Write one ``error`` line to stderr and abandon the run.

    Raises:
        AiError: Always, so the caller unwinds to the exit-code boundary.
    """
    _emit(message, level=Level.ERROR)
    raise AiError(message, reported=True)


def warn(message: str) -> None:
    """Write one ``warning`` line to stderr and continue."""
    _emit(message, level=Level.WARNING)


def notice(message: str) -> None:
    """Write one ``[notice]`` line to stdout."""
    _emit(message, level=Level.NOTICE)


def dry_run(message: str) -> None:
    """Write one ``[dry-run]`` line to stdout and change nothing."""
    _emit(message, level=Level.DRY_RUN)


def error_line(message: str) -> None:
    """Write one ``error`` line to stderr without abandoning the run."""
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
