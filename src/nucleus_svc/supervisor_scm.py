"""The SCM supervisor adapter for native Windows services.

The service watchdog chooses one adapter per service kind and then probes and
repairs every service of that kind through the same eight functions, so no rule
body branches on the kind. This is the adapter for native Windows services
(Caddy, LiteLLM, Ollama, the OpenSSH pair), which SCM itself keeps alive: the
watchdog only observes liveness and hands a broken service here to restart.

``target`` is the SCM service name. SCM exposes neither a restart counter nor a
last exit code, so the generation token is the service process id, which changes
on every restart, and the exit probe always reports zero. Loop detection reads
the restart history in the unified health record instead
(:mod:`nucleus_svc.health_records`).

Each Windows-only side effect -- the ``Get-Service`` read, the
``Get-CimInstance`` process lookup, and the two state changes -- sits behind one
function, so the registration, liveness, and generation rules stay testable on a
host where the service cmdlets cannot be resolved.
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
_KIND = "scm"

"""The start type that marks a disabled service; SCM compares it case-insensitively."""
_DISABLED_START_TYPE = "disabled"

"""The status a registered service reports while it runs, compared case-insensitively."""
_RUNNING_STATUS = "running"

"""How long ``repair`` waits between its stop and its start, in seconds."""
_REPAIR_DELAY_SECONDS = 1

"""The read that answers a service's status and start type, and nothing when unregistered."""
_SERVICE_SCRIPT = """
$service = Get-Service -Name __NAME__ -ErrorAction SilentlyContinue
if ($null -eq $service) {
    ''
} else {
    [string]$service.Status + ' ' + [string]$service.StartType
}
"""

"""The read that answers a service's process id, and nothing when unregistered."""
_PROCESS_SCRIPT = """
$service = Get-CimInstance -ClassName Win32_Service -Filter "Name=__NAME__" -ErrorAction SilentlyContinue
if ($null -eq $service) { '' } else { [string]$service.ProcessId }
"""

"""The PowerShell that starts one service."""
_START_SCRIPT = "Start-Service -Name __NAME__"

"""The PowerShell that stops one service, ending its dependents too."""
_STOP_SCRIPT = "Stop-Service -Name __NAME__ -Force -ErrorAction SilentlyContinue"


@dataclass(frozen=True, slots=True)
class _Service:
    """The two fields of an SCM service this adapter reads."""

    status: str
    start_type: str


def kind() -> str:
    """Return this adapter's kind identifier, ``scm``."""
    return _KIND


def enabled(target: str) -> bool:
    """Return whether ``target`` exists and is allowed to start.

    A service the user set to Disabled is explicit intent, so it reports as not
    enabled and the watchdog skips it. An unregistered service is an expected
    state too, and reads as not enabled.
    """
    service = _service(target)
    return service is not None and service.start_type.casefold() != _DISABLED_START_TYPE


def live(target: str) -> bool:
    """Return whether ``target`` is running, treating an unregistered name as not live."""
    service = _service(target)
    return service is not None and service.status.casefold() == _RUNNING_STATUS


def generation(target: str) -> int:
    """Return a token that changes whenever ``target`` starts a new run.

    SCM exposes no restart counter, so the token is the service process id. The
    watchdog only needs it to change, not to increase. A blank name answers zero
    without asking SCM.
    """
    if not target.strip():
        return 0
    return _process_id(target)


def last_exit(target: str) -> int:
    """Return the last exit code of ``target``, which SCM cannot report as anything but zero.

    The EX_CONFIG (78) repair rule is a launchd concept with no SCM counterpart,
    so this probe never sends the watchdog down that path.
    """
    if not target.strip():
        return 0
    return 0


def start(target: str) -> None:
    """Start ``target``, raising when SCM refuses."""
    _start(target)


def stop(target: str) -> None:
    """Stop ``target`` and its dependents, ignoring a refusal.

    A stop racing an already-stopped service is not a convergence failure, so a
    refused stop is ignored.
    """
    _stop(target)


def repair(target: str) -> None:
    """Restart ``target`` so it picks up a clean supervisor state."""
    _stop(target)
    time.sleep(_REPAIR_DELAY_SECONDS)
    _start(target)


def _service(target: str) -> _Service | None:
    """Return the status and start type of ``target``, or ``None`` when unregistered.

    WHY one function: ``Get-Service`` exists only live on Windows, so the
    registration and liveness rules read the service through this one spawn and
    stay testable where the cmdlet cannot be resolved.
    """
    reported = _powershell(_SERVICE_SCRIPT.replace("__NAME__", _quote(target)))
    status, _, start_type = reported.strip().partition(" ")
    if not status:
        return None
    return _Service(status=status, start_type=start_type)


def _process_id(target: str) -> int:
    """Return the process id backing ``target``, or zero when it has none.

    WHY one function: the process lookup is a ``Get-CimInstance`` child that
    only Windows answers, and keeping it here leaves the generation rule
    testable off Windows.
    """
    reported = _powershell(_PROCESS_SCRIPT.replace("__NAME__", _quote(target)))
    stripped = reported.strip()
    return int(stripped) if stripped else 0


def _start(target: str) -> None:
    """Start ``target`` through ``Start-Service``, raising when SCM refuses.

    WHY one function: ``Start-Service`` exists only inside a PowerShell session,
    which this process does not have, so the spawn is isolated here.
    """
    _powershell(_START_SCRIPT.replace("__NAME__", _quote(target)))


def _stop(target: str) -> None:
    """Stop ``target`` through ``Stop-Service`` and discard both streams.

    WHY one function: ``Stop-Service`` exists only inside a PowerShell session,
    and a refusal is deliberately unread here.
    """
    _powershell(
        _STOP_SCRIPT.replace("__NAME__", _quote(target)),
        check=False,
    )


def _powershell(script: str, *, check: bool = True) -> str:
    """Run one PowerShell program and return its captured stdout.

    ``check`` raises :class:`nucleus.core.process.CommandFailed` on a non-zero
    exit, so a start SCM refuses fails the repair.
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
