"""The USER and SYSTEM data roots and the ``~/.nucleus`` link directory.

Roots are computed, never created: activation owns directory creation.
"""

import os
from dataclasses import dataclass
from pathlib import Path

from nucleus.core.platform_ import Host

"""Public API of this module."""
__all__ = ("USER_ROOT_ENV", "Roots", "defaults", "link_dir", "user_root")

"""The environment variable that relocates the USER root for one process."""
USER_ROOT_ENV = "NUCLEUS_USER_ROOT"


@dataclass(frozen=True, slots=True)
class Roots:
    """The USER and SYSTEM native roots of one host."""

    user: Path
    system: Path


def defaults(host: Host) -> Roots:
    """Return the root paths for ``host`` without touching the filesystem."""
    match host:
        case Host.MACOS:
            return Roots(
                user=Path.home() / "Library" / "Application Support" / "nucleus",
                system=Path("/Library/Application Support/nucleus"),
            )
        case Host.LINUX:
            return Roots(
                user=Path.home() / ".local" / "share" / "nucleus",
                system=Path("/var/lib/nucleus"),
            )
        case Host.WINDOWS:
            return Roots(
                user=Path(os.environ["LOCALAPPDATA"]) / "nucleus",
                system=Path(os.environ["PROGRAMDATA"]) / "nucleus",
            )


def user_root(host: Host) -> Path:
    """Return the USER data root ``host`` uses, honouring ``USER_ROOT_ENV``.

    All user-scoped data lives under this root, never under ``~/.config/nucleus``,
    which is only where an older layout left its state. ``nucleusUserRootFor`` in
    ``src/modules/lib/nucleus-roots.nix`` spells the same two paths for Nix.
    """
    override = os.environ.get(USER_ROOT_ENV)
    if override:
        return Path(override)
    return defaults(host).user


def link_dir() -> Path:
    """Return the ``~/.nucleus`` link directory, the same path on every host."""
    return Path.home() / ".nucleus"
