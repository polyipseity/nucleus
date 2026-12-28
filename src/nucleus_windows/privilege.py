"""Windows privilege and console probes shared by Windows-only commands."""

import ctypes
import os
import sys
from collections.abc import Callable
from typing import Protocol, cast

from nucleus.core import sudo

"""Public API of the Windows privilege probe module."""
__all__ = (
    "has_console_window",
    "is_administrator",
    "is_interactive",
)


class _Shell32(Protocol):
    """The shell32 entry points this module probes."""

    def IsUserAnAdmin(self) -> int:
        """Return nonzero when the current process is elevated."""
        ...


class _Kernel32(Protocol):
    """The kernel32 entry points this module probes."""

    def GetConsoleWindow(self) -> int:
        """Return the attached console window handle, or zero when absent."""
        ...


class _Windll(Protocol):
    """The Windows DLL namespace probed on Windows."""

    shell32: _Shell32
    kernel32: _Kernel32


def _windll() -> _Windll:
    """Return ``ctypes.windll`` on Windows."""
    # ctypes exposes windll only on Windows; every caller guards on sys.platform.
    windll = ctypes.windll  # ty: ignore[possibly-missing-attribute] - Windows-only ctypes attribute
    return cast("_Windll", windll)


def is_administrator() -> bool:
    """Return whether the current process has administrator privileges."""
    if sys.platform == "win32":
        return bool(_windll().shell32.IsUserAnAdmin())
    geteuid = getattr(os, "geteuid", None)
    if geteuid is None:
        return False
    get_root = cast("Callable[[], int]", geteuid)
    return get_root() == 0


def has_console_window() -> bool:
    """Return whether this process is attached to a Windows console window."""
    if sys.platform != "win32":
        return False
    return bool(_windll().kernel32.GetConsoleWindow())


def is_interactive() -> bool:
    """Return whether an interactive Windows prompt is allowed."""
    return not sudo.noninteractive_requested() and has_console_window()
