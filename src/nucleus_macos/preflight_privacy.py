"""Probe a privacy-gated preference domain before the defaults writes."""

import re
from collections.abc import Sequence

from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("NAME", "run")

"""The activation step name."""
NAME = "macos-configure-preflight-privacy"

"""The defaults output that means the terminal lacks the grant."""
_PERMISSION = re.compile(r"Operation not permitted|Permission denied", re.IGNORECASE)

"""The throwaway key written and deleted by the probe."""
_DOMAIN = "com.apple.universalaccess"
"""The throwaway key the probe writes and deletes."""
_KEY = "NucleusActivationProbe"


def run(argv: Sequence[str]) -> int:
    """Write and delete a probe key, warning when the domain is gated."""
    if len(argv) != 1:
        _support.fail(NAME, "usage: macos-configure-preflight-privacy <repo-root>")
    _support.say(NAME, "checking macOS privacy permissions before defaults writes...")
    written = _support.capture(
        (_support.DEFAULTS, "write", _DOMAIN, _KEY, "-bool", "false"), label=NAME
    )
    deleted = _support.capture((_support.DEFAULTS, "delete", _DOMAIN, _KEY), label=NAME)
    if deleted.returncode == 0:
        return 0
    detail = (written.stderr + written.stdout + deleted.stderr + deleted.stdout).strip()
    if _PERMISSION.search(detail):
        _support.fda_warning(NAME, "protected user preferences", False)
    else:
        _support.warn(
            NAME,
            f"privacy preflight probe failed unexpectedly, {detail}, "
            "continuing with best-effort defaults writes",
        )
    return 0
