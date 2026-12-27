"""The shared Task Scheduler adapter: quoting, task scripts, and failure paths."""

from collections.abc import Sequence
from pathlib import Path

import pytest

from nucleus.core import process
from nucleus_windows import scheduled_tasks, user_services

"""Public API of this test module (empty)."""
__all__ = ()


def _completed(
    *, returncode: int = 0, stdout: str = "", stderr: str = ""
) -> process.Completed:
    """Return a canned PowerShell result."""
    return process.Completed(
        argv=("powershell",),
        returncode=returncode,
        stdout=stdout,
        stderr=stderr,
    )


def _record_run(
    monkeypatch: pytest.MonkeyPatch, *results: process.Completed
) -> list[tuple[str, ...]]:
    """Replace ``stream.run`` with a recorder answering ``results`` in order."""
    seen: list[tuple[str, ...]] = []
    index = 0

    def run(argv: Sequence[str], **_kwargs: object) -> process.Completed:
        """Record one argv and answer the next canned result."""
        nonlocal index
        seen.append(tuple(argv))
        result = results[min(index, len(results) - 1)]
        index += 1
        return result

    monkeypatch.setattr(scheduled_tasks.stream, "run", run)
    return seen


def test_escape_doubles_each_apostrophe() -> None:
    """An apostrophe ends a single-quoted PowerShell literal, so it doubles."""
    assert scheduled_tasks.escape("O'Brien's") == "O''Brien''s"


def test_quote_wraps_one_single_quoted_literal() -> None:
    """Quoting wraps the escaped value in the PowerShell single-quote delimiters."""
    assert scheduled_tasks.quote("O'Brien") == "'O''Brien'"


def test_logon_task_script_escapes_name_execute_and_argument() -> None:
    """Every value interpolated into the registration command is escaped."""
    script = scheduled_tasks.logon_task_script("Nucleus'O", "pw'sh.exe", "arg's")
    assert "-TaskName 'Nucleus''O'" in script
    assert "-Execute 'pw''sh.exe'" in script
    assert "-Argument 'arg''s'" in script
    assert "New-ScheduledTaskTrigger -AtLogOn" in script
    assert "-Force" in script


def test_mount_task_script_unregisters_before_registering_and_escapes(
    tmp_path: Path,
) -> None:
    """The mount task script keeps the stale-task removal order and escapes paths."""
    script = scheduled_tasks.mount_task_script(
        "Nucleus'Mount",
        tmp_path / "O'Brien" / "w.ps1",
        "\\Nucleus'Mount\\",
    )
    assert script.index("Unregister") < script.index("Register-ScheduledTask")
    assert "-TaskName 'Nucleus''Mount'" in script
    assert "-TaskPath '\\Nucleus''Mount\\'" in script
    assert "O''Brien" in script


def test_run_raises_when_powershell_exits_non_zero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failing Task Scheduler statement raises with its status and stderr."""
    seen = _record_run(monkeypatch, _completed(returncode=7, stderr="denied"))
    with pytest.raises(scheduled_tasks.ScheduledTaskError) as raised:
        scheduled_tasks.run("Unregister-ScheduledTask -TaskName 'x' -Confirm:$false")
    assert str(raised.value) == "task scheduler exited 7: denied"
    assert raised.value.returncode == 7
    assert raised.value.stderr == "denied"
    assert seen == [
        (
            process.executable("powershell"),
            "-NoProfile",
            "-Command",
            "Unregister-ScheduledTask -TaskName 'x' -Confirm:$false",
        )
    ]


def test_run_accepts_a_zero_exit(monkeypatch: pytest.MonkeyPatch) -> None:
    """A successful Task Scheduler statement returns without raising."""
    seen = _record_run(monkeypatch, _completed())
    scheduled_tasks.run("Start-ScheduledTask -TaskName 'x'")
    assert seen[0][3] == "Start-ScheduledTask -TaskName 'x'"


def test_register_runs_the_logon_task_script(monkeypatch: pytest.MonkeyPatch) -> None:
    """Registering a task sends the logon task statement through the shell."""
    seen = _record_run(monkeypatch, _completed())
    scheduled_tasks.register("Task'1", "pwsh.exe", "arg's")
    assert seen[0][3] == scheduled_tasks.logon_task_script(
        "Task'1", "pwsh.exe", "arg's"
    )


def test_unregister_and_restart_quote_the_task_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both task-name statements escape an apostrophe in the task name."""
    seen = _record_run(monkeypatch, _completed(), _completed())
    scheduled_tasks.unregister("O'Brien")
    scheduled_tasks.restart("O'Brien")
    assert seen[0][3] == (
        "Unregister-ScheduledTask -TaskName 'O''Brien' -Confirm:$false"
    )
    assert seen[1][3] == "Start-ScheduledTask -TaskName 'O''Brien'"


def test_exists_quotes_the_name_and_reads_the_presence_marker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Presence comes from the marker the probe prints for an existing task."""
    monkeypatch.setattr(scheduled_tasks, "_available", lambda: True)
    seen = _record_run(monkeypatch, _completed(stdout="present\n"))
    assert scheduled_tasks.exists("O'Brien") is True
    assert "-TaskName 'O''Brien'" in seen[0][3]
    assert "-ErrorAction SilentlyContinue" in seen[0][3]


def test_exists_and_state_answer_none_without_powershell(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A host without PowerShell has no Task Scheduler tasks to report."""
    monkeypatch.setattr(scheduled_tasks, "_available", lambda: False)

    def forbid(argv: Sequence[str], **_kwargs: object) -> process.Completed:
        """Fail if a probe tries to spawn PowerShell on this host."""
        raise RuntimeError(f"unexpected spawn: {argv!r}")

    monkeypatch.setattr(scheduled_tasks.stream, "run", forbid)
    assert scheduled_tasks.exists("Task") is False
    assert scheduled_tasks.state("Task") is None


def test_state_returns_none_when_the_task_is_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A probe without the presence marker reports no registered task."""
    monkeypatch.setattr(scheduled_tasks, "_available", lambda: True)
    _record_run(monkeypatch, _completed(stdout=""))
    assert scheduled_tasks.state("Missing") is None


def test_state_reads_the_running_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    """A present task asks the scheduler for its state and records Running."""
    monkeypatch.setattr(scheduled_tasks, "_available", lambda: True)
    seen = _record_run(
        monkeypatch,
        _completed(stdout="present"),
        _completed(stdout="Running"),
    )
    assert scheduled_tasks.state("Job") == user_services.TaskState(running=True)
    assert len(seen) == 2
    assert ".State" in seen[1][3]


def test_live_tasks_delegates_every_operation(monkeypatch: pytest.MonkeyPatch) -> None:
    """The live scheduler calls the module operations for every protocol method."""
    calls: list[tuple[str, ...]] = []

    def existing(name: str, **kwargs: object) -> user_services.TaskState:
        """Record the lookup and answer a running task."""
        calls.append(("existing", name))
        return user_services.TaskState(running=True)

    def unregister(name: str, **kwargs: object) -> None:
        """Record the removal."""
        calls.append(("unregister", name))

    def register(name: str, execute: str, argument: str, **kwargs: object) -> None:
        """Record the registration."""
        calls.append(("register", name, execute, argument))

    def restart(name: str, **kwargs: object) -> None:
        """Record the restart."""
        calls.append(("restart", name))

    monkeypatch.setattr(scheduled_tasks, "state", existing)
    monkeypatch.setattr(scheduled_tasks, "unregister", unregister)
    monkeypatch.setattr(scheduled_tasks, "register", register)
    monkeypatch.setattr(scheduled_tasks, "restart", restart)
    tasks = scheduled_tasks.LiveTasks()
    assert tasks.existing("Job") == user_services.TaskState(running=True)
    tasks.unregister("Job")
    tasks.register("Job", "pwsh.exe", "args")
    tasks.restart("Job")
    assert calls == [
        ("existing", "Job"),
        ("unregister", "Job"),
        ("register", "Job", "pwsh.exe", "args"),
        ("restart", "Job"),
    ]
