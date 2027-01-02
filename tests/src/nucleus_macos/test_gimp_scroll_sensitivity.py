"""Behavioural tests for the GIMP drag-zoom convergence step."""

import subprocess
from collections.abc import Sequence
from pathlib import Path

import pytest

from nucleus_macos import _support
from nucleus_macos import configure_gimp_scroll_sensitivity as gimp

"""Public API of this test module (empty)."""
__all__ = ()


class _System:
    """The tools the step shells out to, answered from a table."""

    def __init__(self, home: Path, version: str, *, group: str = "staff") -> None:
        """Record the home and version to answer with, and every command seen."""
        self.home = home
        self.version = version
        self.group = group
        self.calls: list[tuple[str, ...]] = []

    def run(
        self, argv: Sequence[str], **_options: object
    ) -> subprocess.CompletedProcess[str]:
        """Answer one command, or refuse it."""
        command = tuple(argv)
        self.calls.append(command)
        if command[0] == "/usr/bin/dscl":
            return subprocess.CompletedProcess(
                command, 0, f"NFSHomeDirectory: {self.home}\n", ""
            )
        if command[0] == "/usr/bin/id":
            if not self.group:
                return subprocess.CompletedProcess(command, 1, "", "no such user")
            return subprocess.CompletedProcess(command, 0, f"{self.group}\n", "")
        if command[0] == _support.DEFAULTS:
            return subprocess.CompletedProcess(command, 0, f"{self.version}\n", "")
        return subprocess.CompletedProcess(command, 0, "", "")


@pytest.fixture
def bundle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the step at a bundle the test owns."""
    app = tmp_path / "Applications/GIMP.app"
    app.mkdir(parents=True)
    monkeypatch.setattr(gimp, "_BUNDLE", app)
    return app


@pytest.fixture
def console(monkeypatch: pytest.MonkeyPatch) -> _support.ConsoleUser:
    """Make the test believe a console session is attached."""
    user = _support.ConsoleUser(uid="501", name="admin")
    monkeypatch.setattr(_support, "console_user", lambda: user)
    return user


def _system(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    version: str,
    *,
    group: str = "staff",
) -> _System:
    """Install the answering table over ``_support.run``."""
    system = _System(tmp_path, version, group=group)
    monkeypatch.setattr(_support, "run", system.run)
    return system


def test_a_session_without_a_console_user_does_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bundle: Path
) -> None:
    """A headless or SSH run has no GUI user to converge for, and is not a failure."""
    monkeypatch.setattr(_support, "console_user", lambda: None)
    system = _system(tmp_path, monkeypatch, "3.2.4")

    assert gimp.run(()) == 0
    assert system.calls == []
    assert not (tmp_path / "Library").exists()


def test_the_version_branch_decides_the_profile_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, console: _support.ConsoleUser
) -> None:
    """``3.2.4`` converges the ``3.2`` profile, which is the branch GIMP reads."""
    del console
    bundle = tmp_path / "Applications/GIMP.app"
    bundle.mkdir(parents=True)
    monkeypatch.setattr(gimp, "_BUNDLE", bundle)
    system = _system(tmp_path, monkeypatch, "3.2.4")

    assert gimp.run(()) == 0

    settings = tmp_path / "Library/Application Support/GIMP/3.2/gimprc"
    assert settings.read_text(encoding="utf-8") == "\n(drag-zoom-speed 25.0)\n"
    assert (
        "/usr/sbin/chown",
        "admin:staff",
        str(settings),
    ) in system.calls


def test_an_existing_value_is_replaced_and_every_other_line_survives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, console: _support.ConsoleUser
) -> None:
    """Only the drag-zoom token is the step's subject, so nothing else changes."""
    del console
    bundle = tmp_path / "Applications/GIMP.app"
    bundle.mkdir(parents=True)
    monkeypatch.setattr(gimp, "_BUNDLE", bundle)
    settings = tmp_path / "Library/Application Support/GIMP/3.2/gimprc"
    settings.parent.mkdir(parents=True)
    settings.write_text(
        "(theme dark)\n(drag-zoom-speed 100.0)\n(check-updates yes)\n", encoding="utf-8"
    )
    _system(tmp_path, monkeypatch, "3.2.4")

    assert gimp.run(()) == 0

    assert settings.read_text(encoding="utf-8") == (
        "(theme dark)\n(drag-zoom-speed 25.0)\n(check-updates yes)\n"
    )


def test_a_bundle_without_a_readable_version_warns_and_skips(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    console: _support.ConsoleUser,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Guessing a branch would write a profile GIMP never reads."""
    del console
    bundle = tmp_path / "Applications/GIMP.app"
    bundle.mkdir(parents=True)
    monkeypatch.setattr(gimp, "_BUNDLE", bundle)
    _system(tmp_path, monkeypatch, "3")

    assert gimp.run(()) == 0

    assert "skipping sensitivity convergence" in capsys.readouterr().err
    assert not (tmp_path / "Library").exists()


def test_an_absent_bundle_warns_and_skips(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    console: _support.ConsoleUser,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A host that has not deployed GIMP yet has nothing to converge."""
    del console
    monkeypatch.setattr(gimp, "_BUNDLE", tmp_path / "Applications/GIMP.app")
    system = _system(tmp_path, monkeypatch, "3.2.4")

    assert gimp.run(()) == 0

    assert "skipping sensitivity convergence" in capsys.readouterr().err
    assert system.calls == []


def test_an_ended_console_session_changes_only_the_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, console: _support.ConsoleUser
) -> None:
    """``id -gn`` fails once the session is gone, and the owner write still runs."""
    del console
    bundle = tmp_path / "Applications/GIMP.app"
    bundle.mkdir(parents=True)
    monkeypatch.setattr(gimp, "_BUNDLE", bundle)
    system = _system(tmp_path, monkeypatch, "3.2.4", group="")

    assert gimp.run(()) == 0

    settings = tmp_path / "Library/Application Support/GIMP/3.2/gimprc"
    assert ("/usr/sbin/chown", "admin", str(settings)) in system.calls


def test_a_refused_ownership_write_fails_the_step(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    console: _support.ConsoleUser,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The profile GIMP writes later must belong to its user, not to root."""
    del console
    bundle = tmp_path / "Applications/GIMP.app"
    bundle.mkdir(parents=True)
    monkeypatch.setattr(gimp, "_BUNDLE", bundle)
    system = _system(tmp_path, monkeypatch, "3.2.4")

    def refusing(
        argv: Sequence[str], **_options: object
    ) -> subprocess.CompletedProcess[str]:
        """Answer every command normally, and refuse the ownership write."""
        completed = _System.run(system, argv)
        if argv[0] == "/usr/sbin/chown":
            return subprocess.CompletedProcess(argv, 1, "", "Operation not permitted")
        return completed

    monkeypatch.setattr(_support, "run", refusing)

    assert _support.entry(gimp.run, ()) == 1
    assert "failed to set ownership" in capsys.readouterr().err


def test_an_unexpected_argument_is_refused(bundle: Path) -> None:
    """The activation passes no flags, so a stray one is a wiring error."""
    assert gimp.run(("--force",)) == 2
