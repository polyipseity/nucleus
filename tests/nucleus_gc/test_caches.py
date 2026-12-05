"""Tests for the tool, compiler, model, and journal cache cleanup."""

from pathlib import Path

import pytest

from nucleus.core import process
from nucleus_gc import caches, context
from tests.nucleus_gc.stub import Recorder

"""Public API of this test module (empty)."""
__all__ = ()


def _completed(argv: tuple[str, ...], status: int = 0) -> process.Completed:
    """Return a finished child with the given argv and status."""
    return process.Completed(argv=argv, returncode=status, stdout="", stderr="")


def _touch(path: Path) -> Path:
    """Create ``path`` as a file inside an existing parent directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("")
    return path


def test_tool_caches_clear_every_present_directory(
    home: Path,
    removal: Recorder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The four caches the shell cleared are cleared, and nothing else."""
    monkeypatch.setattr(context, "is_darwin", lambda: True)
    seeded = (
        _touch(home / ".bun" / "install" / "cache" / "bun-entry"),
        _touch(home / "Library" / "Caches" / "cargo-binstall" / "cbi-entry"),
        _touch(home / ".rustup" / "tmp" / "rustup-entry"),
        _touch(home / "Library" / "Caches" / "uv" / "uv-entry"),
    )
    monkeypatch.setattr(caches.shutil, "which", lambda _name: "/bin/cargo-cache")
    monkeypatch.setattr(
        caches.process, "run", lambda argv, **_options: _completed(tuple(argv))
    )
    caches.tool_caches()
    assert removal.paths == list(seeded)


def test_missing_directories_are_skipped(
    home: Path, removal: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cache directory that never existed produces no work."""
    monkeypatch.setattr(context, "is_darwin", lambda: True)
    monkeypatch.setattr(caches.shutil, "which", lambda _name: None)
    caches.tool_caches()
    assert removal.calls == []


def test_cargo_cache_unavailable_is_reported(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing ``cargo-cache`` is a skip with a line."""
    monkeypatch.setattr(caches.shutil, "which", lambda _name: None)
    caches.tool_caches()
    assert "cargo-cache unavailable; skipping cargo cache gc" in capsys.readouterr().out


def test_cargo_cache_directory_missing_is_reported(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A cargo home that is not a directory is a skip with the path."""
    monkeypatch.setattr(caches.shutil, "which", lambda _name: "/bin/cargo-cache")
    caches.tool_caches()
    assert (
        f"cargo cache directory '{home / '.cargo'}' is missing"
        in capsys.readouterr().out
    )


def test_cargo_cache_failure_warns_and_continues(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failing ``cargo-cache`` warns without failing the run."""
    (home / ".cargo").mkdir()
    monkeypatch.setattr(caches.shutil, "which", lambda _name: "/bin/cargo-cache")
    monkeypatch.setattr(
        caches.process, "run", lambda argv, **_options: _completed(tuple(argv), 2)
    )
    caches.tool_caches()
    assert "cargo-cache gc failed; continuing GC workflow" in capsys.readouterr().err


def test_failed_removal_warns_with_the_label(
    home: Path,
    removal: Recorder,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A surviving entry names its cache and directory."""
    removal.result = False
    _touch(home / ".bun" / "install" / "cache" / "bun-entry")
    monkeypatch.setattr(caches.shutil, "which", lambda _name: None)
    caches.tool_caches()
    assert (
        f"gc: warning: failed to gc bun install cache at '{home / '.bun' / 'install' / 'cache'}'"
        in capsys.readouterr().err
    )


def test_sccache_missing_warns(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A host without sccache skips with a warning."""
    monkeypatch.setattr(caches.shutil, "which", lambda _name: None)
    caches.sccache()
    assert "sccache unavailable; skipping sccache cache gc" in capsys.readouterr().err


def test_sccache_clears_visible_entries_only(
    home: Path,
    removal: Recorder,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The shell's ``*`` glob left dot-prefixed entries in place."""
    monkeypatch.setattr(context, "is_darwin", lambda: True)
    cache = home / "Library" / "Caches" / "Mozilla.sccache"
    visible = _touch(cache / "entry")
    hidden = _touch(cache / ".keep")
    stopped: list[tuple[str, ...]] = []
    monkeypatch.setattr(caches.shutil, "which", lambda _name: "/bin/sccache")
    monkeypatch.setattr(
        caches.process,
        "run",
        lambda argv, **_options: stopped.append(tuple(argv)) or _completed(tuple(argv)),
    )
    caches.sccache()
    assert stopped == [("sccache", "--stop-server")]
    assert removal.paths == [visible]
    assert hidden.exists()
    assert capsys.readouterr().out == "gc: sccache: clearing cache\n"


@pytest.mark.parametrize(
    ("present", "message"), ((False, "journalctl unavailable"), (True, None))
)
def test_journald_is_best_effort(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    present: bool,
    message: str | None,
) -> None:
    """A missing journal is a skip; a present one is vacuumed to the expiry."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        caches.shutil, "which", lambda _name: "/bin/journalctl" if present else None
    )
    monkeypatch.setattr(
        caches.process,
        "run",
        lambda argv, **_options: (
            calls.append(tuple(argv)) or _completed(tuple(argv), 1)
        ),
    )
    caches.journald("7d")
    if message is None:
        assert calls == [("journalctl", "--vacuum-time=7d")]
    else:
        assert calls == []
        assert message in capsys.readouterr().out


@pytest.mark.parametrize(
    ("ollama", "jq", "message"),
    (
        (False, True, "ollama unavailable; skipping ollama model gc"),
        (True, False, "jq unavailable; skipping ollama model gc"),
    ),
)
def test_ollama_skips_are_reported(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    ollama: bool,
    jq: bool,
    message: str,
) -> None:
    """A missing prerequisite is a skip with its own line."""
    monkeypatch.setattr(
        caches.shutil,
        "which",
        lambda name: (
            f"/bin/{name}"
            if (name == "ollama" and ollama) or (name == "jq" and jq)
            else None
        ),
    )
    assert caches.ollama(tmp_path) == 0
    assert message in capsys.readouterr().out


def test_ollama_delegates_to_the_ai_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The manifest-driven sync owns which models go."""
    monkeypatch.setattr(caches.shutil, "which", lambda name: f"/bin/{name}")
    recorded: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        caches.runner, "forward", lambda argv: recorded.append(argv) or 6
    )
    assert caches.ollama(tmp_path) == 6
    assert recorded == [(str(tmp_path / "scripts" / "ai.sh"), "sync", "--gc-only")]
