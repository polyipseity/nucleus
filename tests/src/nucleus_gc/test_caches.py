"""Tests for the tool, compiler, model, and journal cache cleanup."""

import shutil
from collections.abc import Mapping
from pathlib import Path

import pytest

from nucleus.core import process, stream
from nucleus.core.command import command_argv
from nucleus_gc import caches, context, deletion
from tests.src.nucleus_gc.stub import Recorder

"""Public API of this test module (empty)."""
__all__ = ()


def _completed(
    argv: tuple[str, ...], status: int = 0, stdout: str = ""
) -> process.Completed:
    """Return a finished child with the given argv, status, and stdout."""
    return process.Completed(argv=argv, returncode=status, stdout=stdout, stderr="")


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
    """The four tool caches are cleared, and nothing else."""
    monkeypatch.setattr(context, "is_darwin", lambda: True)
    seeded = (
        _touch(home / ".bun" / "install" / "cache" / "bun-entry"),
        _touch(home / "Library" / "Caches" / "cargo-binstall" / "cbi-entry"),
        _touch(home / ".rustup" / "tmp" / "rustup-entry"),
        _touch(home / "Library" / "Caches" / "uv" / "uv-entry"),
    )
    monkeypatch.setattr(caches.shutil, "which", lambda _name: "/bin/cargo-cache")
    monkeypatch.setattr(
        caches.stream, "run", lambda argv, **_options: _completed(tuple(argv))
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
    assert "cargo-cache unavailable, skipping cargo cache gc" in capsys.readouterr().out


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
        caches.stream, "run", lambda argv, **_options: _completed(tuple(argv), 2)
    )
    caches.tool_caches()
    assert "cargo-cache gc failed, continuing GC workflow" in capsys.readouterr().err


def test_clear_removes_many_entries_with_one_tool_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One cache directory clears all its entries through one transport child."""
    root = tmp_path / "cache"
    root.mkdir()
    for index in range(5):
        (root / f"entry-{index}").mkdir()
    calls: list[tuple[str, ...]] = []

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Record the call and delete every path after ``--``."""
        calls.append(tuple(argv))
        for word in argv[argv.index("--") + 1 :]:
            target = Path(word)
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink()
        return _completed(tuple(argv))

    monkeypatch.setattr(
        deletion.shutil,
        "which",
        lambda name: "/bin/safe-rm" if name == "safe-rm" else None,
    )
    monkeypatch.setattr(deletion.stream, "run", run)
    caches._clear(root, "bun install cache")
    assert len(calls) == 1
    assert not any(root.iterdir())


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
    assert "sccache unavailable, skipping sccache cache gc" in capsys.readouterr().err


def test_a_failed_sccache_clear_warns_like_its_sibling(
    home: Path,
    removal: Recorder,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A surviving sccache entry is a warning, the same level as the other clears."""
    removal.result = False
    cache = home / "Library" / "Caches" / "Mozilla.sccache"
    _touch(cache / "entry")
    monkeypatch.setattr(context, "is_darwin", lambda: True)
    monkeypatch.setattr(caches.shutil, "which", lambda _name: "/bin/sccache")
    monkeypatch.setattr(
        caches.stream, "run", lambda argv, **_options: _completed(tuple(argv))
    )
    caches.sccache()
    assert (
        f"gc: warning: failed to clear sccache cache at '{cache}'"
        in capsys.readouterr().err
    )


def test_sccache_clears_visible_entries_only(
    home: Path,
    removal: Recorder,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Only visible sccache entries are cleared; dot-prefixed entries stay in place."""
    monkeypatch.setattr(context, "is_darwin", lambda: True)
    cache = home / "Library" / "Caches" / "Mozilla.sccache"
    visible = _touch(cache / "entry")
    hidden = _touch(cache / ".keep")
    stopped: list[tuple[str, ...]] = []
    monkeypatch.setattr(caches.shutil, "which", lambda _name: "/bin/sccache")
    monkeypatch.setattr(
        caches.stream,
        "run",
        lambda argv, **_options: stopped.append(tuple(argv)) or _completed(tuple(argv)),
    )
    caches.sccache()
    assert stopped == [("sccache", "--stop-server")]
    assert removal.paths == [visible]
    assert hidden.exists()
    assert capsys.readouterr().out == "gc: sccache: clearing cache\n"


def test_journald_vacuums_only_on_linux_with_journalctl(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A Linux host with journalctl vacuums to the expiry without a skip line."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(caches.context, "is_darwin", lambda: False)
    monkeypatch.setattr(caches.context, "is_windows", lambda: False)
    monkeypatch.setattr(caches.shutil, "which", lambda _name: "/bin/journalctl")
    monkeypatch.setattr(
        caches.stream,
        "run",
        lambda argv, **_options: (
            calls.append(tuple(argv)) or _completed(tuple(argv), 1)
        ),
    )
    caches.journald("7d")
    assert calls == [("journalctl", "--vacuum-time=7d")]
    assert capsys.readouterr() == ("", "")


def test_macos_runs_no_linux_cleaners(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A host without a Linux journal skips journald without a warning line."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(caches.context, "is_darwin", lambda: True)
    monkeypatch.setattr(caches.context, "is_windows", lambda: False)
    monkeypatch.setattr(caches.shutil, "which", lambda _name: "/bin/journalctl")
    monkeypatch.setattr(
        caches.stream,
        "run",
        lambda argv, **_options: calls.append(tuple(argv)) or _completed(tuple(argv)),
    )
    assert caches.journald_available() is False
    caches.journald("7d")
    assert calls == []
    assert capsys.readouterr() == ("", "")


def test_journald_missing_on_linux_skips_silently(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A Linux host without journalctl skips without a warning line."""
    monkeypatch.setattr(caches.context, "is_darwin", lambda: False)
    monkeypatch.setattr(caches.context, "is_windows", lambda: False)
    monkeypatch.setattr(caches.shutil, "which", lambda _name: None)
    monkeypatch.setattr(
        caches.stream,
        "run",
        lambda *_a, **_k: pytest.fail("no journalctl call is expected"),
    )
    assert caches.journald_available() is False
    caches.journald("7d")
    assert capsys.readouterr() == ("", "")


def test_ollama_skips_are_reported(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A missing client is a skip with its own line."""
    monkeypatch.setattr(caches.shutil, "which", lambda _name: None)
    assert caches.ollama(tmp_path) == 0
    assert "ollama unavailable, skipping ollama model gc" in capsys.readouterr().out


def test_ollama_delegates_to_the_ai_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The manifest-driven sync owns which models go and labels its own lines."""
    monkeypatch.setattr(caches.shutil, "which", lambda name: f"/bin/{name}")
    recorded: list[tuple[str, ...]] = []
    labels: list[object] = []
    monkeypatch.setattr(
        caches.stream,
        "run",
        lambda argv, **options: (
            recorded.append(argv)
            or labels.append(options["label"])
            or _completed(argv, 6)
        ),
    )
    assert caches.ollama(tmp_path) == 6
    assert recorded == [command_argv(tmp_path / "src", "ai", "sync", "--gc-only")]
    assert labels == [""]


def test_the_sccache_directory_follows_the_windows_local_app_data(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The Windows cache lives under the local application data root."""
    monkeypatch.delenv("SCCACHE_DIR", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(caches.context, "is_darwin", lambda: False)
    monkeypatch.setattr(caches.context, "is_windows", lambda: True)
    assert caches._sccache_dir() == tmp_path / "Mozilla" / "sccache"


def test_an_unset_local_app_data_is_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A Windows host without the variable cannot guess where the cache lives."""
    monkeypatch.delenv("SCCACHE_DIR", raising=False)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setattr(caches.context, "is_darwin", lambda: False)
    monkeypatch.setattr(caches.context, "is_windows", lambda: True)
    with pytest.raises(caches.console.GcError, match="LOCALAPPDATA is unset"):
        caches._sccache_dir()


def test_scoop_reports_an_absent_install_without_running_anything(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """No shim means no cleanup, and the line says which."""
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr(caches.context, "is_windows", lambda: True)
    monkeypatch.setattr(
        caches.stream,
        "run",
        lambda *_a, **_k: pytest.fail("nothing should run without a shim"),
    )
    assert caches.scoop() == 0
    assert capsys.readouterr() == ("", "")


def test_scoop_runs_the_shim_cleanup_and_returns_its_status(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The shim directory joins PATH so the command resolves its own helpers."""
    shims = tmp_path / "scoop" / "shims"
    shims.mkdir(parents=True)
    (shims / "scoop.cmd").write_text("", encoding="utf-8")
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.setattr(caches.context, "is_windows", lambda: True)
    recorded: list[tuple[tuple[str, ...], Mapping[str, str]]] = []

    class _Completed:
        """Stand-in for a finished child that reports success."""

        returncode = 0

    def _run(
        argv: tuple[str, ...],
        *,
        env: Mapping[str, str],
        check: bool = False,
        **_options: object,
    ) -> _Completed:
        """Record the invocation and report the stand-in child."""
        assert check is False
        recorded.append((argv, env))
        return _Completed()

    monkeypatch.setattr(caches.stream, "run", _run)
    assert caches.scoop() == 0
    captured = capsys.readouterr()
    assert "gc: cleaning scoop cache...\n" in captured.out
    assert "gc: running" not in captured.out
    assert captured.err == ""
    assert recorded[0][0] == (str(shims / "scoop.cmd"), "cleanup", "*")
    assert recorded[0][1]["PATH"].startswith(str(shims))


def test_cargo_cache_prints_only_the_last_summary_block(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The tool prints its summary twice; GC reports the last block once."""
    (home / ".cargo").mkdir()
    report = (
        "Cargo cache '/tmp/cargo':\n\n"
        "Total:                                9  B\n"
        "  0 installed binaries:               9  B\n\n"
        "Cargo cache '/tmp/cargo':\n\n"
        "Total:                                0  B\n"
        "  0 installed binaries:               0  B\n"
    )
    monkeypatch.setattr(
        caches.shutil,
        "which",
        lambda name: "/bin/cargo-cache" if name == "cargo-cache" else None,
    )
    seen: list[tuple[tuple[str, ...], Mapping[str, object]]] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Answer the cargo cache run with the doubled report."""
        seen.append((tuple(argv), options))
        return _completed(tuple(argv), 0, report)

    monkeypatch.setattr(caches.stream, "run", run)
    caches.tool_caches()
    out = capsys.readouterr().out
    assert out.count("cargo cache:") == 1
    assert "gc: cargo cache: 0 B" in out
    argv, options = seen[0]
    assert argv == ("cargo-cache", "-r", "all")
    assert options["display"] is stream.Display.HIDDEN
    assert options["reason"] is stream.HiddenReason.PROTOCOL


def test_cargo_cache_missing_summary_warns(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A successful tool run without a cache total is reported, not invented."""
    (home / ".cargo").mkdir()
    monkeypatch.setattr(
        caches.shutil,
        "which",
        lambda name: "/bin/cargo-cache" if name == "cargo-cache" else None,
    )
    monkeypatch.setattr(
        caches.stream,
        "run",
        lambda argv, **_options: _completed(tuple(argv), 0, "unexpected\n"),
    )
    caches.tool_caches()
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "cargo-cache reported no cache summary" in captured.err
