"""Reload the Dock preference state by restarting the Dock process."""

from collections.abc import Sequence

from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("NAME", "run")

"""The activation step name."""
NAME = "macos-reload-dock-preference-state"


def run(argv: Sequence[str]) -> int:
    """Ask the Dock to re-read its preferences."""
    if argv:
        _support.fail(NAME, "usage: macos-reload-dock-preference-state")
    _support.run((_support.KILLALL, "Dock"))
    return 0
