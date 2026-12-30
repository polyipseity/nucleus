"""The ``nucleus apply`` log-root expansion for Windows templates."""

import json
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


def _capture(monkeypatch: pytest.MonkeyPatch, answer: str) -> list[dict[str, object]]:
    """Record every probe's ``stream.run`` options and answer ``answer``."""
    calls: list[dict[str, object]] = []

    def fake(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the probe options and answer as the probe child would."""
        calls.append(options)
        return process.Completed(argv=argv, returncode=0, stdout=answer, stderr="")

    monkeypatch.setattr(env.stream, "run", fake)
    return calls


def test_is_root_reads_the_identity_without_printing_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The root probe parses ``id -u`` instead of forwarding its answer."""
    calls = _capture(monkeypatch, "0\n")
    assert env.is_root() is True
    (call,) = calls
    assert call["display"] is stream.Display.HIDDEN
    assert call["reason"] is stream.HiddenReason.PROTOCOL
    assert call["label"] == "env"
    assert call["check"] is False
    assert "out" not in call and "err" not in call


def test_the_login_probe_reads_the_name_without_printing_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The login probe parses ``id -un`` instead of forwarding its answer."""
    calls = _capture(monkeypatch, "polyipseity\n")
    assert env.login_name() == "polyipseity"
    (call,) = calls
    assert call["display"] is stream.Display.HIDDEN
    assert call["reason"] is stream.HiddenReason.PROTOCOL
    assert call["label"] == "env"
    assert call["check"] is True
    assert "out" not in call and "err" not in call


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
