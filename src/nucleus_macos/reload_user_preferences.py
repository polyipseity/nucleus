"""Reload macOS user preference state after the managed defaults writes."""

from collections.abc import Sequence

from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("NAME", "run")

"""The activation step name."""
NAME = "macos-reload-user-preference-state"


def run(argv: Sequence[str]) -> int:
    """Ask SystemAdministration to re-read the user preference state."""
    if argv:
        _support.fail(NAME, "usage: macos-reload-user-preference-state")
    completed = _support.run((_support.ACTIVATE_SETTINGS, "-u"))
    if completed.returncode != 0:
        _support.fail(
            NAME,
            "activateSettings -u failed; some preference updates may require relogin.",
        )
    return 0
