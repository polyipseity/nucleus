"""The F1 lines ``nucleus config`` writes under its command label.

The grammar and the colour rules live in :mod:`nucleus.core.output`; this module
fixes the command label and the error type with the status the command exits.
"""

import sys

from nucleus.core import output
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = ("ConfigError", "error_line")

"""The label every line carries; it is the command name."""
_PROGRAM = "config"


class ConfigError(Exception):
    """A condition the command reports as one F1 error and then abandons.

    ``code`` carries the status the command exits with; ``reported`` marks a
    line that is already written, so the exit-code boundary does not repeat it.
    """

    def __init__(self, message: str, code: int = 1, *, reported: bool = False) -> None:
        """Hold the message, the status, and whether the line is already written."""
        super().__init__(message)
        self.code = code
        self.reported = reported


def error_line(message: str) -> None:
    """Write one ``error`` line to stderr without abandoning the run."""
    _emit(message)


def _emit(message: str) -> None:
    """Write ``message`` at error level under the command's own label."""
    output.emit(
        _PROGRAM,
        message,
        level=Level.ERROR,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
