"""The ``nucleus apply`` log-root expansion for Windows templates."""

import json
import sys
from pathlib import Path

import pytest

from nucleus.core import process, space, stream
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


def test_env_probes_stream_live_to_stderr(monkeypatch: pytest.MonkeyPatch) -> None:
    """Root and login probes stream live under the env label without polluting stdout."""
    calls: list[dict[str, object]] = []

    def fake(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the probe options and answer a uid or login name."""
        del argv
        calls.append(options)
        return process.Completed(argv=(), returncode=0, stdout="0\n", stderr="")

    monkeypatch.setattr(env.stream, "run", fake)
    assert env.is_root() is True
    assert env.login_name() == "0"
    for options in calls:
        assert options["display"] is stream.Display.LIVE
        assert options["label"] == "env"
        assert options["out"] is sys.stderr
        assert options["err"] is sys.stderr
    assert calls[0]["check"] is False
    assert calls[1]["check"] is True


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


def test_nix_store_path_reads_the_override_and_defaults_to_nix_store(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The store filesystem comes from NIX_STORE_DIR, else /nix/store."""
    monkeypatch.delenv("NIX_STORE_DIR", raising=False)
    assert env.nix_store_path() == Path("/nix/store")
    store = tmp_path / "store"
    monkeypatch.setenv("NIX_STORE_DIR", str(store))
    assert env.nix_store_path() == store


def test_the_default_health_floor_comes_from_the_shared_policy() -> None:
    """The env default is read from the policy rather than duplicated."""
    assert env.DEFAULT_HEALTH_MIN_FREE_BYTES == space.load().min_free_bytes
