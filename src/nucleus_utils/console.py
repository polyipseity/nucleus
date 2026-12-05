"""F1 output for ``nucleus utils`` under the command's own label."""

import sys

from nucleus.core.output import Level, emit, palette

"""Public API of this module."""
__all__ = ("error", "say", "warn")

"""The label every line this command writes carries."""
_COMMAND = "utils"


def say(message: str) -> None:
    """Write one informational F1 line to stdout."""
    emit(_COMMAND, message, palette=palette(), stdout=sys.stdout, stderr=sys.stderr)


def warn(message: str) -> None:
    """Write one warning F1 line to stderr."""
    emit(
        _COMMAND,
        message,
        level=Level.WARNING,
        palette=palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )


def error(message: str) -> None:
    """Write one error F1 line to stderr."""
    emit(
        _COMMAND,
        message,
        level=Level.ERROR,
        palette=palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
