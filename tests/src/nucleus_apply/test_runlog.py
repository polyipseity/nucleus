"""Tests for the apply run log, its console tee, and its single-copy log."""

import io
import json
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from threading import Thread
from typing import override

import pytest

from nucleus.core import logs_settings, stream
from nucleus_apply import runlog

"""Public API of this test module (empty)."""
__all__ = ()

"""The size default the temporary logging schema carries."""
_SIZE = 1000

"""One log line whose UTF-8 length is a hundred bytes."""
_LINE = "x" * 99 + "\n"

"""One log line of two-byte characters whose UTF-8 length is a hundred and twenty-one bytes."""
_WIDE_LINE = "é" * 60 + "\n"


@pytest.fixture(autouse=True)
def _forget_the_checkout() -> Iterator[None]:
    """Forget the memoized checkout so a test's temporary root cannot leak."""
    logs_settings.checkout.cache_clear()
    yield
    logs_settings.checkout.cache_clear()


@pytest.fixture
def small_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[int]:
    """Point the run-log cap at a temporary checkout whose size default is small."""
    schema = tmp_path / "repo" / "src" / "nucleus_svc" / "services.schema.json"
    schema.parent.mkdir(parents=True)
    (tmp_path / "repo" / "src" / "flake.nix").touch()
    document: dict[str, object] = {
        "definitions": {"loggingEntry": {"properties": {"maxSize": {"default": _SIZE}}}}
    }
    schema.write_text(json.dumps(document), encoding="utf-8")
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", str(tmp_path / "repo"))
    yield _SIZE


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


def test_the_run_log_stops_at_the_limit_and_counts_the_dropped_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, small_limit: int
) -> None:
    """The log stops at the schema limit and one closing line names the dropped bytes."""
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


def test_a_degraded_cap_warns_under_the_apply_label(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A checkout without the schema warns under ``apply``, the command that asked."""
    _log_for(tmp_path, monkeypatch)
    root = tmp_path / "repo"
    (root / "src" / "nucleus_svc").mkdir(parents=True)
    (root / "src" / "flake.nix").touch()
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", str(root))
    with runlog.RunLog.create(tmp_path):
        pass
    assert capsys.readouterr().err == (
        "apply: warning: services.schema.json not found; using the built-in maxSize"
        " default 10000000\n"
    )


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
