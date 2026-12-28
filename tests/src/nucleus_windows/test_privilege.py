"""Behaviour of the centralized Windows privilege and interaction probes."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from nucleus.core import sudo
from nucleus_windows import privilege

"""Public API of this test module (empty)."""
__all__ = ()


def _windll(*, admin: int, console: int) -> SimpleNamespace:
    """Return a fake ``ctypes.windll`` carrying only the two probed APIs."""
    return SimpleNamespace(
        shell32=SimpleNamespace(IsUserAnAdmin=lambda: admin),
        kernel32=SimpleNamespace(GetConsoleWindow=lambda: console),
    )


def test_is_administrator_uses_euid_off_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Off Windows, only a root effective uid counts as administrator."""
    monkeypatch.setattr(privilege.sys, "platform", "darwin")
    monkeypatch.setattr(privilege.os, "geteuid", lambda: 0, raising=False)
    assert privilege.is_administrator() is True
    monkeypatch.setattr(privilege.os, "geteuid", lambda: 1000, raising=False)
    assert privilege.is_administrator() is False


def test_is_administrator_is_false_off_windows_without_geteuid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A platform without ``geteuid`` has no off-Windows administrator."""
    monkeypatch.setattr(privilege.sys, "platform", "darwin")
    monkeypatch.delattr(privilege.os, "geteuid", raising=False)
    assert privilege.is_administrator() is False


@pytest.mark.parametrize(("admin", "expected"), ((1, True), (0, False)))
def test_is_administrator_delegates_to_shell32_on_windows(
    admin: int,
    expected: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """On Windows the shell32 IsUserAnAdmin result decides administrator."""
    monkeypatch.setattr(privilege.sys, "platform", "win32")
    monkeypatch.setattr(
        privilege.ctypes,
        "windll",
        _windll(admin=admin, console=1),
        raising=False,
    )
    assert privilege.is_administrator() is expected


def test_has_console_window_is_false_off_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Off Windows there is no Windows console window to attach."""
    monkeypatch.setattr(privilege.sys, "platform", "darwin")
    monkeypatch.setattr(
        privilege.ctypes,
        "windll",
        _windll(admin=1, console=123),
        raising=False,
    )
    assert privilege.has_console_window() is False


@pytest.mark.parametrize(("handle", "expected"), ((123, True), (0, False)))
def test_has_console_window_delegates_to_kernel32_on_windows(
    handle: int,
    expected: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """On Windows a nonzero kernel32 GetConsoleWindow handle means attached."""
    monkeypatch.setattr(privilege.sys, "platform", "win32")
    monkeypatch.setattr(
        privilege.ctypes,
        "windll",
        _windll(admin=1, console=handle),
        raising=False,
    )
    assert privilege.has_console_window() is expected


def test_is_interactive_requires_console_and_unmarked_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A Windows prompt is allowed only with a console and no strict marker."""
    monkeypatch.delenv(sudo.NONINTERACTIVE_ENV, raising=False)
    monkeypatch.setattr(privilege, "has_console_window", lambda: True)
    assert privilege.is_interactive() is True
    monkeypatch.setattr(privilege, "has_console_window", lambda: False)
    assert privilege.is_interactive() is False
    monkeypatch.setattr(privilege, "has_console_window", lambda: True)
    monkeypatch.setenv(sudo.NONINTERACTIVE_ENV, "1")
    assert privilege.is_interactive() is False


def test_is_interactive_reuses_the_core_strict_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The strict environment decision comes from the shared core helper."""
    monkeypatch.setattr(privilege, "has_console_window", lambda: True)
    monkeypatch.setattr(sudo, "noninteractive_requested", lambda: True)
    assert privilege.is_interactive() is False
    source = Path(privilege.__file__).read_text(encoding="utf-8")
    assert "NUCLEUS_NONINTERACTIVE" not in source
