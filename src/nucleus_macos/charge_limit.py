"""Cap battery charging at a fixed percentage on a mostly docked machine.

WHY the ``battery`` CLI: it writes the firmware SMC charging gate and installs a
headless LaunchAgent, so the cap holds with no tray app open and survives sleep.
The macOS-native Charge Limit has no ``pmset`` key, no profile payload, and no
command-line setter, so it stays a one-time manual setting rather than a second
gate.

The helper keeps its state in the console user's home, so convergence is scoped
to that user. A headless or SSH activation has no console session; that is
reported and skipped rather than failed, because the machine is unattended, not
misconfigured.
"""

import os
import subprocess
from collections.abc import Sequence
from pathlib import Path

from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("run",)

"""The charge ceiling, which leaves headroom so the pack is not kept full."""
CHARGE_LIMIT_PERCENT = 80

"""The command names the check covers, once their directories are searched."""
_BATTERY_CANDIDATES = (
    "/usr/local/bin/battery",
    "/usr/local/co.palokaj.battery/battery",
)

"""The app bundle whose presence means the helper command was never installed."""
_BATTERY_APP = Path("/Applications/battery.app")

"""The label every line from this step carries."""
_LABEL = "power"


def _console_user() -> str | None:
    """Return the console session's user, or ``None`` for a headless run.

    WHY stat on ``/dev/console`` rather than ``id`` on a name: the device's owner
    is the session's user, so every caller resolves it the same way regardless of
    ordering. A root-owned or missing device means no session is attached.
    """
    try:
        uid = os.stat("/dev/console").st_uid
    except OSError:
        return None
    if uid == 0:
        return None
    try:
        return subprocess.run(
            ("/usr/bin/stat", "-f%Su", "/dev/console"),
            capture_output=True,
            text=True,
        ).stdout.strip()
    except OSError:
        return None


def _battery_cli() -> Path | None:
    """Return the first installed ``battery`` command, or ``None``."""
    for candidate in _BATTERY_CANDIDATES:
        path = Path(candidate)
        if path.is_file() and os.access(path, os.X_OK):
            return path
    return None


def run(argv: Sequence[str]) -> int:
    """Converge the charge limit for the console user.

    ``argv`` carries no flags; the activation script passes none.
    """
    if argv:
        _support.error(_LABEL, f"unexpected argument {argv[0]!r}")
        return 2
    user = _console_user()
    if user is None:
        _support.warn(
            _LABEL,
            f"no console user session; skipped {CHARGE_LIMIT_PERCENT}% "
            "charge-limit convergence.",
        )
        return 0
    cli = _battery_cli()
    if cli is None:
        if _BATTERY_APP.is_dir():
            _support.warn(
                _LABEL,
                "battery.app is installed but the battery CLI is unavailable; "
                "open battery.app once and complete setup to install the helper "
                "command.",
            )
        else:
            _support.warn(
                _LABEL,
                "no supported battery charge-limit tool found (expected "
                "/usr/local/bin/battery).",
            )
        return 0
    # WHY -H: without it the helper inherits the root home and writes its state
    # where the console user cannot read it.
    # WHY the null stdin and captured output: the helper forks a nohup daemon
    # that inherits the pipe write end, so an unredirected call hangs the apply
    # forever. The status is still checked, and the helper logs to its own file
    # for post-failure detail.
    completed = subprocess.run(
        (
            "/usr/bin/sudo",
            "-H",
            "-u",
            user,
            str(cli),
            "maintain",
            str(CHARGE_LIMIT_PERCENT),
        ),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        _support.fail(
            _LABEL,
            f"battery maintain {CHARGE_LIMIT_PERCENT} failed for user {user!r}.",
        )
    return 0
