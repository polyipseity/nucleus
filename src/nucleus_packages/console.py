"""The F1 lines ``nucleus_packages`` writes, with the label each step named.

``say``, ``error``, ``warn``, and ``nuc_done`` in ``src/scripts/lib/lib.sh``
produced one line each; the grammar and the colour rules live in
:mod:`nucleus.core.output`, and this module only fixes the command label the
shell derived from the script name.
"""

import sys
from typing import NoReturn

from nucleus.core import output
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = (
    "PackagesError",
    "done",
    "error",
    "error_line",
    "say",
    "warn",
)

"""The label a line carries when the step names no other."""
_PROGRAM = "packages"


class PackagesError(Exception):
    """A condition a step reports as one F1 error and then abandons.

    The shell ran under ``set -e``, so a ``die`` call ended the run with status
    1. ``code`` carries a child's exit status when the step reports one, and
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


def error(message: str, *, label: str | None = None, code: int = 1) -> NoReturn:
    """Write one ``error`` line to stderr and abandon the run with ``code``.

    Raises:
        PackagesError: Always, so the caller unwinds to the exit-code boundary.
    """
    error_line(message, label=label)
    raise PackagesError(message, code, reported=True)


def error_line(message: str, *, label: str | None = None) -> None:
    """Write one ``error`` line to stderr without abandoning the run."""
    _emit(message, level=Level.ERROR, label=label)


def done(*, label: str | None = None) -> None:
    """Write the closing ``done`` line ``nuc_done`` writes.

    WHY no message: ``nuc_done`` printed its label and ``done`` and dropped
    every argument, so a step that named what it finished still wrote one
    uncluttered line.
    """
    _emit("done", level=None, label=label)


def _emit(message: str, *, level: Level | None, label: str | None) -> None:
    """Write ``message`` at ``level`` under ``label`` or the command's own label."""
    output.emit(
        label or _PROGRAM,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
