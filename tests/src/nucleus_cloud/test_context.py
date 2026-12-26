"""The host identity ``nucleus cloud`` resolves before it reads any document."""

import json
import sys
from pathlib import Path

import pytest

from nucleus.core import process, stream
from nucleus_cloud import context

"""Public API of this test module (empty)."""
__all__ = ()


def _no_child(argv: tuple[str, ...], **_options: object) -> process.Completed:
    """Fail the test that spawns one, naming the argv it tried."""
    raise AssertionError(f"unexpected child process: {argv!r}")


def test_the_username_comes_from_the_environment_not_a_child(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Windows carries no ``id``, and every subcommand resolves the registry user."""
    monkeypatch.setattr(stream, "run", _no_child)
    monkeypatch.setenv("LOGNAME", "tester")
    assert context.username() == "tester"


def test_the_user_root_follows_the_windows_root(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The passphrase and the replica state live under ``%LOCALAPPDATA%`` there."""
    local = tmp_path / "local"
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.delenv("NUCLEUS_USER_ROOT", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path / "programdata"))
    assert context.user_root() == local / "nucleus"


def test_the_user_root_keeps_the_darwin_root(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The macOS root stays ``~/Library/Application Support/nucleus``."""
    home = tmp_path / "home"
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.delenv("NUCLEUS_USER_ROOT", raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    assert context.user_root() == home / "Library" / "Application Support" / "nucleus"


def test_the_user_root_override_wins_on_every_host(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``NUCLEUS_USER_ROOT`` is what the activation hands every child."""
    override = tmp_path / "override"
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("NUCLEUS_USER_ROOT", str(override))
    assert context.user_root() == override


def test_the_windows_log_dir_expands_percent_variables(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The USER log root expands ``%LOCALAPPDATA%`` from the environment."""
    local = tmp_path / "local"
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setenv("NUCLEUS_HOST", "Windows")
    root = tmp_path / "repo"
    modules = root / "src" / "nucleus_svc"
    modules.mkdir(parents=True)
    (modules / "services.json").write_text(
        json.dumps(
            {
                "$logging": {
                    "Windows": {
                        "logDir": "%LOCALAPPDATA%\\nucleus\\log",
                        "systemLogDir": "%ProgramData%\\nucleus\\log",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(context, "repository_root", lambda: root)

    assert str(context.log_dir()) == f"{local}\\nucleus\\log"
