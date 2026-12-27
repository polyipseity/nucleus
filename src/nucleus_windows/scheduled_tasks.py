"""The one reusable adapter for Windows Task Scheduler operations.

Every scheduled-task operation the Windows Python layer performs drives the
Task Scheduler cmdlets through PowerShell. This module owns the single-quote
escaping, the registration scripts, and the non-zero failure check, so callers
share one escaping rule and one failure shape. :class:`LiveTasks` is the live
implementation of :class:`nucleus_windows.user_services.Tasks`.
"""

import shutil
import sys
from pathlib import Path

from nucleus.core import process, stream
from nucleus_windows import user_services

"""Public API of this module."""
__all__ = (
    "LiveTasks",
    "ScheduledTaskError",
    "escape",
    "exists",
    "logon_task_script",
    "mount_task_script",
    "quote",
    "register",
    "restart",
    "run",
    "state",
    "unregister",
)

"""The label every Task Scheduler child line carries."""
_LABEL = "scheduled-tasks"


class ScheduledTaskError(RuntimeError):
    """A Task Scheduler PowerShell statement that exited non-zero."""

    def __init__(self, returncode: int, stderr: str) -> None:
        """Record the failing status and error stream in one message."""
        super().__init__(f"task scheduler exited {returncode}: {stderr}")
        self.returncode = returncode
        self.stderr = stderr


def escape(value: str) -> str:
    """Return ``value`` escaped for the inside of a single-quoted PowerShell literal."""
    return value.replace("'", "''")


def quote(value: str) -> str:
    """Return ``value`` as one single-quoted PowerShell literal."""
    return "'" + escape(value) + "'"


def logon_task_script(name: str, execute: str, argument: str) -> str:
    """Return the statement that registers one logon task under ``name``."""
    return (
        f"Register-ScheduledTask -TaskName {quote(name)} -Action (New-ScheduledTaskAction "
        f"-Execute {quote(execute)} -Argument {quote(argument)}) "
        f"-Trigger (New-ScheduledTaskTrigger -AtLogOn) "
        f"-Settings (New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries "
        f"-DontStopIfGoingOnBatteries -StartWhenAvailable) -Force"
    )


def mount_task_script(name: str, wrapper_path: Path, task_path: str) -> str:
    """Return the program that registers one cloud mount's logon task.

    The settings keep restart on failure as defence in depth for a dead wrapper
    process, bounded so a broken install cannot restart forever, and an unlimited
    execution time so the supervisor loop is never killed.
    """
    user = (
        'if ($env:USERDOMAIN) { "$env:USERDOMAIN\\$env:USERNAME" } '
        "else { $env:USERNAME }"
    )
    argument = (
        "-WindowStyle Hidden -NoLogo -ExecutionPolicy Bypass -NoProfile -File "
        f'"{wrapper_path}"'
    )
    action = (
        "$action = New-ScheduledTaskAction -Execute "
        f"{quote('pwsh.exe')} -Argument {quote(argument)}"
    )
    return "; ".join(
        (
            action,
            f"$userId = {user}",
            "$trigger = New-ScheduledTaskTrigger -AtLogOn -User $userId",
            (
                "$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries "
                "-DontStopIfGoingOnBatteries -StartWhenAvailable -RestartCount 10 "
                "-RestartInterval (New-TimeSpan -Minutes 1) "
                "-ExecutionTimeLimit ([TimeSpan]::Zero)"
            ),
            "$principal = New-ScheduledTaskPrincipal -UserId $userId -RunLevel Limited",
            (
                f"Get-ScheduledTask -TaskName {quote(name)} "
                f"-TaskPath {quote(task_path)} "
                "| Unregister-ScheduledTask -Confirm:$false"
            ),
            (
                f"Register-ScheduledTask -TaskName {quote(name)} "
                f"-TaskPath {quote(task_path)} "
                "-Action $action -Trigger $trigger -Settings $settings "
                "-Principal $principal -Force > $null"
            ),
        )
    )


def _command(script: str) -> tuple[str, str, str, str]:
    """Return the PowerShell argv that runs one Task Scheduler statement."""
    return (process.executable("powershell"), "-NoProfile", "-Command", script)


def run(
    script: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> None:
    """Run one Task Scheduler statement, failing when it exits non-zero.

    Raises:
        ScheduledTaskError: When PowerShell exits non-zero.
    """
    completed = stream.run(
        _command(script),
        display=stream.Display.LIVE,
        label=_LABEL,
        out=sys.stderr,
        err=sys.stderr,
        check=False,
        report=report,
        stage=stage,
    )
    if not completed.ok:
        raise ScheduledTaskError(completed.returncode, completed.stderr)


def _probe(
    script: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> process.Completed:
    """Run one read-only Task Scheduler probe without raising on a non-zero exit."""
    return stream.run(
        _command(script),
        display=stream.Display.LIVE,
        label=_LABEL,
        out=sys.stderr,
        err=sys.stderr,
        check=False,
        report=report,
        stage=stage,
    )


def _available() -> bool:
    """Answer whether PowerShell is present to run the Task Scheduler cmdlets."""
    return shutil.which(process.executable("powershell")) is not None


def _present(
    name: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> bool:
    """Answer whether the scheduler knows ``name`` without failing when absent."""
    if not _available():
        return False
    completed = _probe(
        f"if (Get-ScheduledTask -TaskName {quote(name)} -ErrorAction SilentlyContinue) "
        "{ 'present' }",
        report=report,
        stage=stage,
    )
    return completed.ok and "present" in completed.stdout


def exists(
    name: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> bool:
    """Answer whether Task Scheduler knows ``name``.

    Only Windows has Task Scheduler, so anywhere else the answer is that no such
    task exists rather than a failure.
    """
    return _present(name, report=report, stage=stage)


def state(
    name: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> user_services.TaskState | None:
    """Return the live task's state, or ``None`` when it is not registered."""
    if not _present(name, report=report, stage=stage):
        return None
    completed = _probe(
        f"(Get-ScheduledTask -TaskName {quote(name)} "
        "-ErrorAction SilentlyContinue).State",
        report=report,
        stage=stage,
    )
    return user_services.TaskState(running="Running" in completed.stdout)


def register(
    name: str,
    execute: str,
    argument: str,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Register ``name`` to run ``execute`` with ``argument`` at logon."""
    run(logon_task_script(name, execute, argument), report=report, stage=stage)


def unregister(
    name: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> None:
    """Remove the registered task ``name``."""
    run(
        f"Unregister-ScheduledTask -TaskName {quote(name)} -Confirm:$false",
        report=report,
        stage=stage,
    )


def restart(
    name: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> None:
    """Start the newly registered task ``name``."""
    run(f"Start-ScheduledTask -TaskName {quote(name)}", report=report, stage=stage)


class LiveTasks:
    """Drive the Windows scheduling cmdlets for :class:`user_services.Tasks`."""

    def existing(
        self, name: str, *, report: stream.Report | None = None, stage: str = "rebuild"
    ) -> user_services.TaskState | None:
        """Return the live task's state, or ``None`` when it is not registered."""
        return state(name, report=report, stage=stage)

    def unregister(
        self, name: str, *, report: stream.Report | None = None, stage: str = "rebuild"
    ) -> None:
        """Remove the registered task ``name``."""
        unregister(name, report=report, stage=stage)

    def register(
        self,
        name: str,
        execute: str,
        argument: str,
        *,
        report: stream.Report | None = None,
        stage: str = "rebuild",
    ) -> None:
        """Register ``name`` to run ``execute`` with ``argument`` at logon."""
        register(name, execute, argument, report=report, stage=stage)

    def restart(
        self, name: str, *, report: stream.Report | None = None, stage: str = "rebuild"
    ) -> None:
        """Start the newly registered task ``name``."""
        restart(name, report=report, stage=stage)
