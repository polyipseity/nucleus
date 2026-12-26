"""Static command dispatch for installations without distribution metadata.

The Nix store wrapper and the Windows handover run ``nucleus`` from a source
tree that carries no installed-distribution metadata, so the
``nucleus.commands`` entry-point lookup in :func:`nucleus.main` cannot resolve
there. This module maps each command for that tree to the package beside it.
"""

import sys
from collections.abc import Mapping
from types import MappingProxyType

import nucleus
from nucleus import Invocation

"""Public API of this module."""
__all__ = ("command_modules", "main")

"""The command that runs its own entry module on Windows."""
_WINDOWS_APPLY = "nucleus_windows.entry"

"""The public command names, matching the ``nucleus.commands`` entry points."""
_COMMANDS: tuple[str, ...] = (
    "ai",
    "apply",
    "bootstrap",
    "check",
    "cloud",
    "config",
    "gc",
    "logs",
    "packages",
    "svc",
    "test",
    "update",
    "utils",
    "vm",
)


def command_modules(platform: str = sys.platform) -> Mapping[str, str]:
    """Return the module path for every command on ``platform``.

    Every command maps to ``nucleus_<name>``, except that on Windows ``apply``
    maps to the Windows entry module, which owns that host's privilege contract.
    The store tree carries no distribution metadata, so callers need this fixed
    map instead of the entry-point lookup.
    """
    windows = platform == "win32"
    return MappingProxyType(
        {
            name: _WINDOWS_APPLY if windows and name == "apply" else f"nucleus_{name}"
            for name in _COMMANDS
        }
    )


def main(invocation: Invocation) -> int:
    """Run the command ``invocation.args`` names through the static command map.

    This runs through the static map because the store tree has no distribution
    metadata for the entry-point lookup.
    """
    return nucleus.main(invocation.args, command_modules=command_modules())
