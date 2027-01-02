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
    assert caches.tool_caches() == 0
    assert removal.paths == list(seeded)


def test_missing_directories_are_skipped(
    home: Path, removal: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cache directory that never existed produces no work."""
    monkeypatch.setattr(context, "is_darwin", lambda: True)
    monkeypatch.setattr(caches.shutil, "which", lambda _name: None)
    assert caches.tool_caches() == 0
    assert removal.calls == []


def test_cargo_cache_unavailable_is_reported(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing ``cargo-cache`` reports a no-op without skip wording."""
    monkeypatch.setattr(caches.shutil, "which", lambda _name: None)
    assert caches.tool_caches() == 0
    out = capsys.readouterr().out
    assert "cargo-cache unavailable, cargo cache gc is a no-op" in out
    assert "skipping" not in out


def test_cargo_cache_directory_missing_is_reported(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A cargo home that is not a directory reports a no-op with the path."""
    monkeypatch.setattr(caches.shutil, "which", lambda _name: "/bin/cargo-cache")
    assert caches.tool_caches() == 0
    out = capsys.readouterr().out
    assert (
        f"cargo cache directory '{home / '.cargo'}' is missing, "
        "cargo cache gc is a no-op" in out
    )
    assert "skipping" not in out


def test_cargo_cache_failure_returns_failure(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failing ``cargo-cache`` reports an error and returns failure."""
    (home / ".cargo").mkdir()
    monkeypatch.setattr(caches.shutil, "which", lambda _name: "/bin/cargo-cache")
    monkeypatch.setattr(
        caches.stream, "run", lambda argv, **_options: _completed(tuple(argv), 2)
    )
    assert caches.tool_caches() == 1
    captured = capsys.readouterr()
    assert "GC: error: cargo-cache gc exited 2" in captured.err
    assert "warning:" not in captured.err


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
    assert caches._clear(root, "bun install cache") == 0
    assert len(calls) == 1
    assert not any(root.iterdir())


def test_clear_removes_dotfiles_like_siblings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One rule clears a dot-prefixed cache entry with its siblings."""
    root = tmp_path / "cache"
    root.mkdir()
    hidden = _touch(root / ".keep")
    visible = _touch(root / "entry")
    calls: list[tuple[str, ...]] = []

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Record the call and remove every named file."""
        calls.append(tuple(argv))
        for word in argv[argv.index("--") + 1 :]:
            Path(word).unlink()
        return _completed(tuple(argv))

    monkeypatch.setattr(
        deletion.shutil,
        "which",
        lambda name: "/bin/safe-rm" if name == "safe-rm" else None,
    )
    monkeypatch.setattr(deletion.stream, "run", run)
    assert caches._clear(root, "bun install cache") == 0
    assert set(calls[0][calls[0].index("--") + 1 :]) == {str(hidden), str(visible)}
    assert not hidden.exists()
    assert not visible.exists()


def test_clear_ignores_ds_store_and_removes_real_entries_in_one_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Finder metadata is left out of the one bulk call and is not a failure."""
    root = tmp_path / "cache"
    root.mkdir()
    metadata = _touch(root / ".DS_Store")
    first = _touch(root / "entry-a")
    second = _touch(root / "entry-b")
    calls: list[tuple[str, ...]] = []

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Record the call and remove every named file."""
        calls.append(tuple(argv))
        for word in argv[argv.index("--") + 1 :]:
            Path(word).unlink()
        return _completed(tuple(argv))

    monkeypatch.setattr(
        deletion.shutil,
        "which",
        lambda name: "/bin/safe-rm" if name == "safe-rm" else None,
    )
    monkeypatch.setattr(deletion.stream, "run", run)
    assert caches._clear(root, "bun install cache") == 0
    assert len(calls) == 1
    assert set(calls[0][calls[0].index("--") + 1 :]) == {str(first), str(second)}
    assert metadata.exists()
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_clear_with_only_ds_store_runs_no_transport(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cache holding only metadata runs no deletion transport call."""
    root = tmp_path / "cache"
    root.mkdir()
    metadata = _touch(root / ".DS_Store")
    monkeypatch.setattr(
        deletion.stream,
        "run",
        lambda *_args, **_options: pytest.fail("no transport call is expected"),
    )
    assert caches._clear(root, "bun install cache") == 0
    assert metadata.exists()


def test_failed_removal_warns_with_the_label(
    home: Path,
    removal: Recorder,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A surviving entry reports its cache label and path once, ignoring metadata."""
    removal.result = False
    cache = home / ".bun" / "install" / "cache"
    metadata = _touch(cache / ".DS_Store")
    entry = _touch(cache / "bun-entry")
    monkeypatch.setattr(caches.shutil, "which", lambda _name: None)
    assert caches.tool_caches() == 1
    captured = capsys.readouterr()
    err = captured.err
    assert err == (
        f"GC: error: failed to clear bun install cache at '{cache}', "
        "1 of 1 entries not confirmed removed, remaining: bun-entry\n"
    )
    assert "bun install cache" not in captured.out
    assert err.count("bun install cache") == 1
    assert err.count(str(cache)) == 1
    assert ".DS_Store" not in err
    assert "warning:" not in err
    assert removal.paths == [entry]
    assert metadata.exists()


def test_sccache_missing_reports_a_no_op(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A host without sccache reports a no-op without skip wording."""
    monkeypatch.setattr(caches.shutil, "which", lambda _name: None)
    assert caches.sccache() == 0
    captured = capsys.readouterr()
    assert "sccache unavailable, sccache cache gc is a no-op" in captured.out
    assert "skipping" not in captured.out + captured.err


def test_a_failed_sccache_clear_reports_an_error(
    home: Path,
    removal: Recorder,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A surviving sccache entry reports its label and path once, ignoring metadata."""
    removal.result = False
    cache = home / "Library" / "Caches" / "Mozilla.sccache"
    metadata = _touch(cache / ".DS_Store")
    entry = _touch(cache / "entry")
    monkeypatch.setattr(context, "is_darwin", lambda: True)
    monkeypatch.setattr(caches.shutil, "which", lambda _name: "/bin/sccache")
    monkeypatch.setattr(
        caches.stream, "run", lambda argv, **_options: _completed(tuple(argv))
    )
    assert caches.sccache() == 1
    captured = capsys.readouterr()
    err = captured.err
    assert err == (
        f"GC: error: failed to clear sccache cache at '{cache}', "
        "1 of 1 entries not confirmed removed, remaining: entry\n"
    )
    assert err.count("sccache cache") == 1
    assert err.count(str(cache)) == 1
    assert ".DS_Store" not in err
    assert "warning:" not in err
    assert removal.paths == [entry]
    assert metadata.exists()


def test_sccache_clears_every_entry_including_dotfiles(
    home: Path,
    removal: Recorder,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Dot-prefixed sccache entries clear with their siblings, except Finder metadata."""
    monkeypatch.setattr(context, "is_darwin", lambda: True)
    cache = home / "Library" / "Caches" / "Mozilla.sccache"
    visible = _touch(cache / "entry")
    hidden = _touch(cache / ".keep")
    metadata = _touch(cache / ".DS_Store")
    stopped: list[tuple[tuple[str, ...], Mapping[str, object]]] = []
    monkeypatch.setattr(caches.shutil, "which", lambda _name: "/bin/sccache")

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the hidden stop and answer success."""
        stopped.append((tuple(argv), options))
        return _completed(tuple(argv))

    monkeypatch.setattr(caches.stream, "run", run)
    assert caches.sccache() == 0
    assert stopped[0][0] == ("sccache", "--stop-server")
    assert stopped[0][1]["display"] is stream.Display.HIDDEN
    assert stopped[0][1]["reason"] is stream.HiddenReason.PROTOCOL
    assert set(removal.paths) == {visible, hidden}
    assert metadata.exists()
    assert capsys.readouterr().out == "GC: sccache: clearing cache\n"


@pytest.mark.parametrize("status", (1, 2))
def test_sccache_stop_server_without_a_server_is_success(
    home: Path,
    removal: Recorder,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    status: int,
) -> None:
    """Any nonzero stop status with the upstream no-server stderr means stopped."""
    cache = home / "cache"
    entry = _touch(cache / "entry")
    monkeypatch.setenv("SCCACHE_DIR", str(cache))
    monkeypatch.setattr(caches.shutil, "which", lambda _name: "/bin/sccache")
    stopped = process.Completed(
        ("sccache", "--stop-server"),
        status,
        "Stopping sccache server...\n",
        "sccache: error: couldn't connect to server\n"
        "sccache: caused by: No such file or directory (os error 2)\n",
    )
    seen: list[tuple[tuple[str, ...], Mapping[str, object]]] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Answer the stop with the measured no-server result."""
        seen.append((tuple(argv), options))
        return stopped

    monkeypatch.setattr(caches.stream, "run", run)
    assert caches.sccache() == 0
    captured = capsys.readouterr()
    assert "sccache: error:" not in captured.out + captured.err
    assert seen[0][1]["display"] is stream.Display.HIDDEN
    assert seen[0][1]["reason"] is stream.HiddenReason.PROTOCOL
    assert removal.paths == [entry]


def test_sccache_stop_server_unexpected_status_fails(
    home: Path,
    removal: Recorder,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Any other nonzero stop status fails before the cache is touched."""
    cache = home / "cache"
    _touch(cache / "entry")
    monkeypatch.setenv("SCCACHE_DIR", str(cache))
    monkeypatch.setattr(caches.shutil, "which", lambda _name: "/bin/sccache")
    stopped = process.Completed(
        ("sccache", "--stop-server"), 1, "", "permission denied\n"
    )
    monkeypatch.setattr(caches.stream, "run", lambda _argv, **_options: stopped)
    assert caches.sccache() == 1
    captured = capsys.readouterr()
    assert (
        "GC: error: sccache --stop-server exited 1, permission denied" in captured.err
    )
    assert removal.calls == []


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
    assert caches.journald("7d") == 1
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
    assert caches.journald("7d") == 0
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
    assert caches.journald("7d") == 0
    assert capsys.readouterr() == ("", "")


def test_ollama_missing_reports_a_no_op(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A missing client reports a no-op with its own line."""
    monkeypatch.setattr(caches.shutil, "which", lambda _name: None)
    assert caches.ollama(tmp_path) == 0
    out = capsys.readouterr().out
    assert "ollama unavailable, ollama model gc is a no-op" in out
    assert "skipping" not in out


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


def test_unset_local_app_data_fails_sccache_without_aborting(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The sccache step reports the missing root and returns failure."""
    monkeypatch.delenv("SCCACHE_DIR", raising=False)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setattr(caches.context, "is_darwin", lambda: False)
    monkeypatch.setattr(caches.context, "is_windows", lambda: True)
    monkeypatch.setattr(caches.shutil, "which", lambda _name: "/bin/sccache")
    monkeypatch.setattr(
        caches.stream, "run", lambda argv, **_options: _completed(tuple(argv))
    )
    assert caches.sccache() == 1
    assert (
        "GC: error: LOCALAPPDATA is unset, cannot locate the sccache cache"
        in capsys.readouterr().err
    )


def test_windows_unset_local_app_data_fails_tool_caches(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The tool cache step reports the missing platform root instead of aborting."""
    del home
    monkeypatch.setattr(caches.context, "is_darwin", lambda: False)
    monkeypatch.setattr(caches.context, "is_windows", lambda: True)
    monkeypatch.setattr(caches.shutil, "which", lambda _name: None)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    assert caches.tool_caches() == 1
    assert (
        "GC: error: LOCALAPPDATA is unset, cannot locate the platform cache root"
        in capsys.readouterr().err
    )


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
    assert "GC: cleaning scoop cache...\n" in captured.out
    assert "GC: running" not in captured.out
    assert captured.err == ""
    assert recorded[0][0] == (str(shims / "scoop.cmd"), "cleanup", "*")
    assert recorded[0][1]["PATH"].startswith(str(shims))


def test_scoop_cleanup_nonzero_returns_its_status(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A failing scoop cleanup returns its child status."""
    shims = tmp_path / "scoop" / "shims"
    shims.mkdir(parents=True)
    (shims / "scoop.cmd").write_text("", encoding="utf-8")
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr(caches.context, "is_windows", lambda: True)
    monkeypatch.setattr(
        caches.stream, "run", lambda argv, **_options: _completed(tuple(argv), 9)
    )
    assert caches.scoop() == 9


def test_scoop_unset_userprofile_returns_failure(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A Windows host without USERPROFILE fails the step instead of aborting."""
    monkeypatch.setattr(caches.context, "is_windows", lambda: True)
    monkeypatch.delenv("USERPROFILE", raising=False)
    assert caches.scoop() == 1
    assert (
        "GC: error: USERPROFILE is unset, cannot locate the Scoop shims"
        in capsys.readouterr().err
    )


def test_cargo_cache_prints_only_the_last_summary_block(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The tool prints its summary twice; GC reports the last block once with a verb."""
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
    assert caches.tool_caches() == 0
    out = capsys.readouterr().out
    assert out.count("cargo cache") == 1
    assert "GC: cargo cache cleared, 0 B remains" in out
    assert "cargo cache:" not in out
    argv, options = seen[0]
    assert argv == ("cargo-cache", "-r", "all")
    assert options["display"] is stream.Display.HIDDEN
    assert options["reason"] is stream.HiddenReason.PROTOCOL


def test_cargo_cache_missing_summary_is_a_failure(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A successful tool run without a cache total is reported as a failure."""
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
    assert caches.tool_caches() == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "GC: error: cargo-cache reported no cache summary" in captured.err
