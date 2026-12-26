"""Tests for running one step child live under its source label."""

import os
import sys
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import pytest

from nucleus.core.process import Completed
from nucleus.core.steps import child

"""Public API of this test module (empty)."""
__all__ = ()


@dataclass(frozen=True, slots=True)
class _Context:
    """The child context a step hands to :func:`nucleus.core.steps.child.run`."""

    label: str
    repo_root: Path

    def environment(self) -> Mapping[str, str]:
        """Return this process's environment with the checkout named."""
        environment = dict(os.environ)
        environment["NUCLEUS_REPO_ROOT"] = str(self.repo_root)
        return environment

    def remaining(self) -> float | None:
        """Return no deadline, as a run without a time limit does."""
        return None


class _Sink:
    """A thread-safe text sink a live child and the test thread share."""

    encoding = "utf-8"

    def __init__(self) -> None:
        """Start recording with nothing written."""
        self._lock = threading.Lock()
        self._parts: list[str] = []

    def write(self, text: str) -> int:
        """Record one write and return its length."""
        with self._lock:
            self._parts.append(text)
        return len(text)

    def flush(self) -> None:
        """Record nothing: every write is already visible to :meth:`text`."""

    def text(self) -> str:
        """Return everything written so far."""
        with self._lock:
            return "".join(self._parts)


def _python(*lines: str) -> tuple[str, ...]:
    """Return an argv running ``lines`` as one Python child."""
    return (sys.executable, "-c", "\n".join(lines))


def test_child_stdout_and_stderr_lines_carry_step_label(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A live child keeps its two streams apart and prefixes each line."""
    label = "check[02 PowerShell syntax]"
    argv = _python(
        "import sys; sys.stdout.write('out line\\n'); sys.stdout.flush(); "
        "sys.stderr.write('err line\\n'); sys.stderr.flush()"
    )

    completed = child.run(_Context(label, tmp_path), argv)

    captured = capsys.readouterr()
    assert completed.returncode == 0
    assert captured.out == f"{label}: out line\n"
    err = captured.err.splitlines()
    assert err[0].startswith(f"{label}: running ")
    assert err[1] == f"{label}: cwd {tmp_path}"
    assert err[2] == f"{label}: err line"
    assert f"{label}: out line" not in captured.err


def test_partial_child_line_is_buffered_and_prefixed_once(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A child's unterminated line flushes once at EOF with one prefix."""
    label = "check[02 PowerShell syntax]"
    argv = _python(
        "import sys, time; sys.stdout.write('partial'); sys.stdout.flush(); "
        "time.sleep(0.05); sys.stdout.write('-done'); sys.stdout.flush()"
    )

    child.run(_Context(label, tmp_path), argv)

    out = capsys.readouterr().out
    assert out == f"{label}: partial-done\n"
    assert out.count("partial") == 1


def test_empty_child_line_still_names_source(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A blank child line keeps its label, so the reader still sees its source."""
    label = "test[03 pytest]"
    argv = _python("import sys; sys.stdout.write('\\n'); sys.stdout.flush()")

    child.run(_Context(label, tmp_path), argv)

    assert capsys.readouterr().out == f"{label}:\n"


def test_check_and_test_child_probes_stream_live(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A child's marker reaches the console under the step label before it exits."""
    labels = ("check[01 Code formatting and linting]", "test[03 pytest]")
    for index, label in enumerate(labels):
        gate = tmp_path / f"gate-{index}"
        ready = tmp_path / f"ready-{index}"
        script = tmp_path / f"probe-{index}.py"
        script.write_text(
            "import pathlib, sys, time\n"
            "sys.stdout.write('marker\\n')\n"
            "sys.stdout.flush()\n"
            f"pathlib.Path({str(ready)!r}).write_text('ok', encoding='utf-8')\n"
            "deadline = time.monotonic() + 5\n"
            f"while not pathlib.Path({str(gate)!r}).exists() and "
            "time.monotonic() < deadline:\n"
            "    time.sleep(0.01)\n"
            "sys.stderr.write('done\\n')\n"
            "sys.stderr.flush()\n",
            encoding="utf-8",
        )
        argv = (sys.executable, str(script))
        out_sink = _Sink()
        err_sink = _Sink()
        with monkeypatch.context() as context:
            context.setattr(sys, "stdout", out_sink)
            context.setattr(sys, "stderr", err_sink)
            results: list[Completed] = []

            def run_probe(
                argv: tuple[str, ...] = argv,
                label: str = label,
                results: list[Completed] = results,
            ) -> None:
                """Run one live probe into the shared result list."""
                results.append(child.run(_Context(label, tmp_path), argv))

            runner = threading.Thread(target=run_probe)
            runner.start()
            try:
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    if f"{label}: marker\n" in out_sink.text() and ready.exists():
                        break
                    time.sleep(0.01)
                assert f"{label}: marker\n" in out_sink.text()
                assert runner.is_alive()
                assert results == []
                gate.write_text("release", encoding="utf-8")
            finally:
                if runner.is_alive():
                    gate.write_text("release", encoding="utf-8")
                runner.join(timeout=5)
        assert not runner.is_alive()
        assert len(results) == 1
        assert results[0].returncode == 0
        assert out_sink.text().count(f"{label}: marker\n") == 1
        assert "done" not in out_sink.text()
        assert f"{label}: done\n" in err_sink.text()
