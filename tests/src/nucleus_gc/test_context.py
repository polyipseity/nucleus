"""The ``nucleus gc`` log-root expansion for Windows templates."""

import json
from pathlib import Path

import pytest

from nucleus.core import process, stream
from nucleus_gc import context

"""Public API of this test module (empty)."""
__all__ = ()


def _checkout(tmp_path: Path, templates: dict[str, str]) -> Path:
    """Write a checkout whose ``Windows`` entry carries ``templates`` and return its root."""
    root = tmp_path / "repo"
    modules = root / "src" / "nucleus_svc"
    modules.mkdir(parents=True)
    (modules / "services.json").write_text(
        json.dumps({"$logging": {"Windows": templates}}),
        encoding="utf-8",
    )
    return root


def test_login_name_prefers_username_when_user_is_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A Windows-style environment resolves the login without a child probe."""
    monkeypatch.delenv("USER", raising=False)
    monkeypatch.setenv("USERNAME", "windows-user")
    assert context.login_name() == "windows-user"


def test_the_login_probe_is_hidden(monkeypatch: pytest.MonkeyPatch) -> None:
    """The ``id -un`` answer only names the login, so it stays out of the console."""
    calls: list[dict[str, object]] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the probe options and answer with a login name."""
        calls.append(dict(options))
        return process.Completed(
            argv=tuple(argv), returncode=0, stdout="admin\n", stderr=""
        )

    monkeypatch.setattr(context.stream, "run", run)
    assert context._login_from_child() == "admin"
    assert calls[0]["display"] is stream.Display.HIDDEN
    assert calls[0]["reason"] is stream.HiddenReason.PROTOCOL
    assert "out" not in calls[0]
    assert "err" not in calls[0]


def test_the_user_log_dir_expands_percent_variables(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The USER log root expands ``%LOCALAPPDATA%`` from the environment."""
    local = tmp_path / "local"
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setenv("NUCLEUS_HOST", "Windows")
    root = _checkout(
        tmp_path,
        {
            "logDir": "%LOCALAPPDATA%\\nucleus\\log",
            "systemLogDir": "%ProgramData%\\nucleus\\log",
        },
    )
    assert str(context.log_dir(root)) == f"{local}\\nucleus\\log"


def test_the_system_log_dir_expands_percent_variables(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The SYSTEM log root expands ``%ProgramData%`` from the environment."""
    programdata = tmp_path / "programdata"
    monkeypatch.setenv("ProgramData", str(programdata))
    monkeypatch.setenv("NUCLEUS_HOST", "Windows")
    root = _checkout(
        tmp_path,
        {
            "logDir": "%LOCALAPPDATA%\\nucleus\\log",
            "systemLogDir": "%ProgramData%\\nucleus\\log",
        },
    )
    assert str(context.system_log_dir(root)) == f"{programdata}\\nucleus\\log"


def test_run_as_user_uses_the_central_prefix_and_strict_marker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Run-as-user prepends ``sudo -n`` and marks the child noninteractive."""
    monkeypatch.setenv("NIX_CONFIG", "min-free = 0")
    argv = context.run_as_user("admin", ("nix-env", "-p", "/profile"))
    assert argv == [
        "sudo",
        "-n",
        "-u",
        "admin",
        "-H",
        "env",
        "NIX_CONFIG=min-free = 0",
        "NUCLEUS_NONINTERACTIVE=1",
        "nix-env",
        "-p",
        "/profile",
    ]
