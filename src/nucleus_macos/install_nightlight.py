"""Apply the Night Shift schedule and temperature through the nightlight CLI.

Night Shift operations need a live CoreBrightness XPC connection, so a headless
activation warns and the setting takes effect at the next GUI login. The step is
a no-op when nightlight is not installed.

Schedule: 18:00 to 06:00, colour temperature 50 percent (about 4000 K).
Source: https://github.com/smudge/nightlight
"""

import os
from collections.abc import Sequence
from datetime import datetime

from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("NAME", "run")

"""The activation step name."""
NAME = "macos-install-nightlight"

"""The label every line from this step carries."""
_LABEL = "nightlight"

"""The Homebrew-installed command."""
NIGHTLIGHT = "/opt/homebrew/bin/nightlight"

"""The colour temperature, in percent of the warmest setting."""
TEMPERATURE = "50"

"""The first hour that counts as night."""
_NIGHT_START = 18

"""The first hour that counts as day."""
_NIGHT_END = 6


def run(argv: Sequence[str]) -> int:
    """Configure the schedule, the temperature, and the current on/off state.

    ``argv`` carries no flags; the activation script passes none.
    """
    if argv:
        _support.error(_LABEL, f"unexpected argument {argv[0]!r}")
        return 2
    if not _executable(NIGHTLIGHT):
        return 0
    if not _run((NIGHTLIGHT, "schedule", "start")):
        _support.warn(_LABEL, "failed to configure Nightlight schedule.")
    # WHY a failed read is not an error: nightlight cannot reach the XPC service
    # in a headless activation, and the setting is still applied below.
    current = _support.capture((NIGHTLIGHT, "temp"), label=_LABEL)
    if (current.returncode != 0 or current.stdout.strip() != TEMPERATURE) and not _run(
        (NIGHTLIGHT, "temp", TEMPERATURE)
    ):
        _support.warn(_LABEL, "failed to set Nightlight temperature.")
    if _night_time(_current_hour()):
        if not _run((NIGHTLIGHT, "on")):
            _support.warn(_LABEL, "failed to enable Nightlight.")
    elif not _run((NIGHTLIGHT, "off")):
        _support.warn(_LABEL, "failed to disable Nightlight.")
    return 0


def _executable(path: str) -> bool:
    """Return whether ``path`` is an executable file."""
    return os.path.isfile(path) and os.access(path, os.X_OK)


def _current_hour() -> int:
    """Return the local hour, from 0 through 23."""
    return datetime.now().hour


def _night_time(hour: int) -> bool:
    """Report whether ``hour`` falls inside the 18:00 to 06:00 window."""
    return hour >= _NIGHT_START or hour < _NIGHT_END


def _run(command: Sequence[str]) -> bool:
    """Run one nightlight command inside the console session, or directly."""
    user = _support.console_user()
    if user is None:
        argv = tuple(command)
    else:
        argv = (_support.LAUNCHCTL, "asuser", user.uid, *command)
    return _support.run(argv).returncode == 0
