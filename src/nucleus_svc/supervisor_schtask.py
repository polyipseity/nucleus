"""The Task Scheduler supervisor adapter for Windows scheduled tasks.

The service watchdog chooses one adapter per service kind and then probes and
repairs every service of that kind through the same eight functions, so no rule
body branches on the kind. This is the adapter for the services Windows keeps
alive as scheduled tasks (the cloud mounts, CamillaDSP, and the watchdog
itself): ``AtLogOn``/``AtStartup`` triggers plus an internal run loop make the
task a persistent daemon, and the watchdog supplies the liveness and repair
duty on top of it.

``target`` is the folder-qualified task id the watchdog holds, such as
``\\NucleusCloudMount\\NucleusCloudMount-iCloud``; the adapter splits it into the
task path and name the ``ScheduledTasks`` cmdlets take. A task the user disabled
is explicit intent, so it reports as not enabled and the watchdog skips it
instead of starting it again. The scheduler exposes no restart counter, so the
generation token is the task's last run time in unix seconds, which advances on
every start and is only required to change, not to increase.

Each Windows-only side effect -- the task read, the run-info read, and the two
state changes -- sits behind one function, so the registration, liveness, and
generation rules stay testable on a host where the ``ScheduledTasks`` cmdlets
cannot be resolved.
"""

import sys
import time
from dataclasses import dataclass

from nucleus.core import process, stream
from nucleus.core.identity import SVC

"""Public API of this module."""
__all__ = (
    "enabled",
    "generation",
    "kind",
    "last_exit",
    "live",
    "repair",
    "start",
    "stop",
)

"""The kind identifier the watchdog's adapter table looks up."""
_KIND = "schtask"

"""The state a registered task reports while it runs, compared case-insensitively."""
_RUNNING_STATE = "running"

"""The root folder, which a task id without a separator is split into."""
_ROOT_PATH = "\\"

"""How long ``repair`` waits between its stop and its start, in seconds."""
_REPAIR_DELAY_SECONDS = 1

"""The read that answers a task's enabled flag and state, and nothing when unregistered."""
_TASK_SCRIPT = """
$task = Get-ScheduledTask -TaskPath __PATH__ -TaskName __NAME__ -ErrorAction SilentlyContinue
if ($null -eq $task) {
    ''
} else {
    [string]$task.Settings.Enabled + ' ' + [string]$task.State
}
"""

"""The read that answers a task's generation token and last result, or nothing when unregistered."""
_INFO_SCRIPT = """
$info = Get-ScheduledTaskInfo -TaskPath __PATH__ -TaskName __NAME__ -ErrorAction SilentlyContinue
if ($null -eq $info) {
    ''
} else {
    $lastRun = $info.LastRunTime
    if ($null -eq $lastRun -or $lastRun -eq [datetime]::MinValue) {
        $generation = [long]0
    } else {
        $generation = [long]([DateTimeOffset]::new($lastRun).ToUnixTimeSeconds())
    }
    [string]$generation + ' ' + [string]$info.LastTaskResult
}
"""

"""The PowerShell that starts one task and fails when the scheduler refuses."""
_START_SCRIPT = (
    "Start-ScheduledTask -TaskPath __PATH__ -TaskName __NAME__ -ErrorAction Stop"
)

"""The PowerShell that stops one task, discarding a refusal."""
_STOP_SCRIPT = (
    "Stop-ScheduledTask -TaskPath __PATH__ -TaskName __NAME__ "
    "-ErrorAction SilentlyContinue"
)


@dataclass(frozen=True, slots=True)
class _Task:
    """The two fields of a registered task this adapter reads."""

    enabled: bool
    state: str


@dataclass(frozen=True, slots=True)
class _Info:
    """The two fields of a task's run info this adapter reads."""

    generation: int
    last_result: int


def kind() -> str:
    """Return this adapter's kind identifier, ``schtask``."""
    return _KIND


def enabled(target: str) -> bool:
    """Return whether ``target`` exists and is allowed to run.

    A task the user disabled is explicit intent, so it reports as not enabled
    and the watchdog skips it. An unregistered task is an expected state too,
    and reads as not enabled.
    """
    task = _read_task(target)
    return task is not None and task.enabled


def live(target: str) -> bool:
    """Return whether ``target`` is running, treating an unregistered id as not live."""
    task = _read_task(target)
    return task is not None and task.state.casefold() == _RUNNING_STATE


def generation(target: str) -> int:
    """Return a token that changes whenever ``target`` starts a new run.

    The token is the task's last run time in unix seconds, which advances on
    every start. A task with no run yet, or one the scheduler does not know,
    answers zero.
    """
    info = _read_info(target)
    return 0 if info is None else info.generation


def last_exit(target: str) -> int:
    """Return the last result code of ``target``, or zero when unregistered."""
    info = _read_info(target)
    return 0 if info is None else info.last_result


def start(target: str) -> None:
    """Start ``target``, raising when the scheduler refuses."""
    path, name = _split_target(target)
    _start(path, name)


def stop(target: str) -> None:
    """Stop ``target``, ignoring a refusal.

    A stop racing an already-stopped task is not a convergence failure, so a
    refused stop is ignored.
    """
    path, name = _split_target(target)
    _stop(path, name)


def repair(target: str) -> None:
    """Restart ``target`` so it picks up a clean supervisor state."""
    path, name = _split_target(target)
    _stop(path, name)
    time.sleep(_REPAIR_DELAY_SECONDS)
    _start(path, name)


def _split_target(target: str) -> tuple[str, str]:
    """Split a folder-qualified task id into its task path and task name.

    A task in the root folder has no separator, so the path falls back to ``\\``
    and the whole id is the name. An id that starts with the separator has an
    empty path before it, which is the root folder as well.
    """
    index = target.rfind("\\")
    if index < 0:
        return _ROOT_PATH, target
    path = target[:index] or _ROOT_PATH
    return path, target[index + 1 :]


def _read_task(target: str) -> _Task | None:
    """Return the enabled flag and state of ``target``, or ``None`` when unregistered.

    WHY one function: ``Get-ScheduledTask`` exists only live on Windows, so the
    registration and liveness rules read the task through this one spawn and
    stay testable where the cmdlet cannot be resolved.
    """
    path, name = _split_target(target)
    reported = _powershell(
        _TASK_SCRIPT.replace("__PATH__", _quote(path)).replace("__NAME__", _quote(name))
    )
    flag, _, state = reported.strip().partition(" ")
    if not flag:
        return None
    return _Task(enabled=flag.casefold() == "true", state=state)


def _read_info(target: str) -> _Info | None:
    """Return the generation token and last result of ``target``, or ``None`` when unregistered.

    WHY one function: ``Get-ScheduledTaskInfo`` exists only live on Windows, and
    keeping the spawn here leaves both probe rules testable off Windows.
    """
    path, name = _split_target(target)
    reported = _powershell(
        _INFO_SCRIPT.replace("__PATH__", _quote(path)).replace("__NAME__", _quote(name))
    )
    token, _, last_result = reported.strip().partition(" ")
    if not token:
        return None
    return _Info(generation=int(token), last_result=int(last_result))


def _start(path: str, name: str) -> None:
    """Start the task ``name`` in ``path``, raising when the scheduler refuses.

    WHY one function: ``Start-ScheduledTask`` exists only inside a PowerShell
    session, which this process does not have, so the spawn is isolated here.
    """
    _powershell(
        _START_SCRIPT.replace("__PATH__", _quote(path)).replace(
            "__NAME__", _quote(name)
        )
    )


def _stop(path: str, name: str) -> None:
    """Stop the task ``name`` in ``path`` and discard both streams.

    WHY one function: ``Stop-ScheduledTask`` exists only inside a PowerShell
    session, and a refusal is deliberately unread here.
    """
    _powershell(
        _STOP_SCRIPT.replace("__PATH__", _quote(path)).replace(
            "__NAME__", _quote(name)
        ),
        check=False,
    )


def _powershell(script: str, *, check: bool = True) -> str:
    """Run one PowerShell program and return its captured stdout.

    ``check`` raises :class:`nucleus.core.process.CommandFailed` on a non-zero
    exit, so a start the scheduler refuses fails the repair.
    """
    completed = stream.run(
        (process.executable("powershell"), "-NoProfile", "-Command", script),
        display=stream.Display.LIVE,
        label=SVC.name,
        out=sys.stderr,
        err=sys.stderr,
        check=check,
    )
    return completed.stdout


def _quote(value: str) -> str:
    """Quote ``value`` for a single-quoted PowerShell string."""
    return "'" + value.replace("'", "''") + "'"
