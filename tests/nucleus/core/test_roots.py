"""Behavioural tests for `nucleus.core.roots`."""

from pathlib import Path

import pytest

from nucleus.core.platform_ import Host
from nucleus.core.roots import Roots, defaults, link_dir

"""Public API of this test module (empty)."""
__all__ = ()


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
