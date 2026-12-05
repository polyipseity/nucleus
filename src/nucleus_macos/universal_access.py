"""Configure the Accessibility preferences that stay user-scoped."""

import re
from collections.abc import Sequence

from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("NAME", "run")

"""The activation step name."""
NAME = "macos-configure-universal-access"

"""The Accessibility keys, their values, and the ``defaults`` scalar types."""
_KEYS = (
    ("FontSizeCategory", "AX1", "string"),
    ("cursorSize", "1.33", "float"),
    ("reduceMotion", "false", "bool"),
    ("reduceTransparency", "false", "bool"),
    ("showWindowTitlebarIcons", "true", "bool"),
)

"""The defaults output that means a privacy grant is missing."""
_PERMISSION = re.compile(r"Operation not permitted|Permission denied", re.IGNORECASE)


def run(argv: Sequence[str]) -> int:
    """Write every Accessibility key, reporting a missing grant once."""
    if argv:
        _support.fail(NAME, "usage: macos-configure-universal-access")
    emitted = False
    for key, value, kind in _KEYS:
        emitted = _set(key, value, kind, emitted)
    return 0


def _set(key: str, value: str, kind: str, emitted: bool) -> bool:
    """Write one key and return whether the FDA warning has now been printed."""
    completed = _support.run(
        (
            _support.DEFAULTS,
            "write",
            "com.apple.universalaccess",
            key,
            f"-{kind}",
            value,
        )
    )
    if completed.returncode == 0:
        return emitted
    detail = (completed.stderr or completed.stdout).strip()
    if not _PERMISSION.search(detail):
        _support.fail(
            NAME, f"failed to set com.apple.universalaccess {key} ({detail})."
        )
    emitted = _support.fda_warning(NAME, "Accessibility preferences", emitted)
    _support.fail(
        NAME,
        "Failed to set 'com.apple.universalaccess' "
        f"'{key}'. Ensure Full Disk Access and Accessibility permissions are granted.",
    )
