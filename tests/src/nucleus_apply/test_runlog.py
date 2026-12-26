"""Tests for the apply run log, its console tee, and its single-copy log."""

import io
import sys
import time
from pathlib import Path
from threading import Thread
from typing import override

import pytest

from nucleus.core import stream
from nucleus_apply import runlog

"""Public API of this test module (empty)."""
__all__ = ()


def _log_for(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the run-log root at a temporary directory."""
    logs = tmp_path / "logs"
    monkeypatch.setattr(runlog.env, "log_dir", lambda root: logs)
    return logs


def test_the_tee_mirrors_console_writes_and_restores_streams(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every console write lands in the log once, and exit restores the streams."""
    logs = _log_for(tmp_path, monkeypatch)
    original_out, original_err = sys.stdout, sys.stderr
    with runlog.RunLog.create(tmp_path) as log:
        assert sys.stdout is not original_out
        sys.stdout.write("out line\n")
        sys.stderr.write("err line\n")
        sys.stdout.flush()
        sys.stderr.flush()
        content = log.path.read_text(encoding="utf-8")
    assert sys.stdout is original_out
    assert sys.stderr is original_err
    assert content == "out line\nerr line\n"
    assert log.path.parent == logs
    assert log.path.name.startswith("apply-")


def test_console_only_lines_bypass_the_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A console-only tail is written to the terminal and not appended to the log."""
    _log_for(tmp_path, monkeypatch)
    with runlog.RunLog.create(tmp_path) as log:
        sys.stdout.write("logged\n")
        log.console_only("tail only\n", stderr=True)
        sys.stdout.flush()
        sys.stderr.flush()
        assert log.path.read_text(encoding="utf-8") == "logged\n"


def test_writes_are_flushed_incrementally(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The completed prefix is on disk before the run log exits."""
    _log_for(tmp_path, monkeypatch)
    with runlog.RunLog.create(tmp_path) as log:
        sys.stdout.write("prefix\n")
        assert log.path.read_text(encoding="utf-8") == "prefix\n"


def test_suppressed_child_output_reaches_the_log_exactly_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A hidden stage writes its child line through Report once, never through the tee."""
    _log_for(tmp_path, monkeypatch)
    with runlog.RunLog.create(tmp_path) as log:
        report = stream.Report(frozenset(), log.path)
        stream.run(
            (sys.executable, "-c", "print('hidden-child')"),
            display=stream.Display.LIVE,
            label="apply",
            report=report,
            stage="preflight",
            check=False,
        )
    content = log.path.read_text(encoding="utf-8")
    assert content.count("apply: hidden-child") == 1


def test_shown_child_output_reaches_the_log_exactly_once_through_the_tee(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A selected stage streams live and the console tee mirrors it once."""
    _log_for(tmp_path, monkeypatch)
    sink = _Sink()
    monkeypatch.setattr(sys, "stdout", sink)
    monkeypatch.setattr(sys, "stderr", sink)
    with runlog.RunLog.create(tmp_path) as log:
        report = stream.Report(frozenset({"preflight"}), log.path)
        stream.run(
            (sys.executable, "-c", "print('shown-child')"),
            display=stream.Display.LIVE,
            label="apply",
            report=report,
            stage="preflight",
            check=False,
        )
    assert sink.getvalue().count("apply: shown-child") == 1
    assert log.path.read_text(encoding="utf-8").count("apply: shown-child") == 1


def test_a_running_child_line_is_flushed_to_the_log_before_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A line written by a still-running child is readable in the log immediately."""
    _log_for(tmp_path, monkeypatch)
    release = tmp_path / "release"
    code = (
        "import pathlib, sys, time\n"
        "print('early-line', flush=True)\n"
        f"deadline = time.monotonic() + 5\n"
        f"while not pathlib.Path({str(release)!r}).exists() "
        "and time.monotonic() < deadline:\n"
        "    time.sleep(0.01)\n"
    )
    with runlog.RunLog.create(tmp_path) as log:
        report = stream.Report(frozenset({"preflight"}), log.path)
        thread = Thread(
            target=lambda: stream.run(
                (sys.executable, "-c", code),
                display=stream.Display.LIVE,
                label="apply",
                report=report,
                stage="preflight",
                check=False,
            )
        )
        thread.start()
        deadline = time.monotonic() + 5
        seen = False
        while time.monotonic() < deadline:
            if "apply: early-line" in log.path.read_text(encoding="utf-8"):
                seen = True
                break
            time.sleep(0.02)
        release.write_text("go", encoding="utf-8")
        thread.join(timeout=5)
    assert seen


class _Sink(io.StringIO):
    """A text sink that reports no terminal so colours stay plain."""

    @override
    def isatty(self) -> bool:
        """Report not-a-terminal."""
        return False
