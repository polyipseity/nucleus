"""The USER and SYSTEM data roots and the ``~/.nucleus`` link directory.

``defaults`` computes paths without touching disk; ``create_user_roots`` and
``create_hub`` are the activation creators that materialize the root links and
hub.
"""

import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import fs
from nucleus.core.platform_ import Host

if sys.platform != "win32":
    import pwd

"""Public API of this module."""
__all__ = (
    "USER_ROOT_ENV",
    "Layout",
    "Roots",
    "create_hub",
    "create_user_roots",
    "defaults",
    "layout",
    "link_dir",
    "system_root",
    "user_root",
)

"""The environment variable that relocates the USER root for one process."""
USER_ROOT_ENV = "NUCLEUS_USER_ROOT"


@dataclass(frozen=True, slots=True)
class Roots:
    """The USER and SYSTEM native roots of one host."""

    user: Path
    system: Path


@dataclass(frozen=True, slots=True)
class Layout:
    """Every path the root and hub creators create, link, or chown."""

    user_root: Path
    """The USER data root directory."""

    system_root: Path
    """The SYSTEM data root directory."""

    user_links: tuple[tuple[Path, Path], ...]
    """``(link, target)`` pairs under the USER root, in creation order."""

    system_links: tuple[tuple[Path, Path], ...]
    """``(link, target)`` pairs under the SYSTEM root, in creation order."""

    user_chown_dirs: tuple[Path, ...]
    """Directories chowned recursively beside the USER root."""

    hub_dir: Path
    """The ``~/.nucleus`` directory."""

    hub_links: tuple[tuple[Path, Path], ...]
    """``(link, target)`` pairs inside the hub, in creation order."""

    hub_chown_paths: tuple[Path, ...]
    """Paths chowned non-recursively after the hub links exist."""


def layout(host: Host, home: Path) -> Layout:
    """Return the activation paths for ``host`` and the user's ``home``.

    The root path values mirror those declared in
    ``src/nucleus/config/nucleus-roots.nix``.

    Raises:
        ValueError: When ``host`` is Windows, which has no Nix root activation.
    """
    hub_dir = home / ".nucleus"
    match host:
        case Host.MACOS:
            user_root = home / "Library" / "Application Support" / "nucleus"
            system_root = Path("/Library/Application Support/nucleus")
            logs_target = home / "Library" / "Logs" / "nucleus"
            state_target = home / "Library" / "State" / "nucleus"
            user_links = (
                (user_root / "logs", logs_target),
                (user_root / "state", state_target),
            )
            system_links = ((system_root / "logs", Path("/var/log/nucleus")),)
            user_chown_dirs = (logs_target, state_target)
        case Host.LINUX:
            user_root = home / ".local" / "share" / "nucleus"
            system_root = Path("/var/lib/nucleus")
            logs_target = home / ".local" / "state" / "nucleus" / "log"
            user_links = ((user_root / "logs", logs_target),)
            system_links = (
                (system_root / "logs", Path("/var/log/nucleus")),
                (system_root / "run", Path("/run/nucleus")),
            )
            user_chown_dirs = (logs_target.parent,)
        case Host.WINDOWS:
            raise ValueError("Windows has no Nix root activation layout")
    return Layout(
        user_root=user_root,
        system_root=system_root,
        user_links=user_links,
        system_links=system_links,
        user_chown_dirs=user_chown_dirs,
        hub_dir=hub_dir,
        hub_links=(
            (hub_dir / "user", user_root),
            (hub_dir / "system", system_root),
        ),
        hub_chown_paths=(hub_dir, hub_dir / "user", hub_dir / "system"),
    )


def create_user_roots(
    host: Host,
    home: Path,
    user: str,
    *,
    layout: Layout | None = None,
) -> None:
    """Create the root directories, conventional links, and ownership.

    The Nix root path values live in ``src/nucleus/config/nucleus-roots.nix``.
    ``layout`` defaults to the real paths for ``host`` and ``home``.
    """
    resolved = layout if layout is not None else _layout_for(host, home)
    fs.ensure_dir(resolved.user_root)
    fs.ensure_dir(resolved.system_root)
    for _, target in resolved.user_links:
        fs.ensure_dir(target)
    for link, target in resolved.user_links:
        _ln_sfn(target, link)
    for _, target in resolved.system_links:
        fs.ensure_dir(target)
    for link, target in resolved.system_links:
        _ln_sfn(target, link)
    _chown_tree(resolved.user_root, user)
    for directory in resolved.user_chown_dirs:
        _chown_tree(directory, user)


def create_hub(
    host: Host,
    home: Path,
    user: str,
    *,
    layout: Layout | None = None,
) -> None:
    """Create ``~/.nucleus`` and point its entries at the two roots.

    The Nix root path values live in ``src/nucleus/config/nucleus-roots.nix``.
    ``layout`` defaults to the real paths for ``host`` and ``home``.
    """
    resolved = layout if layout is not None else _layout_for(host, home)
    fs.ensure_dir(resolved.hub_dir)
    for link, target in resolved.hub_links:
        _ln_sfn(target, link)
    for path in resolved.hub_chown_paths:
        _chown(path, user, follow=True)


def _layout_for(host: Host, home: Path) -> Layout:
    """Build the default layout for ``host`` and ``home``."""
    return layout(host, home)


def _ln_sfn(target: Path, link: Path) -> None:
    """Reproduce ``ln -sfn target link`` on a POSIX host.

    An existing symlink is left alone when it already points at ``target`` and
    repointed otherwise. A regular file at the destination is replaced. A real
    directory receives a link named after ``target.name`` inside it, matching
    what ``ln -sfn`` does without ``-T``.
    """
    destination = link
    while destination.is_dir() and not destination.is_symlink():
        destination = destination / target.name
    if destination.is_symlink():
        if destination.readlink() == target:
            return
        destination.unlink()
    elif destination.exists():
        destination.unlink()
    destination.symlink_to(target)


def _chown_ids(user: str) -> tuple[int, int]:
    """Return the uid and primary gid ``user:`` names on POSIX."""
    if sys.platform == "win32" or not hasattr(pwd, "getpwnam"):
        raise OSError("POSIX ownership is unavailable on Windows")
    entry = pwd.getpwnam(user)
    return entry.pw_uid, entry.pw_gid


def _chown(path: Path, user: str, *, follow: bool) -> None:
    """Change one path's owner and primary group to ``user``."""
    uid, gid = _chown_ids(user)
    shutil.chown(path, uid, gid, follow_symlinks=follow)


def _raise_walk_error(error: OSError) -> None:
    """Raise a directory-walk error so an unreadable tree aborts the chown."""
    raise error


def _chown_tree(root: Path, user: str) -> None:
    """Chown ``root`` and everything below it as ``chown -R user:`` does."""
    _chown(root, user, follow=True)
    for directory, subdirectories, filenames in os.walk(
        root, onerror=_raise_walk_error
    ):
        for name in (*subdirectories, *filenames):
            _chown(Path(directory) / name, user, follow=False)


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
    ``src/nucleus/config/nucleus-roots.nix`` spells the same two paths.
    """
    override = os.environ.get(USER_ROOT_ENV)
    if bool(override):
        return Path(override)
    return defaults(host).user


def system_root(host: Host) -> Path:
    """Return the SYSTEM data root ``host`` uses.

    The system root is machine-wide and has no per-process override, so it is
    always the host default.
    """
    return defaults(host).system


def link_dir() -> Path:
    """Return the ``~/.nucleus`` link directory, the same path on every host."""
    return Path.home() / ".nucleus"
