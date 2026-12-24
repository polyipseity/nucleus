"""Shared activation-step helpers for the host packages.

Every host activation step captures child output, writes F1 lines, and turns a
reported failure into status 1. Those rules live here once so the NixOS and
macOS packages expose one implementation instead of each carrying its own.
"""

import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from typing import NoReturn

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
    argv: Sequence[str], env: Mapping[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    """Run ``argv`` without a shell and return its captured result."""
    return subprocess.run(
        list(argv), capture_output=True, text=True, env=env, check=False
    )


def say(label: str, message: str) -> None:
    """Write one stdout line in the F1 prefix form."""
    print(f"{label}: {message}")


def notice(label: str, message: str) -> None:
    """Write one stdout notice line in the F1 level form.

    WHY ``[notice]`` and a space: that is the marker and separator
    ``nucleus.core.output`` renders for every other command, so one notice reads
    the same whichever host or command printed it.
    """
    print(f"{label}: [notice] {message}")


def warn(label: str, message: str) -> None:
    """Write one stderr warning line in the F1 prefix form."""
    print(f"{label}: warning: {message}", file=sys.stderr)


def error(label: str, message: str) -> None:
    """Write one stderr error line in the F1 prefix form."""
    print(f"{label}: error: {message}", file=sys.stderr)


def fail(label: str, message: str) -> NoReturn:
    """Report ``message`` and end the step with a failure."""
    error(label, message)
    raise ActivationError(message)
