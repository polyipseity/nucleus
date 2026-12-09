"""Converge the BetterDisplay headless virtual screen when it has drifted.

The step is a no-op when BetterDisplay is not installed. The heartbeat owns the
same convergence while the app runs, so this step only has to leave a correct
screen behind after an apply.
"""

import os
import time
from collections.abc import Sequence

from nucleus_macos import _support, betterdisplay

"""Public API of this module."""
__all__ = ("NAME", "run")

"""The activation step name."""
NAME = "macos-configure-headless-display"

"""The label every line from this step carries."""
_LABEL = "display"


def run(argv: Sequence[str]) -> int:
    """Start the app if needed, then converge a drifted or absent screen.

    ``argv`` carries no flags; the activation script passes none.
    """
    if argv:
        _support.error(_LABEL, f"unexpected argument {argv[0]!r}")
        return 2
    if not _executable(betterdisplay.BIN):
        return 0
    if not betterdisplay.app_running() and not betterdisplay.start_app():
        _support.fail(
            _LABEL, "failed to start BetterDisplay; cannot configure headless display"
        )
    current = betterdisplay.probe()
    if (
        current.state == "healthy"
        and len(betterdisplay.tag_ids()) == 1
        and betterdisplay.spec_matches()
    ):
        return 0
    if not betterdisplay.converge():
        _support.fail(
            _LABEL,
            f"failed to converge BetterDisplay virtual screen "
            f"{betterdisplay.DISPLAY_NAME!r} (observed: {current.observed})",
        )
    if not betterdisplay.verify():
        time.sleep(2)
        if not betterdisplay.verify():
            _support.fail(
                _LABEL,
                f"BetterDisplay virtual screen {betterdisplay.DISPLAY_NAME!r} "
                "did not verify after converge",
            )
    return 0


def _executable(path: str) -> bool:
    """Return whether ``path`` is an executable file."""
    return os.path.isfile(path) and os.access(path, os.X_OK)
