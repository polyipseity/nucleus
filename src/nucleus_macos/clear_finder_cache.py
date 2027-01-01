"""Clear Finder's saved application state so desktop settings take effect.

Finder serves stale or corrupted cached state and then ignores
``system.defaults``, so clearing it keeps the live state matching the declared
config without a manual cache delete. Finder regenerates the cache on next launch
from the current defaults, which is what makes the desktop visibility settings
(ShowExternalHardDrivesOnDesktop, ShowHardDrivesOnDesktop,
ShowMountedServersOnDesktop, ShowRemovableMediaOnDesktop) apply at once.

WHY every apply: nothing observable distinguishes a corrupt cache from a correct
one, so the cache is cleared unconditionally rather than probed.

Process restarts are handled by the ``relaunch_desktop_services`` step.
"""

import shutil
from collections.abc import Sequence
from pathlib import Path

from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("CACHE_RELATIVE_PATH", "NAME", "run")

"""The activation step name."""
NAME = "macos-clear-finder-cache"

"""The label every line from this step carries."""
_LABEL = "finder"

"""Finder's saved state, relative to the home directory."""
CACHE_RELATIVE_PATH = Path(
    "Library/Saved Application State/com.apple.finder.savedState"
)


def run(argv: Sequence[str]) -> int:
    """Remove the console user's Finder saved state, if there is one.

    ``argv`` carries no flags; the activation script passes none.
    """
    if argv:
        _support.error(_LABEL, f"unexpected argument {argv[0]!r}")
        return 2
    user = _support.console_user()
    if user is None:
        return 0
    cache = Path("/Users") / user.name / CACHE_RELATIVE_PATH
    if not cache.is_dir():
        return 0
    try:
        shutil.rmtree(cache)
    except OSError:
        # WHY a warning and not an error: the clear is best effort, and a cache
        # that cannot be removed now is not a configuration failure.
        _support.warn(
            _LABEL,
            f"failed to clear cached state at {cache}, the user may need a manual restart",
        )
        return 0
    _support.say(_LABEL, f"cleared cached application state from {cache}")
    return 0
