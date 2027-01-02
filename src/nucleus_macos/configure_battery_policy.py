"""Enforce every settable ``pmset`` value per power source.

Newer macOS releases can ignore or partially override higher-level power
options, so the values are written through ``pmset`` itself.

Keys NOT settable via the pmset CLI on this hardware (Apple Silicon, macOS 15+):
"Sleep On Power Button" and "SleepServices". Both appear in ``pmset -g`` output
but are absent from ``pmset -g cap`` and rejected with a usage error when
written, so the OS and firmware own them. Sleep-on-button is set by hand in
System Settings; SleepServices follows powernap=1.

womp=1 on both sources: ``pmset -g custom`` confirms the machine honours womp on
battery, so setting it on both makes inbound magic-packet wakes succeed
regardless of power source.

sleep=0 on battery: remote-desktop sessions (Chrome Remote Desktop, VNC/ARD,
SSH) must survive on battery, and idle sleep would disconnect active sessions
and block new inbound connections.

displaysleep and disksleep are declared on both sources even with
lowpowermode=1 on battery, because ``pmset -g custom`` confirms all three
battery values are honoured once they are applied after the lowpowermode preset.
"""

import os
from collections.abc import Sequence

from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("NAME", "run")

"""The activation step name."""
NAME = "macos-configure-battery-policy"

"""The label every line from this step carries."""
_LABEL = "power"

"""The power management tool."""
PMSET = "/usr/bin/pmset"

"""The keys applied to both power sources in one write.

WHY per-key rationale: ttyskeepawake keeps a live remote session from being
dropped by an unexpected idle sleep while a network terminal holds a tty;
hibernatemode 3 writes a RAM image to disk first so the session survives the
battery draining during sleep; tcpkeepalive carries persistent SSH tunnels and
remote-desktop sessions across sleep/wake without application-level keepalives.
"""
_GLOBAL_KEYS = (
    "-a",
    "standby",
    "1",
    "ttyskeepawake",
    "1",
    "hibernatemode",
    "3",
    "networkoversleep",
    "0",
    "tcpkeepalive",
    "1",
    "powernap",
    "1",
    "lidwake",
    "1",
)

"""The AC-power keys: 1-minute display sleep, no idle system sleep, no disk sleep."""
_AC_KEYS = ("-c", "displaysleep", "1", "sleep", "0", "disksleep", "0", "womp", "1")

"""The battery keys: the same timers, with the same wake-on-packet rule."""
_BATTERY_KEYS = ("-b", "displaysleep", "1", "sleep", "0", "disksleep", "0", "womp", "1")


def run(argv: Sequence[str]) -> int:
    """Apply every supported key, per power source, in convergence order.

    ``argv`` carries no flags; the activation script passes none.
    """
    if argv:
        _support.error(_LABEL, f"unexpected argument {argv[0]!r}")
        return 2
    if not _executable(PMSET):
        return 0
    steps: list[tuple[str, ...]] = [
        _GLOBAL_KEYS,
        # hibernatefile set separately: a path argument on the same line as other
        # flag-value pairs is easy to misread as a flag rather than a path.
        ("-a", "hibernatefile", "/var/vm/sleepimage"),
    ]
    if _supports("lowpowermode"):
        # WHY: lowpowermode is set per source BEFORE the per-source timers, so any
        # OS preset adjustments it triggers are then overridden by the explicit
        # values below.
        steps.append(("-c", "lowpowermode", "0"))
        steps.append(("-b", "lowpowermode", "1"))
    steps.append(_AC_KEYS)
    steps.append(_BATTERY_KEYS)
    if _supports("lessbright"):
        # lessbright dims the display on battery to extend runtime, and there is no
        # separate AC-source control for it.
        steps.append(("-b", "lessbright", "1"))
    for step in steps:
        completed = _support.run((PMSET, *step))
        if completed.returncode != 0:
            _support.fail(_LABEL, f"failed to apply pmset settings: {' '.join(step)}")
    return 0


def _supports(capability: str) -> bool:
    """Report whether this hardware advertises ``capability``."""
    # WHY a failed probe reads as unsupported: ``pmset -g cap`` rarely fails on a
    # live system, and any real pmset failure surfaces when the value is written.
    completed = _support.capture((PMSET, "-g", "cap"), label=_LABEL)
    return completed.returncode == 0 and capability in completed.stdout.split()


def _executable(path: str) -> bool:
    """Return whether ``path`` is an executable file."""
    return os.path.isfile(path) and os.access(path, os.X_OK)
