"""The F1 lines ``nucleus cloud`` writes, with the label the shell wrote.

``say``, ``error``, ``warn`` and ``dry_run`` in ``src/scripts/lib/lib.sh``
produced one line each; the grammar and the colour rules live in
:mod:`nucleus.core.output`, and this module only fixes the command label the
shell derived from ``cloud.sh``.
"""

import sys
from typing import NoReturn

from nucleus.core import output
from nucleus.core.output import Level
from nucleus_cloud import usage

"""Public API of this module."""
__all__ = (
    "CloudError",
    "dry_run",
    "error",
    "error_line",
    "say",
    "warn",
)

"""The label every line carries; the shell derived it from ``cloud.sh``."""
_PROGRAM = "cloud"


class CloudError(Exception):
    """A condition the command reports as one F1 error and then abandons.

    The shell ran under ``set -e``, so an ``error`` call in a plain statement
    ended the run with status 1 while one inside ``if ! command`` only
    reported and returned. ``code`` carries the status, and ``reported`` marks
    a line that is already written.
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
    """Write one ``[dry-run]`` line to stdout and continue."""
    _emit(message, level=Level.DRY_RUN)


def error(message: str, *, show_usage: bool = False) -> NoReturn:
    """Write one ``error`` line to stderr and abandon the run with status 1.

    ``show_usage`` repeats the shell's ``usage >&2``: a caller mistake printed
    the whole contract on stderr after the error line.

    Raises:
        CloudError: Always, so the caller unwinds to the exit-code boundary.
    """
    error_line(message)
    if show_usage:
        usage.write(sys.stderr)
    raise CloudError(message, 1, reported=True)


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
