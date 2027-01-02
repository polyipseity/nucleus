"""Streaming, live output, and status reporting for GC commands."""

import importlib.util
import io
import shutil
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from nucleus.core import process, stream
from nucleus.core.platform_ import Host
from nucleus.core.progress import Progress
from nucleus_gc import caches, context, deletion, nixgc, options, steps

"""Public API of this test module (empty)."""
__all__ = ()

"""The unpatched runner used by spy helpers to launch real child processes."""
_REAL_RUN = stream.run

"""Every capability flag off, the base for a step-selecting test."""
_DISABLED = options.Options(
    tool_cache_gc=False,
    git_cache_gc=False,
    hm_gc=False,
    system_gc=False,
    nix_artifacts_gc=False,
    nix_gc=False,
    duperemove_gc=False,
    ollama_gc=False,
    sccache_gc=False,
    wallpaper_gc=False,
    vm_gc=False,
    scoop_gc=False,
    log_gc=False,
    journald_gc=False,
)


def _only(**overrides: bool) -> options.Options:
    """Return options with every capability flag off except ``overrides``."""
    return replace(_DISABLED, **overrides)


def _child(marker: str, gate: Path, exit_code: int) -> tuple[str, ...]:
    """Build a child command that prints a marker and waits for a gate."""
    script = (
        "import pathlib, sys, time\n"
        f"print({marker!r}, flush=True)\n"
        f"while not pathlib.Path({str(gate)!r}).exists():\n"
        "    time.sleep(0.01)\n"
        f"raise SystemExit({exit_code})\n"
    )
    return (sys.executable, "-u", "-c", script)


def _spy(
    monkeypatch: pytest.MonkeyPatch,
    gate: Path,
    marker: str,
    exit_code: int = 0,
) -> tuple[list[tuple[tuple[str, ...], dict[str, Any]]], list[process.Completed]]:
    """Replace the stream runner with a real gated child and record options."""
    seen: list[tuple[tuple[str, ...], dict[str, Any]]] = []
    completed: list[process.Completed] = []

    def run(argv: tuple[str, ...], **options: Any) -> process.Completed:
        """Record the original argv, then launch the marker child instead."""
        seen.append((tuple(argv), options))
        result = _REAL_RUN(_child(marker, gate, exit_code), **options)
        completed.append(result)
        return result

    monkeypatch.setattr(stream, "run", run)
    return seen, completed


def _buffers(monkeypatch: pytest.MonkeyPatch) -> tuple[io.StringIO, io.StringIO]:
    """Replace the process streams with buffers the test can inspect."""
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out_buf)
    monkeypatch.setattr(sys, "stderr", err_buf)
    return out_buf, err_buf


def _run_gated(
    call: Callable[[], Any],
    gate: Path,
    marker: str,
    out_buf: io.StringIO,
    err_buf: io.StringIO,
) -> object:
    """Run ``call`` while asserting the marker appears before the child exits."""
    outcome: list[object] = []
    errors_seen: list[BaseException] = []

    def target() -> None:
        """Invoke the command and retain its result or exception."""
        try:
            outcome.append(call())
        except BaseException as error:  # noqa: BLE001 -- re-raised after the join
            errors_seen.append(error)

    thread = threading.Thread(target=target)
    thread.start()
    deadline = time.monotonic() + 5.0
    try:
        while marker not in out_buf.getvalue() + err_buf.getvalue():
            assert thread.is_alive(), "child exited before its marker was displayed"
            assert time.monotonic() < deadline, "marker was never displayed"
            time.sleep(0.01)
    finally:
        gate.write_text("go", encoding="utf-8")
    thread.join(timeout=5.0)
    assert not thread.is_alive(), "command blocked after releasing the child"
    assert not errors_seen, errors_seen
    return outcome[0]


def _btrfs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[Path, Path]:
    """Pin a btrfs store with a duperemove binary and a hashfile."""
    store_dir = tmp_path / "store"
    store_dir.mkdir()
    hashfile = tmp_path / "hashfile"
    monkeypatch.setattr(nixgc, "current_host", lambda: Host.LINUX)
    monkeypatch.setattr(nixgc, "_STORE", store_dir)
    monkeypatch.setattr(nixgc, "_HASHFILE", hashfile)
    monkeypatch.setattr(nixgc, "_filesystem", lambda _path: "btrfs")
    monkeypatch.setattr(shutil, "which", lambda name: "/bin/" + name)
    monkeypatch.setattr(process, "executable", lambda name: "/bin/" + name)
    return store_dir, hashfile


def test_duperemove_uses_live_runner_and_preserves_status(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A nonzero duperemove exit status survives as its own result code."""
    _store_dir, hashfile = _btrfs(monkeypatch, tmp_path)
    gate = tmp_path / "gate"
    out_buf, err_buf = _buffers(monkeypatch)
    seen, completed = _spy(monkeypatch, gate, "duperemove-marker", exit_code=7)
    assert (
        _run_gated(
            lambda: nixgc.duperemove(dry_run=False),
            gate,
            "duperemove-marker",
            out_buf,
            err_buf,
        )
        == 7
    )
    assert seen[0][0][:2] == ("/bin/duperemove", "-dr")
    assert seen[0][1]["display"] is stream.Display.LIVE
    assert seen[0][1]["label"] == nixgc._DUPEREMOVE_LABEL
    assert f"--hashfile={hashfile}" in seen[0][0]
    assert "duperemove-marker" in completed[0].stdout


def test_gc_expire_generations_streams(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Generation expiration streams both its selectors and its deletion."""
    profile = tmp_path / "profile"
    profile.write_text("", encoding="utf-8")
    monkeypatch.setattr(shutil, "which", lambda name: "/bin/" + name)
    gate = tmp_path / "gate"
    out_buf, err_buf = _buffers(monkeypatch)
    seen, completed = _spy(monkeypatch, gate, "generation-marker", exit_code=0)
    assert (
        _run_gated(
            lambda: nixgc.expire_generations(profile, "2", "7d", dry_run=False),
            gate,
            "generation-marker",
            out_buf,
            err_buf,
        )
        == 0
    )
    assert len(seen) == 2
    assert [options["display"] for _argv, options in seen] == [
        stream.Display.LIVE,
        stream.Display.LIVE,
    ]
    assert {options["label"] for _argv, options in seen} == {"generations"}
    assert "generation-marker" in completed[0].stdout
    assert nixgc._DUPEREMOVE_LABEL == "duperemove"


def test_gc_deletion_streams_large_removal(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A recursive removal reaches the live stream engine with safe-rm argv."""
    target = tmp_path / "target"
    target.mkdir()
    monkeypatch.setattr(deletion.shutil, "which", lambda name: "/bin/" + name)
    gate = tmp_path / "gate"
    out_buf, err_buf = _buffers(monkeypatch)
    seen, completed = _spy(monkeypatch, gate, "deletion-marker", exit_code=0)
    assert (
        _run_gated(
            lambda: deletion.remove(target, recursive=True),
            gate,
            "deletion-marker",
            out_buf,
            err_buf,
        )
        is True
    )
    argv, options = seen[0]
    assert argv[:3] == ("/bin/safe-rm", "-r", "-f")
    assert argv[-1] == str(target)
    assert options["display"] is stream.Display.LIVE
    assert options["label"] == "GC"
    assert options["check"] is False
    assert "deletion-marker" in completed[0].stdout


def test_gc_cache_and_generation_commands_stream(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Cache cleanups and probes stream live output through the gc label."""
    out_buf, err_buf = _buffers(monkeypatch)
    gate = tmp_path / "gate"
    seen, completed = _spy(monkeypatch, gate, "journal-marker", exit_code=0)
    monkeypatch.setattr(shutil, "which", lambda name: "/bin/" + name)
    monkeypatch.setattr(context, "is_darwin", lambda: False)
    monkeypatch.setattr(context, "is_windows", lambda: False)
    assert (
        _run_gated(
            lambda: caches.journald("7d"), gate, "journal-marker", out_buf, err_buf
        )
        == 0
    )
    assert seen[0][0] == ("journalctl", "--vacuum-time=7d")
    assert seen[0][1]["display"] is stream.Display.LIVE
    assert seen[0][1]["label"] == "GC"
    assert "journal-marker" in completed[0].stdout

    # Cache cleanups must keep their status instead of collapsing it to zero.
    monkeypatch.setattr(
        caches.stream,
        "run",
        lambda argv, **options: (
            seen.append((tuple(argv), options)) or process.Completed(argv, 6, "", "")
        ),
    )
    monkeypatch.setattr(caches.deletion, "remove", lambda *_a, **_k: True)
    root = tmp_path / "home"
    (root / ".cargo").mkdir(parents=True)
    monkeypatch.setattr(caches.Path, "home", lambda: root)
    assert caches.tool_caches()
    assert seen[1][0] == ("cargo-cache", "-r", "all")
    assert seen[1][1]["label"] == "GC"
    assert "cargo-cache gc exited 6" in err_buf.getvalue()


def test_gc_context_probes_stay_hidden(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A login probe reads through the hidden runner with clean machine stdout."""
    out_buf, _err_buf = _buffers(monkeypatch)
    captured: list[dict[str, Any]] = []

    def run(argv: tuple[str, ...], **options: Any) -> process.Completed:
        """Answer the id probe and record how it was called."""
        captured.append(options)
        assert argv == ("id", "-un")
        return process.Completed(argv, 0, "configured-user\n", "")

    monkeypatch.setattr(stream, "run", run)
    monkeypatch.delenv("USER", raising=False)
    monkeypatch.delenv("USERNAME", raising=False)
    assert context.login_name() == "configured-user"
    assert captured[0]["display"] is stream.Display.HIDDEN
    assert captured[0]["reason"] is stream.HiddenReason.PROTOCOL
    assert captured[0]["label"] == "GC"
    assert "out" not in captured[0]
    assert "err" not in captured[0]
    assert out_buf.getvalue() == ""


def test_nixgc_runner_module_is_deleted() -> None:
    """The standalone GC runner module no longer exists."""
    assert importlib.util.find_spec("nucleus_gc.runner") is None
    assert Path(nixgc.__file__).with_name("runner.py").exists() is False


def test_a_pipeline_child_streams_under_the_step_display_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A visible pipeline child carries the running step's display name."""
    seen: list[dict[str, Any]] = []
    monkeypatch.setattr(context, "is_root", lambda: False)
    monkeypatch.setattr(
        stream,
        "run",
        lambda argv, **opts: (
            seen.append(dict(opts))
            or process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")
        ),
    )
    assert steps.run_steps(tmp_path, _only(nix_gc=True)) == ()
    assert seen[0]["label"] == "store GC"
    assert isinstance(seen[0]["progress"], Progress)
    assert isinstance(seen[0]["report"], stream.Report)


def test_a_nested_nucleus_child_keeps_an_empty_label(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A nested nucleus child keeps label empty but still shares the progress row."""
    seen: list[dict[str, Any]] = []
    monkeypatch.setattr(context, "is_root", lambda: False)
    monkeypatch.setattr(caches.shutil, "which", lambda _name: "/bin/ollama")
    monkeypatch.setattr(
        stream,
        "run",
        lambda argv, **opts: (
            seen.append(dict(opts))
            or process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")
        ),
    )
    assert steps.run_steps(tmp_path, _only(ollama_gc=True)) == ()
    assert seen[0]["label"] == ""
    assert isinstance(seen[0]["progress"], Progress)
