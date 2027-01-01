"""Tests for the apply run log, its console tee, and its single-copy log."""

import io
import sys
import time
from pathlib import Path
from threading import Thread
from typing import override

import pytest

from nucleus.core import logs_settings, stream
from nucleus_apply import runlog

"""Public API of this test module (empty)."""
__all__ = ()

"""The byte budget the temporary run logs stop growing at."""
_SIZE = 1000

"""One log line whose UTF-8 length is a hundred bytes."""
_LINE = "x" * 99 + "\n"

"""One log line of two-byte characters whose UTF-8 length is a hundred and twenty-one bytes."""
_WIDE_LINE = "é" * 60 + "\n"


@pytest.fixture
def small_limit(monkeypatch: pytest.MonkeyPatch) -> int:
    """Point the run-log cap at a small budget so the three cap tests stay quick."""
    monkeypatch.setattr(logs_settings, "RUN_LOG_LIMIT", _SIZE)
    return _SIZE


def _log_for(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the run-log root at a temporary directory."""
    logs = tmp_path / "logs"
    monkeypatch.setattr(runlog.env, "log_dir", lambda root: logs)
    return logs


class _TestTee:
    """A tee over a scratch console and a capped scratch log the test can close."""

    def __init__(self, path: Path) -> None:
        """Hold a scratch console and the capped log at ``path``."""
        self._log = logs_settings.claim(path, "apply")
        self._tee = runlog.tee(io.StringIO(), self._log)

    def write(self, text: str) -> int:
        """Mirror one console write into the log."""
        return self._tee.write(text)

    def close(self) -> None:
        """Close the capped log the tee wrote into."""
        self._log.close()


def _tee_for_test(path: Path) -> _TestTee:
    """Build a tee over a scratch console writing into a capped log at ``path``."""
    return _TestTee(path)


def test_a_transient_row_never_glues_onto_the_next_line(tmp_path: Path) -> None:
    """A transient row written with a carriage return is dropped before the next line."""
    path = tmp_path / "log"
    tee = _tee_for_test(path)
    tee.write("\r\x1b[Krebuild: copying path '…'")
    tee.write("\x1b[1mpreflight\x1b[0m: checking pre-flight prerequisites...\n")
    tee.close()
    assert path.read_text(encoding="utf-8").splitlines() == [
        "preflight: checking pre-flight prerequisites..."
    ]


def test_a_transient_row_carrying_a_newline_leaves_only_the_child_line(
    tmp_path: Path,
) -> None:
    """The row write whose newest text carried a newline leaves the complete child line."""
    path = tmp_path / "log"
    tee = _tee_for_test(path)
    tee.write(
        "\r\x1b[K\u280b switch configuration  45s  last output 1s ago"
        "  apply: copying path '/nix/store/x'\n"
    )
    tee.write("\r\x1b[K")
    tee.write("apply: copying path '/nix/store/y'\n")
    tee.close()
    assert path.read_text(encoding="utf-8").splitlines() == [
        "apply: copying path '/nix/store/y'"
    ]


def test_a_second_transient_overwrite_keeps_the_last_only(tmp_path: Path) -> None:
    """A later carriage-return write replaces the earlier pending transient row."""
    path = tmp_path / "log"
    tee = _tee_for_test(path)
    tee.write("\r\x1b[Krebuild: first")
    tee.write("\r\x1b[Krebuild: second")
    tee.write("rebuild: done in 2m31s\n")
    tee.close()
    assert path.read_text(encoding="utf-8").splitlines() == ["rebuild: done in 2m31s"]


def test_a_split_write_keeps_the_complete_line(tmp_path: Path) -> None:
    """A line split across writes is buffered until its newline and stripped of colour."""
    path = tmp_path / "log"
    tee = _tee_for_test(path)
    tee.write("\x1b[1msvc\x1b[0m: wa")
    tee.write("rning: two re")
    tee.write("asons\n")
    tee.close()
    assert path.read_text(encoding="utf-8").splitlines() == [
        "svc: warning: two reasons"
    ]


def test_a_newline_before_a_carriage_return_keeps_the_complete_line(
    tmp_path: Path,
) -> None:
    """A completed line survives a later carriage-return overwrite in the same write."""
    path = tmp_path / "log"
    tee = _tee_for_test(path)
    tee.write("kept\noverwritten\rpartial\n")
    tee.close()
    assert path.read_text(encoding="utf-8").splitlines() == ["kept", "partial"]


def test_a_pending_partial_line_is_dropped_at_close(tmp_path: Path) -> None:
    """A complete line lands in the log and a trailing partial line vanishes at close."""
    path = tmp_path / "log"
    tee = _tee_for_test(path)
    tee.write("started\n\x1b[Ktail without newline")
    tee.close()
    assert path.read_text(encoding="utf-8").splitlines() == ["started"]


def test_the_real_corrupted_sequence_writes_one_plain_line(tmp_path: Path) -> None:
    """The transient preflight row and the bold line after it leave one plain line."""
    path = tmp_path / "log"
    tee = _tee_for_test(path)
    tee.write("\r\x1b[Kpreflight: copying path '…'")
    tee.write("\x1b[1mpreflight\x1b[0m: checking pre-flight prerequisites...\n")
    tee.close()
    assert path.read_text(encoding="utf-8") == (
        "preflight: checking pre-flight prerequisites...\n"
    )


def test_a_bare_escape_byte_is_refused(tmp_path: Path) -> None:
    """An escape byte no CSI pattern strips fails the log instead of reaching the file."""
    path = tmp_path / "log"
    tee = _tee_for_test(path)
    with pytest.raises(runlog.RunLogError, match="bare escape byte"):
        tee.write("before\x1b\nafter\n")
    tee.close()


def test_a_partial_console_write_is_dropped_when_the_run_log_exits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A console write with no newline never reaches the log once the run log exits."""
    _log_for(tmp_path, monkeypatch)
    console = _Sink()
    monkeypatch.setattr(sys, "stdout", console)
    monkeypatch.setattr(sys, "stderr", console)
    with runlog.RunLog.create(tmp_path) as log:
        sys.stdout.write("kept\npartial")
    assert log.path.read_text(encoding="utf-8") == "kept\n"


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


def test_the_run_log_stops_at_the_limit_and_counts_the_dropped_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, small_limit: int
) -> None:
    """The log stops at the cap and one closing line names the dropped bytes."""
    _log_for(tmp_path, monkeypatch)
    console = _Sink()
    monkeypatch.setattr(sys, "stdout", console)
    monkeypatch.setattr(sys, "stderr", console)
    lines = 40
    with runlog.RunLog.create(tmp_path) as log:
        for _ in range(lines):
            sys.stdout.write(_LINE)
        sys.stdout.flush()
    raw = log.path.read_bytes()
    closing = f"apply: log capped at {small_limit} bytes, 3000 byte(s) dropped\n"
    assert raw.endswith(closing.encode("utf-8"))
    # WHY the on-disk bytes: a decoded read folds CRLF back into LF, which would
    # hide a translated newline overshooting the cap on Windows.
    assert len(raw) - len(closing.encode("utf-8")) == small_limit
    # WHY the console length: the cap governs the log file, never live output.
    assert len(console.getvalue().encode("utf-8")) == lines * len(_LINE)


def test_the_dropped_count_is_utf8_bytes_and_splits_no_character(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, small_limit: int
) -> None:
    """A multi-byte line is counted in UTF-8 bytes and is never written in part."""
    _log_for(tmp_path, monkeypatch)
    console = _Sink()
    monkeypatch.setattr(sys, "stdout", console)
    monkeypatch.setattr(sys, "stderr", console)
    lines = 40
    with runlog.RunLog.create(tmp_path) as log:
        for _ in range(lines):
            sys.stdout.write(_WIDE_LINE)
        sys.stdout.flush()
    raw = log.path.read_bytes()
    closing = f"apply: log capped at {small_limit} bytes, 3872 byte(s) dropped\n"
    assert raw.endswith(closing.encode("utf-8"))
    body = raw[: -len(closing.encode("utf-8"))].decode("utf-8")
    # WHY the whole-line equality: a write cut mid-character would neither decode
    # as UTF-8 nor match the eight lines that fit the budget.
    assert body == _WIDE_LINE * 8


def test_a_hidden_stage_writes_through_the_same_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, small_limit: int
) -> None:
    """A hidden stage's report spends the same budget, so it cannot grow the file."""
    _log_for(tmp_path, monkeypatch)
    with runlog.RunLog.create(tmp_path) as log:
        sys.stdout.write(_LINE)
        report = stream.Report(frozenset(), log.path)
        stream.run(
            (sys.executable, "-c", "print('y' * 2999)"),
            display=stream.Display.LIVE,
            label="apply",
            report=report,
            stage="preflight",
            check=False,
        )
    content = log.path.read_text(encoding="utf-8")
    closing = f"apply: log capped at {small_limit} bytes, 3007 byte(s) dropped\n"
    assert content == _LINE + closing


class _Sink(io.StringIO):
    """A text sink that reports no terminal so colours stay plain."""

    @override
    def isatty(self) -> bool:
        """Report not-a-terminal."""
        return False


def test_a_run_log_that_cannot_open_is_the_commands_own_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run log the filesystem refuses to open fails with the command's error type."""

    def fail(_path: Path, _label: str) -> logs_settings.CappedLog:
        """Stand in for a claim the log directory's permissions refuse."""
        raise OSError("no space left on device")

    _log_for(tmp_path, monkeypatch)
    monkeypatch.setattr(runlog.logs_settings, "claim", fail)
    with (
        pytest.raises(runlog.console.ApplyError, match="no space left on device"),
        runlog.RunLog.create(tmp_path),
    ):
        pass
