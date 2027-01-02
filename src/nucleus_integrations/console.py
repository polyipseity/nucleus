"""The F1 lines the integration commands write, with the labels their callers pass.

The grammar and colour rules live in :mod:`nucleus.core.output`, and this
module binds them to a default label for commands that do not name one.
"""

import sys
from typing import NoReturn

from nucleus.core import output
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = (
    "IntegrationError",
    "error",
    "notice",
    "say",
    "warn",
)

"""The label every line carries when the caller names no other."""
_PROGRAM = "integrations"


class IntegrationError(Exception):
    """A condition the integrations report as one F1 error and then abandon."""


def say(message: str, *, label: str | None = None) -> None:
    """Write one unlevelled line to stdout."""
    _emit(message, level=None, label=label)


def notice(message: str, *, label: str | None = None) -> None:
    """Write one ``notice`` line to stdout and continue."""
    _emit(message, level=Level.NOTICE, label=label)


def warn(message: str, *, label: str | None = None) -> None:
    """Write one ``warning`` line to stderr and continue."""
    _emit(message, level=Level.WARNING, label=label)


def error(message: str, *, label: str | None = None) -> NoReturn:
    """Write one ``error`` line to stderr and abandon the run.

    Raises:
        IntegrationError: Always, so the caller unwinds to the exit-code boundary.
    """
    _emit(message, level=Level.ERROR, label=label)
    raise IntegrationError(message)


def _emit(message: str, *, level: Level | None, label: str | None) -> None:
    """Write ``message`` at ``level`` under ``label`` or the default label."""
    output.emit(
        label or _PROGRAM,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
