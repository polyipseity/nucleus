"""Fixtures that keep every logs test away from a real log directory.

The roots are redirected into ``tmp_path`` before each test, and every removal
goes through a recorder, so no suite can rotate, prune, or write anything the
host reads.
"""

import json
from pathlib import Path

import pytest

from nucleus_logs import context, deletion
from tests.src.nucleus_logs.stub import Recorder

"""Public API of this test configuration module (empty)."""
__all__ = ()

"""The service registry a test checkout carries."""
SERVICES = {
    "$logging": {
        "MacBook": {"logDir": "~/logs", "systemLogDir": "/system/logs"},
        "NixOS": {
            "logDir": "~/.local/share/nucleus/logs",
            "systemLogDir": "/var/lib/nucleus/logs",
        },
    }
}

"""The logging schema a test checkout carries."""
SCHEMA = {
    "definitions": {
        "loggingEntry": {
            "properties": {
                "compress": {"default": True},
                "maxFiles": {"default": 4},
                "maxSize": {"default": 1024},
            }
        }
    }
}


@pytest.fixture(autouse=True)
def _clean_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Clear every variable the command reads, then point both roots into the test."""
    for name in (
        "NUCLEUS_HOST",
        "NUCLEUS_LOG_DIR",
        "NUCLEUS_LOG_EXPIRY",
        "NUCLEUS_REPO_ROOT",
        "NUCLEUS_SYSTEM_LOG_DIR",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("NUCLEUS_SYSTEM_LOG_DIR", str(tmp_path / "system-logs"))


@pytest.fixture(autouse=True)
def removal(monkeypatch: pytest.MonkeyPatch) -> Recorder:
    """Replace the deletion transport with a recorder no test can regret."""
    recorder = Recorder()
    monkeypatch.setattr(deletion, "remove", recorder)
    return recorder


@pytest.fixture
def logs_dir(tmp_path: Path) -> Path:
    """Create and return the USER log root the command resolves."""
    path = tmp_path / "logs"
    path.mkdir()
    return path


@pytest.fixture
def system_logs(tmp_path: Path) -> Path:
    """Create and return the SYSTEM log root the command resolves."""
    path = tmp_path / "system-logs"
    path.mkdir()
    return path


@pytest.fixture
def repo(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point the rotation defaults at a temporary checkout with the real schema shape."""
    root = tmp_path / "repo"
    (root / "src" / "nucleus_svc").mkdir(parents=True)
    (root / "src" / "nucleus_svc" / "services.json").write_text(
        json.dumps(SERVICES), encoding="utf-8"
    )
    (root / "src" / "nucleus_svc" / "services.schema.json").write_text(
        json.dumps(SCHEMA), encoding="utf-8"
    )
    monkeypatch.setattr(context, "repository_root", lambda: root)
    return root
