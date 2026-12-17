"""Prefix-match service instance resolution, the Python form of ``Get-NucleusServiceInstance.ps1``.

A registry entry flagged ``prefixMatch`` stands in for one runtime service per
configured instance, so its concrete ids exist only at runtime. The PowerShell
module is the Windows implementation of that mapping;
:mod:`nucleus_svc.entries` carries the registry-only half of the same rules for
the POSIX hosts. Every function here
takes a host entry already resolved from ``src/modules/services.json``
(``hosts.Windows``) or a mount already resolved from the user registry, so the
registry lookup and its "service not found" answer stay with the modules that
own them.

Scheduled-task ids are folder-qualified: ``NucleusCloudMount-iCloud`` in the
``\\NucleusCloudMount`` folder has the id
``\\NucleusCloudMount\\NucleusCloudMount-iCloud``, while a root-folder task keeps
its bare name. The registry splits that id in two: ``taskPath`` is the folder and
``service`` is the task-name prefix.
"""

import os
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, process, users
from nucleus.core.jsonio import JSON

"""Public API of this module."""
__all__ = (
    "ServiceInstanceError",
    "configured_instance_list",
    "instance_host_entry",
    "instance_id",
    "instance_id_prefix",
    "instance_suffix",
    "mount_enabled",
    "prefix_instance_list",
    "scheduled_tasks",
)

"""The host whose entries this module resolves, as ``Load-UserRegistry.ps1`` fixed it."""
_HOST = "Windows"

"""The host-entry type whose ids are folder-qualified scheduled tasks."""
_SCHEDULED_TASK_TYPE = "windows-schtask"

"""The scheduler's folder separators; a task id carries exactly one of them."""
_ID_SEPARATORS = re.compile(r"[\\/]")

"""The systemd unit suffix an instance id may carry and that no suffix keeps."""
_UNIT_SUFFIX = ".service"

"""The key ``nucleus.core.users.assemble`` appends after the users themselves."""
_PRIMARY_USER = "primaryUser"


class ServiceInstanceError(RuntimeError):
    """A host entry that cannot be expanded into concrete instance ids."""


def instance_id(task_folder: str, task_name: str) -> str:
    """Return the full instance id of ``task_name`` in ``task_folder``.

    A folder that is empty, or that holds only the root separator, contributes
    nothing, so a root-folder task keeps its bare name.
    """
    folder = task_folder.rstrip("\\")
    if not folder:
        return task_name
    return f"{folder}\\{task_name}"


def instance_id_prefix(host_entry: Mapping[str, JSON]) -> str:
    """Return the full-id prefix every instance of ``host_entry`` shares.

    A scheduled-task entry declares the folder in ``taskPath`` and the
    task-name prefix in ``service``, so the id prefix combines both:
    ``\\NucleusCloudMount`` plus ``NucleusCloudMount-`` yields
    ``\\NucleusCloudMount\\NucleusCloudMount-``.
    """
    service = _text(host_entry.get("service"))
    if not service:
        raise ServiceInstanceError(
            "Get-NucleusInstanceIdPrefix: host entry has no service prefix "
            f"(type '{_text(host_entry.get('type'))}')"
        )
    return instance_id(_text(host_entry.get("taskPath")), service)


def instance_suffix(host_entry: Mapping[str, JSON], instance: str) -> str:
    """Return the per-instance suffix ``instance`` carries, which is its mount id.

    The suffix names the instance-specific runtime state, so it derives from the
    registry prefix rather than being stored separately. The unit-type suffix is
    dropped when present.
    """
    segment = cast("list[str]", _ID_SEPARATORS.split(instance))[-1]
    service = _text(host_entry.get("service"))
    if service and segment.startswith(service):
        segment = segment[len(service) :]
    return segment.removesuffix(_UNIT_SUFFIX)


def instance_host_entry(
    host_entry: Mapping[str, JSON], instance: str
) -> dict[str, JSON]:
    """Return the concrete host entry ``host_entry`` stands for at ``instance``.

    The result carries the instance id as its runtime identity and drops
    ``prefixMatch``, so status and action helpers treat it as an ordinary
    service instead of expanding it again.
    """
    entry = {key: value for key, value in host_entry.items() if key != "prefixMatch"}
    if entry.get("type") == _SCHEDULED_TASK_TYPE:
        entry["taskPath"] = instance
    else:
        entry["service"] = instance
    return entry


def prefix_instance_list(
    host_entry: Mapping[str, JSON],
    tasks: Sequence[tuple[str, str]] | None = None,
) -> tuple[str, ...]:
    """Return the live instance ids of a prefix-match entry, sorted.

    The match is an anchored literal string comparison, never a wildcard, so a
    missing or empty prefix cannot match unrelated tasks. ``tasks`` is the live
    enumeration as ``(task folder, task name)`` pairs; when it is omitted the
    scheduler is queried through :func:`scheduled_tasks`.
    """
    if "type" not in host_entry:
        raise ServiceInstanceError(
            "Get-NucleusPrefixInstanceList: host entry has no type"
        )
    svc_type = _text(host_entry.get("type"))
    if svc_type != _SCHEDULED_TASK_TYPE:
        raise ServiceInstanceError(
            f"Get-NucleusPrefixInstanceList: unsupported type '{svc_type}' "
            "for a prefix-match entry"
        )
    prefix = instance_id_prefix(host_entry)
    live = scheduled_tasks() if tasks is None else tasks
    return tuple(
        sorted(
            {
                identifier
                for folder, name in live
                if (identifier := instance_id(folder, name)).startswith(prefix)
            }
        )
    )


def mount_enabled(mount: Mapping[str, JSON]) -> bool:
    """Return whether a cloud-drive mount declaration is enabled.

    ``enable`` is optional in ``src/users/<user>/cloud-drives.json`` and
    defaults to true, so an omitted key means enabled and only an explicit
    false disables the mount. This is the single Windows definition of that
    rule, so the declared-instance filter and the catalog generator cannot
    disagree about which mounts are instantiated.
    """
    if "enable" in mount:
        return bool(mount["enable"])
    return True


def configured_instance_list(
    host_entry: Mapping[str, JSON],
    *,
    username: str | None = None,
    repo_root: Path | None = None,
) -> tuple[str, ...]:
    """Return the instance ids the user registry declares for ``host_entry``.

    A declared mount is expected to run even while its scheduled task does not
    exist, so the expected ids derive from the registry entry instead of being
    stored a second time. ``username`` selects one user record and defaults to
    every user, which is what the watchdog reconciles as SYSTEM. ``repo_root``
    defaults to ``NUCLEUS_REPO_ROOT``. Discovery only reads: it never
    registers a task.
    """
    svc_type = _text(host_entry.get("type"))
    if svc_type != _SCHEDULED_TASK_TYPE:
        raise ServiceInstanceError(
            f"Get-NucleusConfiguredInstanceList: unsupported type '{svc_type}' "
            "for a prefix-match entry"
        )
    effective = repo_root
    if effective is None or not str(effective).strip():
        # WHY: the original read the root as a string and treated a blank one as
        # unset, so a half-written variable must not resolve to the workdir.
        from_environment = os.environ.get("NUCLEUS_REPO_ROOT", "")
        effective = Path(from_environment) if from_environment.strip() else None
    if effective is None:
        raise ServiceInstanceError(
            "Get-NucleusConfiguredInstanceList: no repository root "
            "(pass -RepoRoot or set NUCLEUS_REPO_ROOT)"
        )

    # WHY: users.assemble replaces the original's Load-UserRegistry.ps1 child, so
    # the loader-existence check has no counterpart; a missing tree raises
    # RegistryError naming the root it looked in.
    registry = users.assemble(effective, _HOST)
    folder = _text(host_entry.get("taskPath"))
    prefix = _text(host_entry.get("service"))
    ids: list[str] = []
    for name, record in registry.items():
        if name == _PRIMARY_USER:
            continue
        if username is not None and username.strip() and not _same_name(name, username):
            continue
        ids.extend(_declared_ids(record, folder, prefix))
    return tuple(sorted(set(ids)))


def scheduled_tasks() -> tuple[tuple[str, str], ...]:
    """Return every registered scheduled task as its folder path and task name."""
    # WHY a PowerShell child: Get-ScheduledTask is the only live enumeration of
    # the task scheduler, and keeping it behind this one function leaves every
    # rule above testable off Windows.
    completed = process.run(
        (
            process.executable("powershell"),
            "-NoProfile",
            "-Command",
            (
                "Get-ScheduledTask | Select-Object -Property TaskPath, TaskName "
                "| ConvertTo-Json -Compress"
            ),
        ),
    )
    text = completed.stdout.strip()
    if not text:
        return ()
    parsed = jsonio.loads(text, source="Get-ScheduledTask")
    # WHY the cast: `ConvertTo-Json` emits a bare object for a single task, and the
    # recursive `JSON` alias loses its type arguments when narrowed by `isinstance`.
    records = cast("Sequence[JSON]", parsed) if isinstance(parsed, list) else (parsed,)
    tasks: list[tuple[str, str]] = []
    for record in records:
        body = _object(record)
        if body is None:
            continue
        tasks.append((_text(body.get("TaskPath")), _text(body.get("TaskName"))))
    return tuple(tasks)


def _declared_ids(record: JSON, folder: str, prefix: str) -> tuple[str, ...]:
    """Return the task ids ``record``'s cloud-drive mounts declare."""
    entry = _object(record)
    if entry is None:
        return ()
    drives = _object(entry.get("cloudDrives"))
    if drives is None:
        return ()
    mounts = drives.get("mounts")
    if not isinstance(mounts, list):
        return ()
    ids: list[str] = []
    for mount in cast("Sequence[JSON]", mounts):
        declared = _object(mount)
        # WHY: a mount with no configured remote is declared but never
        # instantiated, and the enabled test is shared with the catalog
        # generator so both agree on which mounts should exist.
        if declared is None or not mount_enabled(declared):
            continue
        if declared.get("remoteName") is None:
            continue
        ids.append(instance_id(folder, f"{prefix}{_text(declared.get('id'))}"))
    return tuple(ids)


def _same_name(left: str, right: str) -> bool:
    """Compare two user names the way the original's ``-eq`` did, case-insensitively."""
    return left.casefold() == right.casefold()


def _text(value: JSON) -> str:
    """Return ``value`` as the string PowerShell's ``[string]`` cast produced."""
    if value is None:
        return ""
    return value if isinstance(value, str) else str(value)


def _object(value: JSON) -> Mapping[str, JSON] | None:
    """Return ``value`` as a string-keyed object, or ``None`` when it is not one."""
    if not isinstance(value, Mapping):
        return None
    # WHY the cast: the recursive `JSON` alias loses its type arguments.
    return cast("Mapping[str, JSON]", value)
