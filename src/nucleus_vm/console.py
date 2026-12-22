"""The F1 lines ``nucleus vm`` writes, with the command label.

The grammar and the colour rules live in :mod:`nucleus.core.output`, and this
module fixes the command label every line carries.
"""

import sys
from typing import NoReturn

from nucleus.core import output
from nucleus.core.output import Level
from nucleus_vm import usage

"""Public API of this module."""
__all__ = (
    "VmError",
    "done",
    "dry_run",
    "error",
    "error_line",
    "notice",
    "say",
    "warn",
)

"""The label every line carries."""
_PROGRAM = "vm"


class VmError(Exception):
    """A condition the command reports as one F1 error and then abandons.

    An ``error`` call abandons the run with its status, while ``error_line``
    only writes a failure and returns. ``code`` carries the status to exit with,
    and ``reported`` marks a line that is already written.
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
    """Write one ``[notice]`` line to stdout."""
    _emit(message, level=Level.NOTICE, label=label)


def dry_run(message: str, *, label: str | None = None) -> None:
    """Write one ``[dry-run]`` line to stdout and change nothing."""
    _emit(message, level=Level.DRY_RUN, label=label)


def error_line(message: str, *, label: str | None = None) -> None:
    """Write one ``error`` line to stderr without abandoning the run."""
    _emit(message, level=Level.ERROR, label=label)


def error(
    message: str,
    *,
    label: str | None = None,
    code: int = 1,
    show_usage: bool = False,
) -> NoReturn:
    """Write one ``error`` line to stderr and abandon the run.

    ``show_usage`` writes the usage text to stderr after the error line, so a
    caller mistake prints the whole contract.

    Raises:
        VmError: Always, so the caller unwinds to the exit-code boundary.
    """
    error_line(message, label=label)
    if show_usage:
        usage.write(sys.stderr)
    raise VmError(message, code, reported=True)


def done(*, label: str | None = None) -> None:
    """Write the closing ``done`` line, which carries no message."""
    _emit("done", level=None, label=label)


def _emit(message: str, *, level: Level | None, label: str | None) -> None:
    """Write ``message`` at ``level`` under ``label`` or the command label."""
    output.emit(
        label or _PROGRAM,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
