"""Shared activation-step helpers for the host packages.

Every host activation step observes mutation child output live, hides probe
output, writes F1 lines, and turns a reported failure into status 1. Those
rules live here once so the NixOS and macOS packages expose one implementation
instead of each carrying its own.
"""

import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import NoReturn

from nucleus.core import output, process, stream

"""Public API of this module."""
__all__ = (
    "ActivationError",
    "entry",
    "error",
    "fail",
    "notice",
    "run",
    "say",
    "warn",
)


class ActivationError(Exception):
    """A step failure that ``entry`` turns into exit status 1."""


def entry(main: Callable[[Sequence[str]], int], argv: Sequence[str]) -> int:
    """Run a step's ``main`` and turn its reported failure into status 1."""
    try:
        return main(argv)
    except ActivationError:
        return 1


def run(
    argv: Sequence[str],
    env: Mapping[str, str] | None = None,
    *,
    label: str | None = None,
    display: stream.Display = stream.Display.LIVE,
    reason: stream.HiddenReason | None = None,
) -> process.Completed:
    """Run ``argv`` with the requested display, capturing both streams."""
    return stream.run(
        argv,
        display=display,
        reason=reason,
        label=label or Path(argv[0]).name,
        env=env,
        check=False,
    )


def say(label: str, message: str) -> None:
    """Write one stdout line in the F1 prefix form."""
    _emit(label, message, None)


def notice(label: str, message: str) -> None:
    """Write one stdout notice line in the F1 level form.

    WHY ``[notice]`` and a space: that is the marker and separator
    ``nucleus.core.output`` renders for every other command, so one notice reads
    the same whichever host or command printed it.
    """
    _emit(label, message, output.Level.NOTICE)


def warn(label: str, message: str) -> None:
    """Write one stderr warning line in the F1 prefix form."""
    _emit(label, message, output.Level.WARNING)


def error(label: str, message: str) -> None:
    """Write one stderr error line in the F1 prefix form."""
    _emit(label, message, output.Level.ERROR)


def fail(label: str, message: str) -> NoReturn:
    """Report ``message`` and end the step with a failure."""
    error(label, message)
    raise ActivationError(message)


def _emit(label: str, message: str, level: output.Level | None) -> None:
    """Write one F1 line through the shared renderer and palette."""
    output.emit(
        label,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
