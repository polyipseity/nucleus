"""Clearing and repairing enable gates for registry-managed Windows services.

The enable pass runs before DSC and sets the registry's enable state without
starting anything. The
repair pass runs after DSC and the service ``Sync-*`` steps and acts only on
targets the enable pass cleared that are still not loaded. Both passes resolve
instances through :mod:`nucleus_svc.service_instance`, so a prefix-match
entry expands into live instances exactly once, here.

Each Windows-only side effect -- the two gate clears, the two loaded-state
probes, the CIM read, and the create-or-update-and-start repair -- sits behind
one function. The substituted-runner tests prove that each pass emits the exact
PowerShell program and never starts a service from the enable pass; executing
those programs against SCM and the Task Scheduler happens only on Windows in the
elevated apply, so no non-Windows run claims the cmdlets succeeded.
"""

import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, process, services, stream
from nucleus.core.jsonio import JSON
from nucleus_svc import entries, service_instance

"""Public API of this module."""
__all__ = (
    "ManagedServiceError",
    "enable_managed_service_set",
    "repair_managed_service_set",
)

"""The host-entry type SCM owns the enable gate for.

WHY the separate native arm: a ``windows-native`` service lives in the Windows
Service Control Manager, so its gate is ``Set-Service`` and its repair reads the
SCM/CIM registration. Scheduled tasks, HKCU Run values, and omitted services
have different carriers and no SCM gate, so each keeps its own arm.
"""
_NATIVE_TYPE = "windows-native"

"""The host-entry type whose carrier has no enable gate and no loaded state."""
_USER_AUTOSTART_TYPE = "windows-user-autostart"

"""The host-entry type that says the host does not run the service at all."""
_OMITTED_TYPE = "omitted"

"""The root task folder, which an id without a separator is split into."""
_ROOT_PATH = "\\"

"""The status a native service reports while it runs, compared case-insensitively."""
_RUNNING_STATUS = "Running"

"""The start type that marks a native service as disabled, compared case-insensitively."""
_DISABLED_START_TYPE = "Disabled"

"""The supervisor messages that mean the probed target does not exist."""
_NOT_LOADED = re.compile(r"(?i)cannot find|not found|does not exist|no service found")

"""The read that answers a native service's status and start type, and nothing when absent."""
_SCM_PROBE_SCRIPT = """
$service = Get-Service -Name __NAME__ -ErrorAction Stop
if ($null -eq $service) {
    ''
} else {
    [string]$service.Status + ' ' + [string]$service.StartType
}
"""

"""The read that answers a scheduled task's enabled flag, and nothing when unregistered."""
_TASK_PROBE_SCRIPT = """
$task = Get-ScheduledTask -TaskPath __PATH__ -TaskName __NAME__ -ErrorAction SilentlyContinue
if ($null -eq $task) {
    ''
} else {
    [string]$task.Settings.Enabled
}
"""

"""The read that answers the registered command line of a native service."""
_CIM_SCRIPT = """
$service = Get-CimInstance -ClassName Win32_Service -Filter "Name=__NAME__" -ErrorAction Stop
if ($null -eq $service) { '' } else { [string]$service.PathName }
"""

"""The PowerShell that clears a native service's enable gate without starting it."""
_SET_STARTUP_SCRIPT = (
    "Set-Service -Name __NAME__ -StartupType Automatic -ErrorAction Stop"
)

"""The PowerShell that clears a scheduled task's enable gate without starting it."""
_ENABLE_TASK_SCRIPT = (
    "Enable-ScheduledTask -TaskPath __PATH__ -TaskName __NAME__ -ErrorAction Stop"
)

"""The create-or-update-and-start of ``Set-NucleusService``, with its stop first."""
_SET_SERVICE_SCRIPT = """
$existing = Get-Service -Name __NAME__ -ErrorAction SilentlyContinue
if ($null -eq $existing) {
    sc.exe create __NAME__ binPath= __BINARY__ start= Automatic DisplayName= __DISPLAY__ > $null
} else {
    if ($existing.Status -ne 'Stopped') {
        Stop-Service -Name __NAME__ -Force
    }
    sc.exe config __NAME__ binPath= __BINARY__ start= Automatic > $null
}
Start-Service -Name __NAME__
"""


class ManagedServiceError(RuntimeError):
    """A managed-service pass the registry or a Windows probe refused."""


@dataclass(frozen=True, slots=True)
class _Entry:
    """One host-filtered registry entry: the name to show and the host's own row."""

    display_name: str
    host_entry: Mapping[str, JSON]


@dataclass(frozen=True, slots=True)
class _Row:
    """One live target: a registry entry or one instance a prefix-match entry expands to."""

    display_name: str
    host_entry: Mapping[str, JSON]
    instance_id: str


def enable_managed_service_set(
    registry_path: Path,
    host_key: str,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> tuple[str, ...]:
    """Clear the enable gate of every live registry target on ``host_key``.

    A native service gets StartupType Automatic and a scheduled task is enabled.
    A user autostart row has no enable gate and is returned without a change. No
    target is started here. The returned ids are the targets this pass cleared,
    which is the list :func:`repair_managed_service_set` considers after
    convergence.
    """
    rows = _rows(
        registry_path, host_key, "Enable-ManagedServiceSet", report=report, stage=stage
    )
    cleared: list[str] = []
    for row in rows:
        _clear_gate(row, report=report, stage=stage)
        cleared.append(row.instance_id)
    return tuple(sorted(set(cleared)))


def repair_managed_service_set(
    registry_path: Path,
    host_key: str,
    targets: Sequence[str],
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Repair only the ``targets`` that are still not loaded after convergence.

    A native service goes through the create-or-update-and-start helper, which
    registers it if SCM has no definition and starts it either way. A scheduled
    task that re-registration left disabled is enabled. Each target is acted on
    at most once, and a failed loaded-state probe raises before any target is
    touched. A target the registry does not expand to a live instance raises
    rather than being skipped.
    """
    rows = _rows(
        registry_path, host_key, "Repair-ManagedServiceSet", report=report, stage=stage
    )
    rows_by_id = {row.instance_id: row for row in rows}

    seen: set[str] = set()
    for target in targets:
        if not target.strip():
            continue
        if target in seen:
            continue
        seen.add(target)
        row = rows_by_id.get(target)
        if row is None:
            raise ManagedServiceError(
                f"Repair-ManagedServiceSet: no live registry target for '{target}'"
            )
        _repair_row(row, target, report=report, stage=stage)


def _rows(
    registry_path: Path,
    host_key: str,
    caller: str,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> tuple[_Row, ...]:
    """Read the registry at ``registry_path`` and expand ``host_key``'s live targets."""
    if not registry_path.is_file():
        raise ManagedServiceError(f"{caller}: registry not found at '{registry_path}'")
    return _service_rows(
        _host_service_entries(_document(registry_path), host_key),
        report=report,
        stage=stage,
    )


def _document(registry_path: Path) -> Mapping[str, JSON]:
    """Read the registry document; a document that is not an object filters to nothing."""
    # WHY: only an object carries entries, so any other document produces no
    # entries at all.
    document = _object(jsonio.read(registry_path))
    return document if document is not None else dict[str, JSON]()


def _host_service_entries(
    registry_raw: Mapping[str, JSON], host_key: str
) -> dict[str, _Entry]:
    """Filter a raw services registry down to one host's managed entries.

    Entries without a host row and entries whose host type is omitted are
    dropped, as are host rows that are not objects.
    """
    entries: dict[str, _Entry] = {}
    for key, value in registry_raw.items():
        entry = _object(value)
        if entry is None:
            continue
        if "hosts" not in entry:
            continue
        hosts = _object(entry.get("hosts"))
        if hosts is None or host_key not in hosts:
            continue

        host_entry = _object(hosts.get(host_key))
        if host_entry is None:
            continue
        if host_entry.get("type") == _OMITTED_TYPE:
            continue

        # WHY: an absent display name falls back to the registry key, while one
        # present but null keeps the empty string.
        entries[key] = _Entry(
            display_name=(
                _text(entry.get("displayName")) if "displayName" in entry else key
            ),
            host_entry=host_entry,
        )
    return entries


def _service_rows(
    registry: Mapping[str, _Entry],
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> tuple[_Row, ...]:
    """Expand filtered registry entries into live service rows, ordered by registry key.

    A prefix-match entry contributes one row per live supervisor instance, so
    its display name carries the instance suffix. Configured-only ids are
    intentionally absent: no enable or repair verb may touch an instance that is
    not loaded.
    """
    rows: list[_Row] = []
    for key in sorted(registry):
        entry = registry[key]
        host_entry = entry.host_entry
        if bool(host_entry.get("prefixMatch")):
            for instance in service_instance.prefix_instance_list(
                host_entry, report=report, stage=stage
            ):
                suffix = services.instance_suffix(host_entry, instance)
                rows.append(
                    _Row(
                        display_name=f"{entry.display_name} ({suffix})",
                        host_entry=service_instance.instance_host_entry(
                            host_entry, instance
                        ),
                        instance_id=instance,
                    )
                )
            continue
        rows.append(
            _Row(
                display_name=entry.display_name,
                host_entry=host_entry,
                instance_id=key,
            )
        )
    return tuple(rows)


def _clear_gate(
    row: _Row, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> None:
    """Clear the enable gate of one live row, refusing a type that has neither gate."""
    svc_type = _text(row.host_entry.get("type"))
    if svc_type == _NATIVE_TYPE:
        _set_startup_automatic(
            _text(row.host_entry.get("service")), report=report, stage=stage
        )
        return
    if svc_type == entries.SCHEDULED_TASK_TYPE:
        path, name = _split_target(_text(row.host_entry.get("taskPath")))
        _enable_scheduled_task(path, name, report=report, stage=stage)
        return
    if svc_type == _USER_AUTOSTART_TYPE:
        # WHY: the HKCU Run value has no SCM or scheduler enable gate. The user
        # activation step owns this carrier, so there is nothing to clear here.
        return
    raise ManagedServiceError(
        f"Enable-ManagedServiceSet: unsupported type '{svc_type}' for {row.instance_id}"
    )


def _repair_row(
    row: _Row,
    target: str,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Repair one row that is still not loaded, refusing a type it cannot act on."""
    host_entry = row.host_entry
    svc_type = _text(host_entry.get("type"))
    if svc_type == _NATIVE_TYPE:
        name = _text(host_entry.get("service"))
        if _scm_loaded(name, report=report, stage=stage):
            return
        # WHY: bootstrap falls back to the registered command line so repair can
        # recreate a registration SCM lost, and refuses when there is no line.
        binary_path = _text(host_entry.get("binaryPath"))
        if not binary_path.strip():
            binary_path = _scm_binary_path(name, report=report, stage=stage) or ""
        if not binary_path.strip():
            raise ManagedServiceError(
                f"Repair-ManagedServiceSet: no SCM definition for '{target}', "
                "cannot bootstrap without a binary path"
            )
        _set_service(name, binary_path, row.display_name, report=report, stage=stage)
        return
    if svc_type == entries.SCHEDULED_TASK_TYPE:
        path, name = _split_target(_text(host_entry.get("taskPath")))
        enabled = _task_enabled(path, name, report=report, stage=stage)
        if bool(enabled):
            return
        _enable_scheduled_task(path, name, report=report, stage=stage)
        return
    if svc_type == _USER_AUTOSTART_TYPE:
        # WHY: the HKCU Run value is written before logon, so it has no loaded
        # state for the post-apply repair pass to probe or restart.
        return
    raise ManagedServiceError(
        f"Repair-ManagedServiceSet: unsupported type '{svc_type}' for {target}"
    )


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


def _scm_loaded(
    name: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> bool:
    """Report whether ``name`` is registered, enabled, and running.

    A clear not-found probe reports not loaded so repair can bootstrap the
    service; any other probe failure raises instead.
    """
    completed = _powershell(
        _SCM_PROBE_SCRIPT.replace("__NAME__", _quote(name)), report=report, stage=stage
    )
    if not completed.ok:
        message = completed.stderr.strip()
        if _not_loaded(message):
            return False
        raise ManagedServiceError(f"loaded-state probe for {name} failed: {message}")
    status, _, start_type = completed.stdout.strip().partition(" ")
    if not status:
        return False
    return (
        status.casefold() == _RUNNING_STATUS.casefold()
        and start_type.casefold() != _DISABLED_START_TYPE.casefold()
    )


def _task_enabled(
    path: str, name: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> bool | None:
    """Report whether the task ``name`` in ``path`` is enabled, or ``None`` when unregistered.

    An unregistered task is an expected answer, so the probe silences the
    scheduler error and a null result means absence. A terminating probe failure
    still raises.
    """
    script = _TASK_PROBE_SCRIPT.replace("__PATH__", _quote(path)).replace(
        "__NAME__", _quote(name)
    )
    completed = _powershell(script, report=report, stage=stage)
    if not completed.ok:
        raise ManagedServiceError(
            f"loaded-state probe for {name} failed: {completed.stderr.strip()}"
        )
    flag = completed.stdout.strip()
    if not flag:
        return None
    return flag.casefold() == "true"


def _scm_binary_path(
    name: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> str | None:
    """Return the registered command line of ``name``, or ``None`` when SCM has no registration.

    A failed CIM read raises so repair never creates a service with an empty
    command line.
    """
    completed = _powershell(
        _CIM_SCRIPT.replace("__NAME__", _quote(name)), report=report, stage=stage
    )
    if not completed.ok:
        raise ManagedServiceError(
            f"could not read the SCM definition of {name}: {completed.stderr.strip()}"
        )
    reported = completed.stdout.strip()
    return reported or None


def _set_startup_automatic(
    name: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> None:
    """Set a native service's startup type to Automatic without starting it.

    WHY one function: ``Set-Service`` exists only inside a PowerShell session,
    which this process does not have, so the spawn is isolated here.
    """
    _powershell(
        _SET_STARTUP_SCRIPT.replace("__NAME__", _quote(name)),
        report=report,
        stage=stage,
    )


def _enable_scheduled_task(
    path: str, name: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> None:
    """Enable the scheduled task ``name`` in ``path`` without starting it.

    WHY one function: ``Enable-ScheduledTask`` exists only inside a PowerShell
    session, so the spawn is isolated here.
    """
    script = _ENABLE_TASK_SCRIPT.replace("__PATH__", _quote(path)).replace(
        "__NAME__", _quote(name)
    )
    _powershell(script, report=report, stage=stage)


def _set_service(
    name: str,
    binary_path: str,
    display_name: str,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Create or update the service ``name`` and start it.

    WHY one function: the create-or-update-and-start sequence is ``sc.exe`` plus
    the ``Get-Service``, ``Stop-Service``, and ``Start-Service`` cmdlets, none of
    which this process can call outside a PowerShell session.
    """
    script = (
        _SET_SERVICE_SCRIPT.replace("__NAME__", _quote(name))
        .replace("__BINARY__", _quote(binary_path))
        .replace("__DISPLAY__", _quote(display_name))
    )
    _powershell(script, report=report, stage=stage)


def _not_loaded(message: str) -> bool:
    """Report whether a supervisor probe error says the target does not exist.

    Only a clear not-found error means not loaded; access denied or a transient
    probe failure must reach the caller as an error. A child process reports
    not-found only in its message, so the message pattern carries both cases.
    """
    return _NOT_LOADED.search(message) is not None


def _powershell(
    script: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> process.Completed:
    """Run one PowerShell program and return its captured result.

    A non-zero exit is returned rather than raised, because the probes read the
    failure text to tell a missing target from a real fault.
    """
    return stream.run(
        (process.executable("powershell"), "-NoProfile", "-Command", script),
        display=stream.Display.LIVE,
        label="managed-services",
        out=sys.stderr,
        err=sys.stderr,
        check=False,
        report=report,
        stage=stage,
    )


def _quote(value: str) -> str:
    """Quote ``value`` for a single-quoted PowerShell string."""
    return "'" + value.replace("'", "''") + "'"


def _text(value: JSON) -> str:
    """Return ``value`` as a string, empty for ``None``."""
    if value is None:
        return ""
    return value if isinstance(value, str) else str(value)


def _object(value: JSON) -> Mapping[str, JSON] | None:
    """Return ``value`` as a string-keyed object, or ``None`` when it is not one."""
    if not isinstance(value, Mapping):
        return None
    # WHY the cast: the recursive `JSON` alias loses its type arguments.
    return cast("Mapping[str, JSON]", value)
