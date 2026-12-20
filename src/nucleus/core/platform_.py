"""Host detection for the three hosts nucleus provisions."""

import os
import sys
from collections.abc import Mapping
from enum import StrEnum

"""Public API of this module."""
__all__ = (
    "Host",
    "current_host",
    "host_for_platform",
    "host_name",
    "host_name_for",
)

"""The environment variable that overrides the recorded host name."""
_HOST_ENV = "NUCLEUS_HOST"


class Host(StrEnum):
    """A provisioned host, valued exactly as ``host-platform-registry.json`` keys it."""

    MACOS = "macOS"
    LINUX = "NixOS"
    WINDOWS = "Windows"


"""The registry host name each provisioned host answers."""
_HOST_NAMES: Mapping[Host, str] = {
    Host.MACOS: "MacBook",
    Host.LINUX: "NixOS",
    Host.WINDOWS: "Windows",
}


def host_for_platform(platform: str | None = None) -> Host:
    """Return the host ``platform`` names, defaulting to ``sys.platform``."""
    selected = sys.platform if platform is None else platform
    match selected:
        case "darwin":
            return Host.MACOS
        case "linux":
            return Host.LINUX
        case "win32":
            return Host.WINDOWS
        case other:
            raise ValueError(f"unsupported platform: {other}")


def current_host() -> Host:
    """Return the host whose ``sys.platform`` value is one of the three supported."""
    return host_for_platform()


def host_name(environ: Mapping[str, str] | None = None) -> str:
    """Return the canonical host name, preferring the override.

    Surrounding whitespace is trimmed, and an override that is blank is
    ignored: a half-set environment variable must not rename the host.
    """
    effective = os.environ if environ is None else environ
    override = effective.get(_HOST_ENV, "").strip()
    if override:
        return override
    return _HOST_NAMES[host_for_platform()]


def host_name_for(host: Host) -> str:
    """Return the registry host name for ``host``."""
    return _HOST_NAMES[host]
