"""Verifying the 7z CLI and the Keka application registration on macOS."""

import sys
from pathlib import Path

from nucleus.core import cli as core_cli
from nucleus.core import stream
from nucleus.core.cli import Parsed
from nucleus_packages import console, tools
from nucleus_packages.spec import usage_error

"""Public API of this module."""
__all__ = ("run",)

"""The label every line of this step carries."""
_LABEL = "macos"

"""Where the Keka application bundle is installed for GUI archiving."""
_KEKA = "/Applications/Keka.app"


def run(parsed: Parsed) -> int:
    """Warn about each part of the archiving stack that is missing.

    Positional contract: ``<7z>``.

    WHY the store path rather than a ``PATH`` lookup: Home Manager activation runs
    in a minimal shell that may not have nix-darwin's system package paths yet, so
    a bare ``7z`` would report itself missing on a host that has it.

    Nothing here fails the step: archiving is a convenience, so a missing piece is
    reported and the activation continues.
    """
    seven_zip = core_cli.value(parsed, "7z")
    if not seven_zip:
        raise usage_error(parsed, "7z path must not be empty")
    if not tools.executable(seven_zip):
        console.warn(
            f"7z binary not found at {seven_zip}; archive extraction may fail.",
            label=_LABEL,
        )
    elif not _functional(seven_zip):
        console.warn(
            "7z exists but --help failed; archive handling may be broken.",
            label=_LABEL,
        )
    if not Path(_KEKA).is_dir():
        console.warn(
            "Keka.app not found in /Applications; GUI archiving unavailable.",
            label=_LABEL,
        )
    return 0


def _functional(seven_zip: str) -> bool:
    """Return whether ``7z --help`` exits successfully."""
    try:
        completed = stream.run(
            (seven_zip, "--help"),
            display=stream.Display.LIVE,
            label=_LABEL,
            check=False,
            out=sys.stderr,
            err=sys.stderr,
        )
    except OSError:
        return False
    return completed.ok
