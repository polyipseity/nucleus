"""The ``nucleus apply`` log-root expansion for Windows templates."""

import json
from pathlib import Path

import pytest

from nucleus_apply import env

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


def test_the_user_log_dir_expands_percent_variables(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The USER log root expands ``%LOCALAPPDATA%`` from the environment."""
    local = tmp_path / "local"
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setenv("NUCLEUS_HOST", "Windows")
    monkeypatch.delenv("NUCLEUS_LOG_DIR", raising=False)
    root = _checkout(
        tmp_path,
        {
            "logDir": "%LOCALAPPDATA%\\nucleus\\log",
            "systemLogDir": "%ProgramData%\\nucleus\\log",
        },
    )
    assert str(env.log_dir(root)) == f"{local}\\nucleus\\log"


def test_the_system_log_dir_expands_percent_variables(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The SYSTEM log root expands ``%ProgramData%`` from the environment."""
    programdata = tmp_path / "programdata"
    monkeypatch.setenv("ProgramData", str(programdata))
    monkeypatch.setenv("NUCLEUS_HOST", "Windows")
    monkeypatch.delenv("NUCLEUS_SYSTEM_LOG_DIR", raising=False)
    root = _checkout(
        tmp_path,
        {
            "logDir": "%LOCALAPPDATA%\\nucleus\\log",
            "systemLogDir": "%ProgramData%\\nucleus\\log",
        },
    )
    assert str(env.system_log_dir(root)) == f"{programdata}\\nucleus\\log"
