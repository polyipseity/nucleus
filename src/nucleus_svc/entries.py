"""Prefix-match instance resolution, pure and free of every supervisor probe.

A registry entry flagged ``prefixMatch`` stands in for one runtime service per
configured cloud mount or live instance. The live enumeration is the supervisor
probe in :mod:`nucleus_svc.supervisor`, and everything derivable from the
registry alone lives here.
"""

from collections.abc import Mapping, Sequence
from typing import cast

from nucleus.core import jsonio

"""Public API of this module."""
__all__ = (
    "SCHEDULED_TASK_TYPE",
    "configured_instance_ids",
    "instance_entry",
    "instance_log_dirs",
    "instance_suffix",
)

"""The host-entry type whose ids are folder-qualified scheduled tasks."""
SCHEDULED_TASK_TYPE = "windows-schtask"


def instance_suffix(entry: Mapping[str, jsonio.JSON], instance: str) -> str:
    """Return the mount id an instance id carries, which names its log directories."""
    base = instance.replace("\\", "/").rsplit("/", 1)[-1]
    prefix = text(entry, "service")
    if prefix and base.startswith(prefix):
        base = base[len(prefix) :]
    return base.removesuffix(".service")


def instance_entry(
    entry: Mapping[str, jsonio.JSON], instance: str
) -> dict[str, jsonio.JSON]:
    """Return ``entry`` pointed at ``instance`` with ``prefixMatch`` dropped."""
    resolved: dict[str, jsonio.JSON] = dict(entry)
    resolved.pop("prefixMatch", None)
    if entry.get("type") == SCHEDULED_TASK_TYPE:
        resolved["taskPath"] = instance
    else:
        resolved["service"] = instance
    return resolved


def configured_instance_ids(
    entry: Mapping[str, jsonio.JSON], mounts: Sequence[jsonio.JSON]
) -> tuple[str, ...]:
    """Return the instance ids the mount manifest configures for ``entry``.

    WHY ``is not False``: only an explicit ``false`` disables a mount; an absent
    or null value keeps it enabled by default. A mount without a ``remoteName``
    is declared but never instantiated.
    """
    ids: list[str] = []
    for mount in mounts:
        declared = _object(mount)
        if declared is None:
            continue
        if declared.get("enable") is False or declared.get("remoteName") is None:
            continue
        identifier = declared.get("id")
        if isinstance(identifier, str) and identifier:
            ids.append(identifier)
    if not ids:
        return ()
    svc_type = text(entry, "type")
    prefix = text(entry, "service")
    if svc_type == "macos-launchctl":
        return tuple(f"{prefix}{identifier}" for identifier in ids)
    if svc_type == "nixos-systemctl":
        return tuple(f"{prefix}{identifier}.service" for identifier in ids)
    if svc_type == SCHEDULED_TASK_TYPE:
        task_path = text(entry, "taskPath").removesuffix("\\")
        return tuple(f"{task_path}\\{prefix}{identifier}" for identifier in ids)
    return ()


def instance_log_dirs(
    entry: Mapping[str, jsonio.JSON],
    log_root: str,
    system_root: str,
    instance: str,
) -> tuple[str, ...]:
    """Return the per-instance log directories ``entry`` declares for ``instance``.

    WHY the templates: they carry an ``<instance>`` token expanded to the
    instance suffix, and the service creates the directories itself because
    apply-time provisioning cannot know the instance ids.
    """
    suffix = instance_suffix(entry, instance)
    logging = _object(entry.get("logging"))
    if logging is None:
        return ()
    instance_dirs = _object(logging.get("instanceDirs"))
    if instance_dirs is None:
        return ()
    directories: list[str] = []
    for field, root in (("user", log_root), ("system", system_root)):
        for template in _strings(instance_dirs.get(field)):
            directories.append(f"{root}/{template.replace('<instance>', suffix)}")
    return tuple(directories)


def text(entry: Mapping[str, jsonio.JSON], key: str, default: str = "") -> str:
    """Return ``entry[key]`` when it is a string, else ``default``."""
    value = entry.get(key)
    return value if isinstance(value, str) else default


def _strings(value: jsonio.JSON | None) -> tuple[str, ...]:
    """Return ``value`` as its non-empty string members."""
    if not isinstance(value, list):
        return ()
    return tuple(item for item in value if isinstance(item, str) and item)


def _object(value: jsonio.JSON | None) -> Mapping[str, jsonio.JSON] | None:
    """Return ``value`` as a string-keyed object, or ``None`` when it is not one."""
    if not isinstance(value, Mapping):
        return None
    return cast("Mapping[str, jsonio.JSON]", value)
