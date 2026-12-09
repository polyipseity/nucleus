"""Keep LinearMouse update checks and auto-update disabled declaratively.

Both keys are Sparkle preferences in the app's own defaults domain, so they are
written there as the console user rather than through a managed plist.
"""

from collections.abc import Sequence
from pathlib import Path

from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("APP_PATH", "NAME", "PREFS", "run")

"""The activation step name."""
NAME = "macos-set-linearmouse-prefs"

"""The label every line from this step carries."""
_LABEL = "linearmouse"

"""The app whose preferences are written."""
APP_PATH = Path("/Applications/LinearMouse.app")

"""The defaults domain and the two disabled Sparkle keys."""
PREFS = (
    (
        (
            "write",
            "org.linearmouse.LinearMouse",
            "SUEnableAutomaticChecks",
            "-bool",
            "false",
        ),
        "failed to disable automatic update checks for user",
    ),
    (
        (
            "write",
            "org.linearmouse.LinearMouse",
            "SUAutomaticallyUpdate",
            "-bool",
            "false",
        ),
        "failed to disable automatic updates for user",
    ),
)


def run(argv: Sequence[str]) -> int:
    """Disable update checks and auto-update inside the console session."""
    if argv:
        _support.error(_LABEL, f"unexpected argument {argv[0]!r}")
        return 2
    user = _support.console_user()
    if user is None or not APP_PATH.is_dir():
        return 0
    for defaults_args, failure in PREFS:
        completed = _support.run(
            _support.asuser(user, (_support.DEFAULTS, *defaults_args))
        )
        if completed.returncode != 0:
            _support.fail(_LABEL, f"{failure} {user.name!r}.")
    return 0
