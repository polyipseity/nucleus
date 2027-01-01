"""Fixtures that keep every gc test away from a real deletion or a real store."""

from pathlib import Path

import pytest

from nucleus_gc import context, deletion
from tests.src.nucleus_gc.stub import Recorder

"""Public API of this test configuration module (empty)."""
__all__ = ()


@pytest.fixture(autouse=True)
def _clean_environment(
    monkeypatch: pytest.MonkeyPatch, restore_published_environment: None
) -> None:
    """Clear every variable the command reads so one test cannot seed another.

    The command also publishes ``NIX_CONFIG`` and the preference domains for the
    children it runs, which is harmless for the short-lived process but would
    hand them to the next test on the same xdist worker, so the restore runs too.
    """
    for name in (
        "NIX_CONFIG",
        "NIX_STORE_BIN",
        "NUCLEUS_GC_EXPIRY",
        "NUCLEUS_GC_GENERATIONS_KEEP",
        "NUCLEUS_GC_GIT_CACHE_GC",
        "NUCLEUS_GC_HM_EXPIRY",
        "NUCLEUS_GC_HM_GENERATIONS_KEEP",
        "NUCLEUS_GC_NIX_EXPIRY",
        "NUCLEUS_GC_SYSTEM_GENERATIONS_KEEP",
        "NUCLEUS_GC_USER_ONLY",
        "NUCLEUS_HOST",
        "NUCLEUS_LOG_DIR",
        "NUCLEUS_NIX_COLLECT_GARBAGE_BIN",
        "NUCLEUS_STORE_LOCK_DEADLINE",
        "NUCLEUS_STORE_LOCK_PROGRESS_INTERVAL",
        "NUCLEUS_SYSTEM_LOG_DIR",
        "NUCLEUS_USERNAME",
        "MANAGED_PREF_DOMAINS",
        "RIP_GRAVEYARD",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def removal(monkeypatch: pytest.MonkeyPatch) -> Recorder:
    """Replace the deletion transport with a recorder no test can regret."""
    recorder = Recorder()
    monkeypatch.setattr(deletion, "remove", recorder)
    monkeypatch.setattr(deletion, "remove_entries", recorder.remove_entries)
    return recorder


@pytest.fixture
def repo(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point the command at a temporary checkout that needs no git."""
    root = tmp_path / "repo"
    (root / "src" / "nucleus_svc").mkdir(parents=True)
    (root / "src" / "nucleus_svc" / "services.json").write_text(
        '{"$logging": {'
        '"MacBook": {"logDir": "~/logs", "systemLogDir": "/system/logs"}, '
        '"NixOS": {"logDir": "~/.local/share/nucleus/logs", '
        '"systemLogDir": "/var/lib/nucleus/logs"}}}'
    )
    (root / "scripts").mkdir()
    monkeypatch.setattr(context, "repository_root", lambda: root)
    return root


@pytest.fixture
def home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point the home and every platform cache root at the temporary directory.

    WHY ``USERPROFILE``: ``pathlib`` resolves ``~`` from ``HOME`` on POSIX but
    from ``USERPROFILE`` on Windows, so one without the other redirected nothing
    on the Windows runner and every step read the real profile. ``LOCALAPPDATA``
    is the Windows platform cache root the tool-cache step clears.
    """
    root = tmp_path / "home"
    root.mkdir()
    monkeypatch.setenv("HOME", str(root))
    monkeypatch.setenv("USERPROFILE", str(root))
    monkeypatch.setenv("LOCALAPPDATA", str(root))
    monkeypatch.setenv("XDG_CACHE_HOME", str(root / ".cache"))
    monkeypatch.delenv("CARGO_HOME", raising=False)
    monkeypatch.delenv("RUSTUP_HOME", raising=False)
    monkeypatch.delenv("BUN_INSTALL_CACHE_DIR", raising=False)
    monkeypatch.delenv("SCCACHE_DIR", raising=False)
    return root
