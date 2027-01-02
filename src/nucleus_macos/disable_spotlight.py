"""Disable Spotlight so Cmd+Space can be reused by an alternate launcher.

Four layers, each covering a vector on its own: disable hotkeys 64 and 65 as the
console user, force the hotkey reload with ``activateSettings -u``, disable
indexing with ``mdutil``, and clear the stale ``/.Spotlight-V100`` cache. Hotkey
61 (select next input source) is enabled by the input-config step; it is not a
Spotlight hotkey.

WHY root system activation rather than user activation: ``mdutil`` and
``launchctl`` service control are privileged.
"""

import shutil
from collections.abc import Sequence
from pathlib import Path

from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("HOTKEYS", "NAME", "SPOTLIGHT_CACHE", "run")

"""The activation step name."""
NAME = "macos-disable-spotlight"

"""The label every line from this step carries."""
_LABEL = "spotlight"

"""The symbolic hotkeys Spotlight owns."""
HOTKEYS = ("64", "65")

"""The stale index cache, which lives at the volume root."""
SPOTLIGHT_CACHE = Path("/.Spotlight-V100")

"""The one disabled entry each hotkey receives."""
_DISABLED_ENTRY = "<dict><key>enabled</key><false/></dict>"


def run(argv: Sequence[str]) -> int:
    """Disable the hotkeys, then indexing, then the stale cache.

    ``argv`` carries no flags; the activation script passes none.
    """
    if argv:
        _support.error(_LABEL, f"unexpected argument {argv[0]!r}")
        return 2
    _support.say(_LABEL, "disabling...")
    user = _support.console_user()
    if user is None:
        _support.say(_LABEL, "skipped hotkey disable, no active non-root GUI session")
    else:
        for hotkey in HOTKEYS:
            completed = _support.run(
                _support.asuser(
                    user,
                    (
                        _support.DEFAULTS,
                        "write",
                        "com.apple.symbolichotkeys",
                        "AppleSymbolicHotKeys",
                        "-dict-add",
                        hotkey,
                        _DISABLED_ENTRY,
                    ),
                )
            )
            if completed.returncode != 0:
                _support.fail(_LABEL, f"failed to disable hotkey {hotkey}.")
        applied = _support.run(
            _support.asuser(user, (_support.ACTIVATE_SETTINGS, "-u"))
        )
        if applied.returncode != 0:
            _support.fail(
                _LABEL, "hotkey changes applied, log out/in once to fully activate."
            )
    disabled = _support.capture(("/usr/bin/mdutil", "-i", "off", "/"), label=_LABEL)
    if disabled.returncode != 0:
        _support.fail(_LABEL, "failed to disable indexing.")
    if SPOTLIGHT_CACHE.is_dir():
        try:
            shutil.rmtree(SPOTLIGHT_CACHE)
        except OSError:
            # WHY a warning and not an error: the cache may not exist or may be
            # held open, and removing it is cleanup rather than a config write.
            _support.warn(
                _LABEL, f"failed to remove {SPOTLIGHT_CACHE} cache directory."
            )
    _support.say(_LABEL, "done")
    return 0
