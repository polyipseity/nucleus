"""Tests for running one shell step child and recording its outcome."""

import os
import time
from pathlib import Path

import pytest

from nucleus_check import report
from nucleus_check.execute import execute
from nucleus_check.registration import StepContext
from nucleus_check.steps import Status, Step, discover
from tests.nucleus_check._steps import write_files, write_step

"""Public API of this test module (empty)."""
__all__ = ()


def test_a_zero_exit_is_a_pass_and_stays_quiet(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A passing step records its duration and prints nothing itself."""
    steps_dir = tmp_path / "check-steps"
    steps_dir.mkdir()
    write_step(steps_dir, "01-ok.sh", name="OK", function="run_ok")
    step = discover(steps_dir)[0]

    outcome = execute(step, repo_root=tmp_path, files=write_files(tmp_path), timeout=10)

    captured = capsys.readouterr()
    assert outcome.status is Status.PASS
    assert outcome.detail == ""
    assert outcome.seconds >= 0
    assert captured.out == ""
    assert captured.err == ""


def test_a_non_zero_exit_is_a_failure_and_replays_its_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failing step keeps its status and shows the child's two streams."""
    steps_dir = tmp_path / "check-steps"
    steps_dir.mkdir()
    write_step(
        steps_dir,
        "01-bad.sh",
        name="Bad",
        function="run_bad",
        body='printf "out\\n"; printf "err\\n" >&2; return 3',
    )
    step = discover(steps_dir)[0]

    outcome = execute(step, repo_root=tmp_path, files=write_files(tmp_path), timeout=10)

    captured = capsys.readouterr()
    assert outcome.status is Status.FAIL
    assert outcome.detail == "exited with status 3"
    assert captured.out == "out\n"
    assert captured.err == "err\n"


def test_the_callers_paths_reach_the_step_arguments(tmp_path: Path) -> None:
    """Positional paths arrive after ``STEP_CTX`` and fill the step's file lists."""
    steps_dir = tmp_path / "check-steps"
    steps_dir.mkdir()
    body = (
        '[[ "${STEP_CTX[HAS_ARGS]}" == "true" ]]'
        ' && [[ "$2" == "AGENTS.md" ]]'
        ' && [[ "$3" == "src/flake.nix" ]]'
        ' && [[ "${NIX_FILES[0]}" == "src/flake.nix" ]]'
    )
    write_step(steps_dir, "01-paths.sh", name="Paths", function="run_paths", body=body)
    step = discover(steps_dir)[0]

    outcome = execute(
        step,
        repo_root=tmp_path,
        files=write_files(tmp_path),
        timeout=10,
        arguments=("AGENTS.md", "src/flake.nix"),
    )

    assert outcome.status is Status.PASS


def test_a_child_gets_the_context_and_the_cached_file_lists(
    tmp_path: Path,
) -> None:
    """The shared ``STEP_CTX`` names the root and carries the prepared lists."""
    steps_dir = tmp_path / "check-steps"
    steps_dir.mkdir()
    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    body = (
        '[[ "${STEP_CTX[REPO_ROOT]}" == "' + str(repo_root) + '" ]]'
        ' && [[ "$1" == "STEP_CTX" ]]'
        ' && [[ "${CACHED_NIX_FILES[0]}" == "a.nix" ]]'
        ' && [[ "${CACHED_NIX_FILES[1]}" == "b.nix" ]]'
    )
    write_step(
        steps_dir, "01-context.sh", name="Context", function="run_context", body=body
    )
    step = discover(steps_dir)[0]
    files = write_files(tmp_path)
    (files.cache / "CACHED_NIX_FILES").write_bytes(b"a.nix\0b.nix\0")

    outcome = execute(step, repo_root=repo_root, files=files, timeout=10)

    assert outcome.status is Status.PASS


def test_an_unchecked_failing_command_does_not_end_the_step(tmp_path: Path) -> None:
    """The verdict is the step's own return, as ``step-runner.sh`` calls it.

    The shell runner calls the registered function as an ``if`` condition, which
    suspends errexit inside it; a bare call would abort on the ``false`` here and
    fail a step that reports success.
    """
    steps_dir = tmp_path / "check-steps"
    steps_dir.mkdir()
    write_step(
        steps_dir,
        "01-probe.sh",
        name="Probe",
        function="run_probe",
        body="false; return 0",
    )
    step = discover(steps_dir)[0]

    outcome = execute(step, repo_root=tmp_path, files=write_files(tmp_path), timeout=10)

    assert outcome.status is Status.PASS


def test_a_python_step_gets_the_paths_and_the_prepared_lists(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A ported body reads the same inputs its shell form read from ``STEP_CTX``."""
    seen: dict[str, object] = {}

    def body(context: StepContext, paths: tuple[str, ...]) -> int:
        """Record the context it was handed, report one line, and pass."""
        seen["paths"] = paths
        seen["has_args"] = context.has_args
        seen["shell"] = context.shell_paths
        seen["nix"] = context.cached_nix_paths
        report.print_step_message(context, "python step ran.")
        return 0

    step = Step(number=7, name="Python", run=body)
    files = write_files(tmp_path)
    (files.cache / "CACHED_NIX_FILES").write_bytes(b"a.nix\0b.nix\0")

    outcome = execute(
        step,
        repo_root=tmp_path,
        files=files,
        timeout=10,
        arguments=("AGENTS.md", "a.sh", "b.nix"),
    )

    captured = capsys.readouterr()
    assert outcome.status is Status.PASS
    assert seen["paths"] == ("AGENTS.md", "a.sh", "b.nix")
    assert seen["has_args"] is True
    assert seen["shell"] == ("a.sh",)
    assert seen["nix"] == ("a.nix", "b.nix")
    assert captured.out == "[step 07] check: python step ran.\n"


def test_a_python_step_that_fails_replays_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The body already wrote to the console, so the failure adds no replay."""

    def body(context: StepContext, _paths: tuple[str, ...]) -> int:
        """Report one line and fail with status 3."""
        report.print_step_message(context, "about to fail.")
        return 3

    step = Step(number=8, name="Failing", run=body)

    outcome = execute(step, repo_root=tmp_path, files=write_files(tmp_path), timeout=10)

    captured = capsys.readouterr()
    assert outcome.status is Status.FAIL
    assert outcome.detail == "exited with status 3"
    assert captured.out == "[step 08] check: about to fail.\n"
    assert captured.err == ""


def test_a_python_step_that_overruns_its_deadline_fails_with_the_shell_message(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An in-process body cannot be killed, so the deadline is checked on return."""

    def body(_context: StepContext, _paths: tuple[str, ...]) -> int:
        """Sleep past the deadline and still report success."""
        time.sleep(0.3)
        return 0

    step = Step(number=9, name="Slow", run=body)

    outcome = execute(
        step, repo_root=tmp_path, files=write_files(tmp_path), timeout=0.1
    )

    captured = capsys.readouterr()
    assert outcome.status is Status.FAIL
    assert outcome.detail == "step 09 exceeded its 0.1s timeout"
    assert captured.out == "step 09 exceeded its 0.1s timeout\n"


def test_a_python_step_hands_its_context_a_deadline(tmp_path: Path) -> None:
    """The deadline lets a body bound the children it starts."""
    remaining: list[float | None] = []

    def body(context: StepContext, _paths: tuple[str, ...]) -> int:
        """Record the time the context says is left."""
        remaining.append(context.remaining())
        return 0

    step = Step(number=6, name="Deadline", run=body)

    execute(step, repo_root=tmp_path, files=write_files(tmp_path), timeout=10)

    assert len(remaining) == 1
    assert remaining[0] is not None
    assert 0 < remaining[0] <= 10


def test_a_child_that_overruns_its_deadline_fails_with_the_shell_message(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The deadline kills the child and reports the shell runner's message."""
    steps_dir = tmp_path / "check-steps"
    steps_dir.mkdir()
    write_step(
        steps_dir,
        "01-slow.sh",
        name="Slow",
        function="run_slow",
        body="sleep 5",
    )
    step = discover(steps_dir)[0]

    outcome = execute(
        step, repo_root=tmp_path, files=write_files(tmp_path), timeout=0.2
    )

    captured = capsys.readouterr()
    assert outcome.status is Status.FAIL
    assert outcome.detail == "step 01 exceeded its 0.2s timeout"
    assert captured.out == "step 01 exceeded its 0.2s timeout\n"


def test_a_timed_out_step_takes_its_grandchild_with_it(tmp_path: Path) -> None:
    """A stalled grandchild does not outlive the step's deadline."""
    steps_dir = tmp_path / "check-steps"
    steps_dir.mkdir()
    pid_file = tmp_path / "grandchild.pid"
    write_step(
        steps_dir,
        "01-stall.sh",
        name="Stall",
        function="run_stall",
        body=f"sleep 300 & echo $! >{pid_file}; wait",
    )
    step = discover(steps_dir)[0]

    outcome = execute(
        step, repo_root=tmp_path, files=write_files(tmp_path), timeout=0.3
    )

    assert outcome.status is Status.FAIL
    grandchild = int(pid_file.read_text(encoding="utf-8"))
    for _ in range(100):
        try:
            os.kill(grandchild, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    else:
        pytest.fail(f"grandchild {grandchild} survived the step's deadline")
