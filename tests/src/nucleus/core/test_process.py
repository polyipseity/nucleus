"""Behavioural tests for `nucleus.core.process`."""

import copy
import os
import pickle
import signal
import subprocess
import sys
import time
from collections.abc import Sequence
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from nucleus.core import process
from nucleus.core.process import CommandFailed, Completed, executable

"""Public API of this test module (empty)."""
__all__ = ()


def _completed(returncode: int = 0) -> Completed:
    """Return a finished child record with the given exit status."""
    return Completed(
        argv=(sys.executable, "-c", "pass"),
        returncode=returncode,
        stdout="out",
        stderr="err",
    )


def _recording_kill(monkeypatch: pytest.MonkeyPatch) -> list[tuple[int, int]]:
    """Record every signal ``end_tree`` sends while still delivering it for real."""
    calls: list[tuple[int, int]] = []
    deliver = os.kill

    def record(pid: int, number: int) -> None:
        """Record one signal and deliver it to the kernel."""
        calls.append((pid, number))
        deliver(pid, number)

    monkeypatch.setattr(process.os, "kill", record)
    return calls


def _alive(pid: int) -> bool:
    """Return whether ``pid`` runs, allowing for the signal to be delivered."""
    for _ in range(100):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        time.sleep(0.05)
    return True


def _running(pid: int) -> bool:
    """Return whether ``pid`` is a live process right now."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_process_exports_completed_failed_end_tree_and_signal_tree_but_no_run() -> None:
    """The module exports its records, its group proof, its signal sender and ender, and no runner."""
    assert process.__all__ == (
        "CommandFailed",
        "Completed",
        "end_tree",
        "executable",
        "leads_group",
        "signal_tree",
    )
    assert not hasattr(process, "run")


def test_completed_reports_ok_only_for_a_zero_exit() -> None:
    """A zero exit is ok while a non-zero exit is not."""
    assert _completed().ok
    assert not _completed(1).ok


def test_command_failed_carries_its_message_into_args() -> None:
    """`args` holds the same text as `str`, naming the program and exit status."""
    completed = _completed(5)
    raised = CommandFailed(completed)
    assert raised.args == (str(raised),)
    assert sys.executable in raised.args[0]
    assert "5" in raised.args[0]


def test_command_failed_keeps_its_message_through_raise_and_except() -> None:
    """Raising and catching the exception preserves both `args` and `str`."""
    completed = _completed(6)
    with pytest.raises(CommandFailed) as raised:
        raise CommandFailed(completed)
    assert raised.value.completed is completed
    assert raised.value.args == (str(raised.value),)
    assert "6" in raised.value.args[0]


def test_command_failed_is_frozen() -> None:
    """The carried record cannot be replaced after construction."""
    raised = CommandFailed(_completed(4))
    attribute = "completed"
    with pytest.raises(FrozenInstanceError):
        setattr(raised, attribute, _completed(0))


def test_command_failed_survives_pickling() -> None:
    """A round-tripped exception keeps its record and its message in `args`."""
    completed = _completed(7)
    original = CommandFailed(completed)
    restored = pickle.loads(pickle.dumps(original))
    assert isinstance(restored, CommandFailed)
    assert restored.completed == original.completed
    assert restored.args == (str(original),)


def test_command_failed_survives_shallow_and_deep_copy() -> None:
    """Both copy modes reconstruct the record instead of reusing `args` as arguments."""
    completed = _completed(8)
    original = CommandFailed(completed)
    for duplicate in (copy.copy(original), copy.deepcopy(original)):
        assert isinstance(duplicate, CommandFailed)
        assert duplicate.completed == original.completed
        assert duplicate.args == (str(original),)


def test_end_tree_still_stops_child_groups_on_posix_and_uses_taskkill_on_windows(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The tree ender signals the POSIX group and forces the Windows tree by PID."""
    if sys.platform != "win32":
        pid_file = tmp_path / "grandchild.pid"
        script = (
            "import pathlib, subprocess, sys, time; "
            "p = subprocess.Popen((sys.executable, '-c', 'import time; time.sleep(300)')); "
            f"pathlib.Path({str(pid_file)!r}).write_text(str(p.pid), encoding='utf-8'); "
            "time.sleep(300)"
        )
        child = subprocess.Popen((sys.executable, "-c", script), process_group=0)
        deadline = time.monotonic() + 5
        while not pid_file.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert pid_file.exists()
        signals = _recording_kill(monkeypatch)
        process.end_tree(child, label="apply", grace=0.2)
        assert signals[0] == (-child.pid, signal.SIGTERM)
        child.wait(timeout=5)
        assert child.poll() is not None
        assert not _alive(int(pid_file.read_text(encoding="utf-8")))

    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    calls: list[tuple[str, ...]] = []

    def record(
        argv: Sequence[str], **_options: object
    ) -> subprocess.CompletedProcess[str]:
        """Record one command and answer it."""
        calls.append(tuple(argv))
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(process.subprocess, "run", record)

    process.end_tree(child, label="apply", grace=0.0)

    assert calls == [("taskkill", "/T", "/F", "/PID", str(child.pid))]


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX only")
def test_end_tree_delivers_sigkill_when_the_grace_sleep_is_interrupted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A second interrupt during the grace sleep still ends the group with SIGKILL."""
    ready = tmp_path / "ready"
    script = (
        "import pathlib, signal, time; "
        "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
        f"pathlib.Path({str(ready)!r}).write_text('ready', encoding='utf-8'); "
        "time.sleep(30)"
    )
    child = subprocess.Popen((sys.executable, "-c", script), process_group=0)
    deadline = time.monotonic() + 5
    while not ready.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert ready.exists()
    calls = _recording_kill(monkeypatch)
    real_sleep = time.sleep
    interrupted: list[bool] = []
    expected_kill = int(signal.Signals["SIGKILL"])

    def interrupt_once(seconds: float) -> None:
        """Raise the operator's interrupt on the first sleep, then sleep for real."""
        if interrupted:
            real_sleep(seconds)
            return
        interrupted.append(True)
        raise KeyboardInterrupt

    try:
        monkeypatch.setattr(process.time, "sleep", interrupt_once)
        try:
            process.end_tree(child, label="apply", grace=0.2)
        except KeyboardInterrupt:
            pytest.fail("end_tree let the second interrupt skip SIGKILL")
        assert calls == [(-child.pid, signal.SIGTERM), (-child.pid, expected_kill)]
        assert child.wait(timeout=5) == -expected_kill
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX only")
def test_end_tree_signals_an_ungrouped_child_by_its_own_pid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A child left in this process's group is signalled directly, never by a negative pid."""
    child = subprocess.Popen((sys.executable, "-c", "import time; time.sleep(30)"))
    calls = _recording_kill(monkeypatch)

    process.end_tree(child, label="apply", grace=0.05)

    pids = [pid for pid, _number in calls]
    assert pids[0] == child.pid
    assert pids == [child.pid, child.pid]
    assert child.wait(timeout=5) == -signal.SIGTERM


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX only")
def test_end_tree_leaves_a_grandchild_of_an_ungrouped_child_running(
    tmp_path: Path,
) -> None:
    """A child that leads no group is signalled alone, so its own child survives."""
    pid_file = tmp_path / "grandchild.pid"
    script = (
        "import pathlib, subprocess, sys, time; "
        "p = subprocess.Popen((sys.executable, '-c', 'import time; time.sleep(300)')); "
        f"pathlib.Path({str(pid_file)!r}).write_text(str(p.pid), encoding='utf-8'); "
        "time.sleep(300)"
    )
    child = subprocess.Popen((sys.executable, "-c", script))
    deadline = time.monotonic() + 5
    while not pid_file.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert pid_file.exists()
    grandchild = int(pid_file.read_text(encoding="utf-8"))
    try:
        process.end_tree(child, label="apply", grace=0.2)
        child.wait(timeout=5)
        assert child.poll() is not None
        # WHY this pins a limitation: the launcher's ``uv`` child has no
        # timeout, so a ``kill -INT`` aimed at the launcher reaches ``uv`` alone
        # and the nested apply behind it keeps running.
        time.sleep(0.2)
        assert _running(grandchild)
    finally:
        try:
            os.kill(grandchild, signal.Signals["SIGKILL"])
        except ProcessLookupError:
            pass


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX only")
def test_end_tree_sends_nothing_to_a_child_it_has_already_collected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A collected child's pid may belong to another process, so it is never signalled."""
    child = subprocess.Popen((sys.executable, "-c", "pass"))
    child.wait()
    calls = _recording_kill(monkeypatch)

    process.end_tree(child, label="apply", grace=0.0)

    assert calls == []


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX only")
def test_end_tree_reports_a_signal_the_process_cannot_receive(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A refused signal is reported under the caller's label instead of silently leaving the child alive."""
    child = subprocess.Popen((sys.executable, "-c", "import time; time.sleep(30)"))

    def refuse(_pid: int, _number: int) -> None:
        """Refuse every signal the way the kernel refuses one this run may not send."""
        raise PermissionError(1, "Operation not permitted")

    try:
        with pytest.MonkeyPatch.context() as context:
            context.setattr(process.os, "kill", refuse)
            process.end_tree(child, label="apply", grace=0.0)
        error = capsys.readouterr().err
    finally:
        child.kill()
        child.wait(timeout=5)

    assert error.splitlines() == [
        (
            f"apply: error: could not signal process {child.pid} with signal"
            f" {int(signal.SIGTERM)}"
        ),
        (
            f"apply: error: could not signal process {child.pid} with signal"
            f" {int(signal.SIGKILL)}"  # ty: ignore[possibly-missing-attribute] - POSIX-only signal
        ),
    ]


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX only")
def test_end_tree_reports_a_refused_signal_without_an_empty_label(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An empty label omits the prefix so the error line starts at its level."""
    child = subprocess.Popen((sys.executable, "-c", "import time; time.sleep(30)"))

    def refuse(_pid: int, _number: int) -> None:
        """Refuse every signal the way the kernel refuses one this run may not send."""
        raise PermissionError(1, "Operation not permitted")

    try:
        with pytest.MonkeyPatch.context() as context:
            context.setattr(process.os, "kill", refuse)
            process.end_tree(child, label="", grace=0.0)
        error = capsys.readouterr().err
    finally:
        child.kill()
        child.wait(timeout=5)

    assert error.splitlines() == [
        (
            f"error: could not signal process {child.pid} with signal"
            f" {int(signal.SIGTERM)}"
        ),
        (
            f"error: could not signal process {child.pid} with signal"
            f" {int(signal.SIGKILL)}"  # ty: ignore[possibly-missing-attribute] - POSIX-only signal
        ),
    ]


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX only")
def test_end_tree_treats_a_vanished_process_as_nothing_to_do(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A process that exits before the signal arrives is no failure to report."""
    child = subprocess.Popen((sys.executable, "-c", "import time; time.sleep(30)"))

    def missing(_pid: int, _number: int) -> None:
        """Answer the way the kernel answers a process that is already gone."""
        raise ProcessLookupError(3, "No such process")

    try:
        with pytest.MonkeyPatch.context() as context:
            context.setattr(process.os, "kill", missing)
            process.end_tree(child, label="apply", grace=0.0)
        error = capsys.readouterr().err
    finally:
        child.kill()
        child.wait(timeout=5)

    assert error == ""


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX only")
def test_leads_group_proves_a_grouped_child_and_refuses_an_ungrouped_one() -> None:
    """The group proof answers true only for a child that leads its own group."""
    grouped = subprocess.Popen(
        (sys.executable, "-c", "import time; time.sleep(30)"), process_group=0
    )
    ungrouped = subprocess.Popen((sys.executable, "-c", "import time; time.sleep(30)"))
    try:
        assert process.leads_group(grouped) is True
        assert process.leads_group(ungrouped) is False
        collected = subprocess.Popen((sys.executable, "-c", "pass"))
        collected.wait()
        assert process.leads_group(collected) is False
    finally:
        for child in (grouped, ungrouped):
            child.kill()
            child.wait(timeout=5)


def test_executable_names_the_windows_program_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A Windows host names the ``.exe`` file; every other host keeps the name."""
    monkeypatch.setattr(sys, "platform", "win32")
    assert executable("sops") == "sops.exe"
    monkeypatch.setattr(sys, "platform", "linux")
    assert executable("sops") == "sops"
