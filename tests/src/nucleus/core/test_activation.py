"""The shared activation helpers and the host re-exports of one implementation."""

import os
import subprocess
import sys
import threading
import time
from collections.abc import Sequence
from pathlib import Path

import pytest

from nucleus.core import activation, process, stream
from nucleus_macos import _support as macos_support
from nucleus_nixos import _support as nixos_support

"""Public API of this test module (empty)."""
__all__ = ()

"""Every helper the host packages share with the core module."""
_SHARED_HELPERS = (
    "ActivationError",
    "entry",
    "error",
    "fail",
    "notice",
    "run",
    "say",
    "warn",
)


@pytest.mark.parametrize("name", _SHARED_HELPERS)
def test_each_host_support_reexports_the_core_helper(name: str) -> None:
    """Both host packages expose the one core implementation."""
    core = getattr(activation, name)
    assert getattr(macos_support, name) is core
    assert getattr(nixos_support, name) is core


def test_notice_uses_the_f1_level_shape(capsys: pytest.CaptureFixture[str]) -> None:
    """A notice prints the label, the level, and the message on stdout."""
    activation.notice("repo-root", "check this")
    captured = capsys.readouterr()
    assert captured.out == "repo-root: [notice] check this\n"
    assert captured.err == ""


def test_both_host_notices_print_the_same_f1_line(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The host packages align notice output on the same F1 level line."""
    macos_support.notice("label", "message")
    nixos_support.notice("label", "message")
    assert (
        capsys.readouterr().out == "label: [notice] message\nlabel: [notice] message\n"
    )


def test_say_prints_an_unlevelled_stdout_line(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unlevelled line goes to stdout under the label."""
    activation.say("step", "message")
    captured = capsys.readouterr()
    assert captured.out == "step: message\n"
    assert captured.err == ""


def test_warn_and_error_write_stderr_lines(capsys: pytest.CaptureFixture[str]) -> None:
    """Warnings and errors go to stderr with their F1 level markers."""
    activation.warn("step", "careful")
    activation.error("step", "failed")
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "step: warning: careful\nstep: error: failed\n"


def test_fail_writes_the_error_line_and_raises(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A reported failure prints its error line before raising."""
    with pytest.raises(activation.ActivationError, match="failed"):
        activation.fail("step", "failed")
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "step: error: failed\n"


def test_entry_returns_zero_for_a_successful_step() -> None:
    """A successful step's status passes through unchanged."""

    def successful(_argv: Sequence[str]) -> int:
        """Return the step's success status."""
        return 0

    assert activation.entry(successful, ()) == 0


def test_entry_returns_one_for_an_activation_error(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An activation failure becomes status 1 without a traceback."""

    def failing(_argv: Sequence[str]) -> int:
        """Raise the failure ``entry`` converts."""
        raise activation.ActivationError("boom")

    assert activation.entry(failing, ()) == 1
    assert capsys.readouterr().err == ""


def test_entry_lets_other_failures_propagate() -> None:
    """A failure outside the activation contract is never swallowed."""

    def broken(_argv: Sequence[str]) -> int:
        """Raise a failure that is not an activation error."""
        raise ValueError("broken")

    with pytest.raises(ValueError, match="broken"):
        activation.entry(broken, ())


def test_core_activation_run_returns_completed_and_streams(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The shared runner streams both streams live and passes the supplied env."""
    environment = {**os.environ, "NUCLEUS_ACTIVATION_TEST": "value"}
    completed = activation.run(
        (
            sys.executable,
            "-c",
            (
                "import os, sys; "
                "sys.stdout.reconfigure(newline='\\n'); "
                "sys.stderr.reconfigure(newline='\\n'); "
                "print(os.environ['NUCLEUS_ACTIVATION_TEST']); "
                "print('problem', file=sys.stderr)"
            ),
        ),
        environment,
    )
    assert isinstance(completed, process.Completed)
    assert completed.returncode == 0
    assert completed.stdout == "value\n"
    assert completed.stderr == "problem\n"
    label = Path(sys.executable).name
    captured = capsys.readouterr()
    assert captured.out == f"{label}: value\n"
    assert captured.err == f"{label}: problem\n"


def test_core_activation_writers_flush_under_a_pipe(tmp_path: Path) -> None:
    """The activation writers flush each line before a piped child exits."""
    ready = tmp_path / "ready"
    gate = tmp_path / "gate"
    repo_src = str(Path(__file__).resolve().parents[4] / "src")
    environment = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(
            path for path in (repo_src, os.environ.get("PYTHONPATH", "")) if path
        ),
    }
    code = (
        "import pathlib, time\n"
        "from nucleus.core import activation\n"
        "activation.say('lbl', 'one')\n"
        "activation.notice('lbl', 'two')\n"
        "activation.warn('lbl', 'three')\n"
        "activation.error('lbl', 'four')\n"
        f"pathlib.Path({str(ready)!r}).write_text('ok', encoding='utf-8')\n"
        "deadline = time.monotonic() + 5\n"
        f"while not pathlib.Path({str(gate)!r}).exists() "
        "and time.monotonic() < deadline:\n"
        "    time.sleep(0.01)\n"
    )
    child = subprocess.Popen(
        (sys.executable, "-c", code),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=environment,
    )
    out: list[str] = []
    err: list[str] = []
    assert child.stdout is not None and child.stderr is not None
    stdout = child.stdout
    stderr = child.stderr
    readers = (
        threading.Thread(target=lambda: out.extend(stdout), daemon=True),
        threading.Thread(target=lambda: err.extend(stderr), daemon=True),
    )
    for reader in readers:
        reader.start()
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if (
                ready.exists()
                and out == ["lbl: one\n", "lbl: [notice] two\n"]
                and err == ["lbl: warning: three\n", "lbl: error: four\n"]
            ):
                break
            time.sleep(0.02)
        assert ready.exists()
        assert out == ["lbl: one\n", "lbl: [notice] two\n"]
        assert err == ["lbl: warning: three\n", "lbl: error: four\n"]
        assert child.poll() is None
        gate.write_text("release", encoding="utf-8")
    finally:
        if child.poll() is None:
            gate.write_text("release", encoding="utf-8")
        child.wait(timeout=5)
        for reader in readers:
            reader.join(timeout=5)
        child.stdout.close()
        child.stderr.close()
    assert child.returncode == 0


def test_core_activation_hidden_run_captures_without_streaming(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A hidden probe returns both streams and prints nothing to the console."""
    completed = activation.run(
        (
            sys.executable,
            "-c",
            (
                "import sys; sys.stdout.write('probe-out\\n'); "
                "sys.stderr.write('probe-err\\n')"
            ),
        ),
        label="probe",
        display=stream.Display.HIDDEN,
        reason=stream.HiddenReason.BACKGROUND,
    )
    assert completed.returncode == 0
    assert completed.stdout.replace("\r\n", "\n") == "probe-out\n"
    assert completed.stderr.replace("\r\n", "\n") == "probe-err\n"
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_core_activation_hidden_run_requires_a_reason() -> None:
    """A hidden display without a hidden reason is refused before spawning."""
    with pytest.raises(ValueError, match="hidden display needs a hidden reason"):
        activation.run(
            (sys.executable, "-c", "pass"),
            display=stream.Display.HIDDEN,
        )
