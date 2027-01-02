"""Apply the Caps Lock RomanSwitch state to the console user's GUI session.

WHY this step exists: nix-darwin writes NSGlobalDomain.TISRomanSwitchState
declaratively, but already-running processes keep the cached HIToolbox state
until logout. Measured on macOS 26 (Darwin 25): TISSetRomanSwitchState exists as
a private HIToolbox symbol, but it only updates the calling process; fresh
processes read the default correctly; and ``launchctl kickstart -k`` of
com.apple.imklaunchagent, com.apple.TextInputMenuAgent, and
com.apple.TextInputSwitcher fails with "Operation not permitted while System
Integrity Protection is engaged". This helper calls TISSetRomanSwitchState in the
console user's GUI session so the setting is applied through the private
HIToolbox path autostart uses, while the declarative default remains the source
of truth for new processes and the next login.
"""

import sys
from collections.abc import Sequence

from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("NAME", "run")

"""The activation step name."""
NAME = "macos-configure-caps-lock"

"""The label every line from this step carries."""
_LABEL = "caps-lock"

"""The states the preference accepts."""
_STATES = ("0", "1")

"""The probe the console session runs: set the state, then read it back.

WHY a child interpreter rather than an in-process ctypes call: the setter only
affects the calling process's HIToolbox connection, so the call has to happen
inside the session that owns the setting.
"""
_PROBE = """import ctypes, sys
state = bool(int(sys.argv[1]))
hb = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Versions/A/Frameworks/HIToolbox.framework/HIToolbox")
setter = hb.TISSetRomanSwitchState
setter.restype = None
setter.argtypes = [ctypes.c_bool]
setter(state)
is_enabled = hb.TISIsRomanSwitchEnabled
is_enabled.restype = ctypes.c_bool
print(int(is_enabled()))"""


def run(argv: Sequence[str]) -> int:
    """Set the declared state for the console user and verify it took."""
    state = argv[0] if argv else "0"
    if len(argv) > 1 or state not in _STATES:
        _support.fail(
            _LABEL, f"expected Caps Lock RomanSwitch state 0 or 1, got {state!r}."
        )
    user = _support.console_user()
    if user is None:
        _support.say(_LABEL, "no active non-root console user, skipping hot-apply")
        return 0
    # WHY sys.executable: the host installs no Command Line Tools, so
    # /usr/bin/python3 is a stub that prompts for them instead of running.
    completed = _support.capture(
        _support.asuser(user, (sys.executable, "-c", _PROBE, state)), label=_LABEL
    )
    probe = (completed.stdout + completed.stderr).strip()
    if completed.returncode != 0:
        _support.fail(
            _LABEL,
            f"failed to apply Caps Lock RomanSwitch state {state} for user "
            f"{user.name!r}: {probe}",
        )
    if probe != state:
        _support.fail(
            _LABEL,
            f"Caps Lock RomanSwitch state probe returned {probe!r} for user "
            f"{user.name!r}, expected {state!r}.",
        )
    _support.say(
        _LABEL,
        f"applied Caps Lock RomanSwitch state {state} for user {user.name!r}.",
    )
    return 0
