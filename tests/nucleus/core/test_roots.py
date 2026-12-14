"""Behavioural tests for `nucleus.core.roots`."""

import os
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from nucleus.core import roots
from nucleus.core.platform_ import Host
from nucleus.core.roots import (
    Layout,
    Roots,
    create_hub,
    create_user_roots,
    defaults,
    layout,
    link_dir,
)

if sys.platform != "win32":
    import pwd

"""Public API of this test module (empty)."""
__all__ = ()

"""The Nix root activation is POSIX-only; Windows uses its own apply."""
_posix = pytest.mark.skipif(
    sys.platform == "win32", reason="the Nix root activation is POSIX-only"
)


def test_macos_roots() -> None:
    """macOS keeps the user root under Application Support and the system root direct."""
    assert defaults(Host.MACOS) == Roots(
        user=Path.home() / "Library" / "Application Support" / "nucleus",
        system=Path("/Library/Application Support/nucleus"),
    )


def test_linux_roots() -> None:
    """NixOS uses the local share directory for the user root and `/var/lib` for the system root."""
    assert defaults(Host.LINUX) == Roots(
        user=Path.home() / ".local" / "share" / "nucleus",
        system=Path("/var/lib/nucleus"),
    )


def test_windows_roots_come_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Windows derives both roots from the standard profile variables."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path / "program"))
    assert defaults(Host.WINDOWS) == Roots(
        user=tmp_path / "local" / "nucleus",
        system=tmp_path / "program" / "nucleus",
    )


def test_windows_roots_fail_without_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A missing variable is an error, never a substituted default."""
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    with pytest.raises(KeyError):
        defaults(Host.WINDOWS)


def test_defaults_creates_nothing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Computing the roots leaves the user directory absent."""
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path / "program"))
    for host in Host:
        assert not defaults(host).user.exists()


def test_link_dir_is_the_home_nucleus_directory() -> None:
    """The link directory is `~/.nucleus` on every host."""
    assert link_dir() == Path.home() / ".nucleus"


def _current_user() -> str:
    """Return the passwd account the temporary paths are chowned to."""
    if (
        sys.platform == "win32"
        or not hasattr(pwd, "getpwuid")
        or not hasattr(os, "getuid")
    ):
        raise AssertionError("POSIX ownership is unavailable on Windows")
    return pwd.getpwuid(os.getuid()).pw_name


def _temp_layout(host: Host, root: Path) -> Layout:
    """Return the real root layout with its SYSTEM paths moved below ``root``."""
    home = root / "home"
    system_root = root / "system"
    hub_dir = home / ".nucleus"
    match host:
        case Host.MACOS:
            user_root = home / "Library" / "Application Support" / "nucleus"
            logs_target = home / "Library" / "Logs" / "nucleus"
            state_target = home / "Library" / "State" / "nucleus"
            user_links = (
                (user_root / "logs", logs_target),
                (user_root / "state", state_target),
            )
            system_links = ((system_root / "logs", root / "var-log-nucleus"),)
            user_chown_dirs = (logs_target, state_target)
        case Host.LINUX:
            user_root = home / ".local" / "share" / "nucleus"
            logs_target = home / ".local" / "state" / "nucleus" / "log"
            user_links = ((user_root / "logs", logs_target),)
            system_links = (
                (system_root / "logs", root / "var-log-nucleus"),
                (system_root / "run", root / "run-nucleus"),
            )
            user_chown_dirs = (logs_target.parent,)
        case Host.WINDOWS:
            raise AssertionError("Windows has no Nix root activation layout")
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


def _snapshot(root: Path) -> list[tuple[str, str, str, str]]:
    """Describe every entry under ``root`` without following symlinks."""
    entries: list[tuple[str, str, str, str]] = []
    for directory, subdirectories, filenames in os.walk(root):
        for name in (*subdirectories, *filenames):
            path = Path(directory) / name
            relative = path.relative_to(root).as_posix()
            inode = str(path.lstat().st_ino)
            if path.is_symlink():
                entries.append((relative, "link", str(path.readlink()), inode))
            elif path.is_dir():
                entries.append((relative, "dir", "", inode))
            else:
                entries.append(
                    (relative, "file", path.read_text(encoding="utf-8"), inode)
                )
    return sorted(entries)


@_posix
def test_layout_spells_the_nix_paths() -> None:
    """The default layout matches the two Nix root and hub generators verbatim."""
    home = Path("/home/testuser")
    mac = layout(Host.MACOS, home)
    assert mac == Layout(
        user_root=home / "Library" / "Application Support" / "nucleus",
        system_root=Path("/Library/Application Support/nucleus"),
        user_links=(
            (
                home / "Library" / "Application Support" / "nucleus" / "logs",
                home / "Library" / "Logs" / "nucleus",
            ),
            (
                home / "Library" / "Application Support" / "nucleus" / "state",
                home / "Library" / "State" / "nucleus",
            ),
        ),
        system_links=(
            (
                Path("/Library/Application Support/nucleus") / "logs",
                Path("/var/log/nucleus"),
            ),
        ),
        user_chown_dirs=(
            home / "Library" / "Logs" / "nucleus",
            home / "Library" / "State" / "nucleus",
        ),
        hub_dir=home / ".nucleus",
        hub_links=(
            (home / ".nucleus" / "user", mac.user_root),
            (
                home / ".nucleus" / "system",
                Path("/Library/Application Support/nucleus"),
            ),
        ),
        hub_chown_paths=(
            home / ".nucleus",
            home / ".nucleus" / "user",
            home / ".nucleus" / "system",
        ),
    )
    linux = layout(Host.LINUX, home)
    assert linux == Layout(
        user_root=home / ".local" / "share" / "nucleus",
        system_root=Path("/var/lib/nucleus"),
        user_links=(
            (
                home / ".local" / "share" / "nucleus" / "logs",
                home / ".local" / "state" / "nucleus" / "log",
            ),
        ),
        system_links=(
            (Path("/var/lib/nucleus") / "logs", Path("/var/log/nucleus")),
            (Path("/var/lib/nucleus") / "run", Path("/run/nucleus")),
        ),
        user_chown_dirs=(home / ".local" / "state" / "nucleus",),
        hub_dir=home / ".nucleus",
        hub_links=(
            (home / ".nucleus" / "user", linux.user_root),
            (home / ".nucleus" / "system", Path("/var/lib/nucleus")),
        ),
        hub_chown_paths=(
            home / ".nucleus",
            home / ".nucleus" / "user",
            home / ".nucleus" / "system",
        ),
    )


@_posix
def test_layout_rejects_windows() -> None:
    """Windows has no Nix root activation layout."""
    with pytest.raises(ValueError):
        layout(Host.WINDOWS, Path("/home/testuser"))


@_posix
@pytest.mark.parametrize("host", [Host.MACOS, Host.LINUX])
def test_create_user_roots_creates_the_links(host: Host, tmp_path: Path) -> None:
    """The user and system links and their physical target directories appear."""
    resolved = _temp_layout(host, tmp_path)
    home = tmp_path / "home"
    create_user_roots(host, home, _current_user(), layout=resolved)
    assert resolved.user_root.is_dir()
    assert resolved.system_root.is_dir()
    for link, target in (*resolved.user_links, *resolved.system_links):
        assert link.is_symlink()
        assert link.readlink() == target
        assert target.is_dir()


@_posix
def test_create_hub_creates_the_user_and_system_entries(tmp_path: Path) -> None:
    """The hub points its user and system entries at the two roots."""
    resolved = _temp_layout(Host.MACOS, tmp_path)
    home = tmp_path / "home"
    user = _current_user()
    create_user_roots(Host.MACOS, home, user, layout=resolved)
    create_hub(Host.MACOS, home, user, layout=resolved)
    assert resolved.hub_dir.is_dir()
    assert (resolved.hub_dir / "user").readlink() == resolved.user_root
    assert (resolved.hub_dir / "system").readlink() == resolved.system_root


@_posix
def test_second_call_changes_nothing(tmp_path: Path) -> None:
    """Both creators are idempotent: no entry is recreated or rewritten."""
    resolved = _temp_layout(Host.MACOS, tmp_path)
    home = tmp_path / "home"
    user = _current_user()
    create_user_roots(Host.MACOS, home, user, layout=resolved)
    roots_once = _snapshot(tmp_path)
    create_user_roots(Host.MACOS, home, user, layout=resolved)
    assert _snapshot(tmp_path) == roots_once
    create_hub(Host.MACOS, home, user, layout=resolved)
    hub_once = _snapshot(tmp_path)
    create_hub(Host.MACOS, home, user, layout=resolved)
    assert _snapshot(tmp_path) == hub_once


@_posix
def test_regular_file_where_a_link_belongs_is_replaced(tmp_path: Path) -> None:
    """``ln -sfn`` replaces a regular file at the link path with the symlink."""
    resolved = _temp_layout(Host.MACOS, tmp_path)
    home = tmp_path / "home"
    link, target = resolved.user_links[0]
    resolved.user_root.mkdir(parents=True)
    link.write_text("old\n", encoding="utf-8")
    create_user_roots(Host.MACOS, home, _current_user(), layout=resolved)
    assert link.is_symlink()
    assert link.readlink() == target


@_posix
def test_directory_where_a_link_belongs_receives_the_link_inside_it(
    tmp_path: Path,
) -> None:
    """``ln -sfn`` puts a link named after the target basename inside a real directory."""
    resolved = _temp_layout(Host.MACOS, tmp_path)
    home = tmp_path / "home"
    link, target = resolved.user_links[0]
    link.mkdir(parents=True)
    create_user_roots(Host.MACOS, home, _current_user(), layout=resolved)
    assert link.is_dir()
    assert not link.is_symlink()
    nested = link / target.name
    assert nested.is_symlink()
    assert nested.readlink() == target


@_posix
def test_existing_symlink_pointing_elsewhere_is_repointed(tmp_path: Path) -> None:
    """An existing hub symlink with the wrong target is repointed at the root."""
    resolved = _temp_layout(Host.MACOS, tmp_path)
    home = tmp_path / "home"
    user = _current_user()
    create_user_roots(Host.MACOS, home, user, layout=resolved)
    wrong = tmp_path / "wrong"
    wrong.mkdir()
    entry = resolved.hub_dir / "user"
    resolved.hub_dir.mkdir(parents=True)
    entry.symlink_to(wrong)
    create_hub(Host.MACOS, home, user, layout=resolved)
    assert entry.is_symlink()
    assert entry.readlink() == resolved.user_root


@_posix
def test_walk_error_aborts_the_chown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unreadable subdirectory surfaces instead of being silently skipped."""
    resolved = _temp_layout(Host.MACOS, tmp_path)
    home = tmp_path / "home"

    def fail_walk(
        top: str,
        *,
        onerror: Callable[[OSError], object],
    ) -> list[tuple[str, list[str], list[str]]]:
        """Report a walk error through ``onerror`` and yield no entries."""
        onerror(OSError("permission denied"))
        return []

    monkeypatch.setattr(roots.os, "walk", fail_walk)
    with pytest.raises(OSError, match="permission denied"):
        create_user_roots(Host.MACOS, home, _current_user(), layout=resolved)
