"""Behaviour of the host, root, and log-root resolvers the service commands share."""

import json
from pathlib import Path

import pytest

from nucleus.core import platform_
from nucleus_svc import context

"""Public API of this test module (empty)."""
__all__ = ()


def _services(root: Path, log_dir: str) -> Path:
    """Write a ``services.json`` carrying ``log_dir`` for the Windows host."""
    modules = root / "src" / "nucleus_svc"
    modules.mkdir(parents=True)
    document = {"$logging": {"Windows": {"logDir": log_dir, "systemLogDir": log_dir}}}
    (modules / "services.json").write_text(json.dumps(document), encoding="utf-8")
    return root


def test_the_windows_platform_names_the_registry_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The registry carries a Windows host, so its key is the one to read."""
    monkeypatch.delenv("NUCLEUS_HOST", raising=False)
    monkeypatch.setattr(platform_.sys, "platform", "win32")

    assert context.host_name() == "Windows"


def test_the_windows_log_root_expands_its_percent_variables(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A ``%LOCALAPPDATA%`` template is a directory name, not a literal path."""
    local = tmp_path / "local"
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.delenv("NUCLEUS_LOG_DIR", raising=False)
    root = _services(tmp_path / "repo", "%LOCALAPPDATA%\\nucleus\\log")
    monkeypatch.setattr(context, "repository_root", lambda: root)
    monkeypatch.setattr(context, "host_name", lambda: "Windows")

    # WHY the separator stays literal: the template is the Windows one, and a
    # POSIX host keeps each backslash as one component name.
    assert str(context.log_dir()) == f"{local}\\nucleus\\log"


def test_services_json_honors_the_override(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """NUCLEUS_SERVICES_JSON replaces the checkout registry path."""
    registry = tmp_path / "services.json"
    monkeypatch.setenv("NUCLEUS_SERVICES_JSON", str(registry))

    assert context.services_json() == registry


def test_services_json_falls_back_to_the_checkout(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Without an override the registry sits under the repository root."""
    monkeypatch.delenv("NUCLEUS_SERVICES_JSON", raising=False)
    monkeypatch.setattr(context, "repository_root", lambda: tmp_path)

    assert context.services_json() == tmp_path / "src" / "nucleus_svc" / "services.json"
