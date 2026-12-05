"""Host detection for the three hosts nucleus provisions."""

import sys
from enum import StrEnum

"""Public API of this module."""
__all__ = ("Host", "current_host")


class Host(StrEnum):
    """A provisioned host, valued exactly as ``host-platform-registry.json`` keys it."""

    MACOS = "macOS"
    LINUX = "NixOS"
    WINDOWS = "Windows"


def current_host() -> Host:
    """Return the host whose ``sys.platform`` value is ``darwin``, ``linux`` or ``win32``."""
    match sys.platform:
        case "darwin":
            return Host.MACOS
        case "linux":
            return Host.LINUX
        case "win32":
            return Host.WINDOWS
        case other:
            raise ValueError(f"unsupported platform: {other}")
