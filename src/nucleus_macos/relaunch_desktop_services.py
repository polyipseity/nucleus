"""Restart the desktop services and reconcile the Finder sidebar."""

import os
from collections.abc import Sequence
from pathlib import Path

from nucleus_macos import _support, finder_sidebar

"""Public API of this module."""
__all__ = ("NAME", "run")

"""The activation step name."""
NAME = "macos-relaunch-desktop-services"


def run(argv: Sequence[str]) -> int:
    """Refresh Finder and the menu bar, then re-add the managed favorites."""
    if len(argv) != 3:
        _support.fail(
            NAME,
            "usage: macos-relaunch-desktop-services <favorites-json> <jq> <mysides>",
        )
    document, mysides = argv[0], argv[2]
    finder_sidebar.refresh_desktop_services()
    if Path(mysides).is_file() and os.access(mysides, os.X_OK):
        finder_sidebar.reconcile_best_effort(
            finder_sidebar.favorites(document), mysides
        )
    return 0
