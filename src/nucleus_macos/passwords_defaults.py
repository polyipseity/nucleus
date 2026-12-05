"""Configure the PassKit password and verification-code policy."""

import re
from collections.abc import Sequence

from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("NAME", "run")

"""The activation step name."""
NAME = "macos-configure-passwords-defaults"

"""The policy keys, their values, and the ``defaults`` scalar types."""
_KEYS = (
    ("AutoFillPasskeysAndPasswords", "true", "bool"),
    ("AutoFillPasskeysAndPasswordsSource", "com.apple.Passwords", "string"),
    ("SetupVerificationCodesEnabled", "true", "bool"),
    ("DeleteVerificationCodesAfterUse", "false", "bool"),
)

"""The defaults output that means a privacy grant is missing."""
_PERMISSION = re.compile(r"Operation not permitted|Permission denied", re.IGNORECASE)


def run(argv: Sequence[str]) -> int:
    """Write every PassKit policy key, reporting a missing grant once."""
    if argv:
        _support.fail(NAME, "usage: macos-configure-passwords-defaults")
    emitted = False
    for key, value, kind in _KEYS:
        emitted = _set(key, value, kind, emitted)
    return 0


def _set(key: str, value: str, kind: str, emitted: bool) -> bool:
    """Write one key and return whether the FDA warning has now been printed."""
    completed = _support.run(
        (_support.DEFAULTS, "write", "com.apple.PassKit.policy", key, f"-{kind}", value)
    )
    if completed.returncode == 0:
        return emitted
    detail = (completed.stderr or completed.stdout).strip()
    if not _PERMISSION.search(detail):
        _support.fail(NAME, f"failed to set PassKit policy key {key} ({detail}).")
    emitted = _support.fda_warning(
        NAME, "protected PassKit policy preferences", emitted
    )
    _support.fail(
        NAME,
        f"failed to set PassKit policy key {key} due to missing privacy authorization.",
    )
