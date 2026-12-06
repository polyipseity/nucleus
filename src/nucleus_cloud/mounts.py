"""Mount points, mount-table states, and log tails for ``status`` and ``restart``.

The shell shared this plumbing between ``do_status`` and ``do_restart`` through
``_cloud_mount_targets``: one row per enabled mount with its id, resolved mount
point, and retained mount log. The log path mirrors what
``src/modules/cloud-drives.nix`` passes the wrapper as its ``-LogFile`` value.
"""

import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import jsonio, process
from nucleus_cloud import console, context

"""Public API of this module."""
__all__ = (
    "Target",
    "instance_suffix",
    "mount_point",
    "state",
    "tail_lines",
    "tail_text",
    "targets",
)

"""How long the mount table may take before its read is undeterminable."""
_MOUNT_BOUND_SECONDS = 10.0

"""The lines ``status`` keeps from each mount log."""
_TAIL_LINES = 20


@dataclass(frozen=True, slots=True)
class Target:
    """One enabled mount: its id, its mount point, and its retained log."""

    mount_id: str
    mount_point: str
    log_file: Path


def instance_suffix(entry: Mapping[str, jsonio.JSON], instance: str) -> str:
    """Return the mount id ``instance`` carries under ``entry``'s service prefix."""
    base = instance.replace("\\", "/").rsplit("/", 1)[-1]
    prefix = entry.get("service")
    if isinstance(prefix, str) and prefix and base.startswith(prefix):
        base = base[len(prefix) :]
    return base.removesuffix(".service")


def mount_point(
    entry: Mapping[str, jsonio.JSON],
    mounts: Sequence[jsonio.JSON],
    label: str,
    home: Path,
) -> str:
    """Return ``<home>/<localPath>`` for the mount ``label`` names, or ``""``.

    The shell spelling is ``<home>/<localPath>``, the same one
    ``src/modules/cloud-drives.nix`` feeds the mount wrapper, so the runtime
    side never invents a second one. The loader already resolved host-keyed
    ``localPath`` variants, so only a string is a mount point.
    """
    suffix = instance_suffix(entry, label)
    for item in mounts:
        candidate = context.object_of(item)
        if candidate is None or candidate.get("id") != suffix:
            continue
        local = candidate.get("localPath")
        if not isinstance(local, str):
            continue
        if not local:
            return ""
        return f"{str(home).removesuffix('/')}/{local}"
    return ""


def targets(
    entry: Mapping[str, jsonio.JSON],
    mounts: Sequence[jsonio.JSON],
    home: Path,
) -> tuple[Target, ...]:
    """Return one target per enabled mount that resolves to a mount point."""
    log_root = context.log_dir()
    service = entry.get("service")
    prefix = service if isinstance(service, str) else ""
    rows: list[Target] = []
    for item in mounts:
        candidate = context.object_of(item)
        if candidate is None:
            continue
        if candidate.get("enable") is not None and candidate.get("enable") is not True:
            continue
        if candidate.get("id") is None or candidate.get("localPath") is None:
            continue
        mount_id = str(candidate["id"])
        point = mount_point(entry, mounts, f"{prefix}{mount_id}", home)
        if not point:
            console.warn(
                f"cloud mount '{mount_id}' declares no local path; it is skipped"
            )
            continue
        rows.append(
            Target(
                mount_id=mount_id,
                mount_point=point,
                log_file=log_root / f"cloud-drive-mount-{mount_id}" / "mount.log",
            )
        )
    return tuple(rows)


def state(mount_point: str, bound: float = _MOUNT_BOUND_SECONDS) -> str:
    """Classify the mount table for ``mount_point``, keeping the undeterminable case apart."""
    if sys.platform == "win32":
        return _windows_state(mount_point)
    try:
        completed = process.run(
            ("mount",), timeout=bound, check=False, new_session=True
        )
    except TimeoutError:
        return "unknown:probe-bound"
    if not completed.ok:
        return f"unknown:mount-status-{completed.returncode}"
    if not completed.stdout:
        return "absent:empty"
    if f" on {mount_point} (" in completed.stdout:
        return "present"
    return "absent:not-listed"


def _windows_state(mount_point: str) -> str:
    """Classify a Windows mount by probing its directory, as ``cloud.ps1`` did.

    An rclone mount is an ordinary directory of reparse points there, so no
    mount table names it: the mount is live exactly when the directory exists
    and carries at least one entry. The PowerShell surface counted an
    unreadable mount point as down rather than undeterminable, so a failed
    listing keeps the ``absent:`` verdict.
    """
    point = Path(mount_point)
    if not point.is_dir():
        return "absent:not-listed"
    try:
        if next(point.iterdir(), None) is not None:
            return "present"
    except OSError:
        pass
    return "absent:empty"


def tail_text(path: Path, count: int = _TAIL_LINES) -> str:
    """Return the last ``count`` lines of ``path`` with their own line endings."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    parts = text.split("\n")
    terminated = parts[-1] == ""
    if terminated:
        parts = parts[:-1]
    kept = parts[-count:]
    if not kept:
        return ""
    return "\n".join(kept) + ("\n" if terminated else "")


def tail_lines(path: Path, count: int = _TAIL_LINES) -> tuple[str, ...]:
    """Return the last ``count`` lines of ``path`` as the shell's ``jq -Rsc`` did.

    ``split("\\n")[:-1]`` is the shell's own expression, so a final line with no
    terminator is dropped exactly as it was there.
    """
    return tuple(tail_text(path, count).split("\n")[:-1])
