"""The user registry ``cloud`` reads, and the projections each subcommand needs.

``src/scripts/lib/load-user-registry.sh`` assembles one username-keyed object
from ``src/users/``; every query the shell wrote as a ``jq`` program lives here
as a projection over that object. The projections keep the shell's exact
filters, including the places where ``//`` would substitute on ``false``.
"""

from collections.abc import Mapping, Sequence
from pathlib import Path

from nucleus.core import jsonio, process
from nucleus_cloud import console, context

"""Public API of this module."""
__all__ = (
    "cloud_drives",
    "display_names",
    "enabled_mount_rows",
    "icloud_service",
    "load",
    "mounts",
    "replica_gc",
    "replicas",
    "user",
    "words",
)

"""The loader script every projection starts from, relative to the checkout."""
_LOADER = ("src", "scripts", "lib", "load-user-registry.sh")


def load(root: Path) -> Mapping[str, jsonio.JSON]:
    """Assemble the user registry for ``root``, as the loader script does."""
    script = root.joinpath(*_LOADER)
    # WHY check=False and one error line: the loader's own stderr already names
    # the broken domain file, so the command adds the exit status and stops.
    try:
        completed = process.run(
            (str(script), "--host", context.host_name(), "--repo-root", str(root)),
            check=False,
        )
    except OSError as error:
        raise console.CloudError(f"cannot run {script}: {error}") from error
    if not completed.ok:
        raise console.CloudError(
            f"{script} exited with status {completed.returncode}; "
            "cannot assemble the user registry"
        )
    try:
        parsed = jsonio.loads(completed.stdout, source=str(script))
    except ValueError as error:
        raise console.CloudError(str(error)) from error
    document = context.object_of(parsed)
    if document is None:
        raise console.CloudError(f"{script}: the user registry is not a JSON object")
    return document


def user(
    document: Mapping[str, jsonio.JSON], name: str
) -> Mapping[str, jsonio.JSON] | None:
    """Return the entries ``document`` holds for ``name``."""
    return context.object_of(document.get(name))


def cloud_drives(
    document: Mapping[str, jsonio.JSON], name: str
) -> Mapping[str, jsonio.JSON] | None:
    """Return the ``cloudDrives`` block of user ``name``."""
    entries = user(document, name)
    if entries is None:
        return None
    return context.object_of(entries.get("cloudDrives"))


def mounts(document: Mapping[str, jsonio.JSON], name: str) -> tuple[jsonio.JSON, ...]:
    """Return the declared cloud mounts of user ``name``."""
    return _block(document, name, "mounts")


def replicas(document: Mapping[str, jsonio.JSON], name: str) -> tuple[jsonio.JSON, ...]:
    """Return the declared replicas of user ``name``."""
    return _block(document, name, "replicas")


def replica_gc(
    document: Mapping[str, jsonio.JSON], name: str, provider: str, field: str
) -> tuple[str, ...]:
    """Return one replica-gc field of ``provider`` for user ``name``.

    The shell fed the result to a ``for`` loop, so the value is a list of
    whitespace-separated words rather than one string per entry; callers split
    it the same way through :func:`words`.
    """
    drives = cloud_drives(document, name)
    if drives is None:
        return ()
    gc = context.object_of(drives.get("replicaGc"))
    if gc is None:
        return ()
    bucket = context.object_of(gc.get(provider))
    if bucket is None:
        return ()
    return tuple(entry for entry in _items(bucket.get(field)) if isinstance(entry, str))


def icloud_service(document: Mapping[str, jsonio.JSON], remote_name: str) -> str:
    """Return the iCloud service ``remote_name`` names, or ``drive``.

    Two different services for the same remote are ambiguous for a fresh
    ``rclone config create``, so the shell warned and kept ``drive`` while
    letting each mount command override it per entry.
    """
    name = context.username()
    found: set[str] = set()
    for item in (*mounts(document, name), *replicas(document, name)):
        entry = context.object_of(item)
        if entry is None:
            continue
        if entry.get("provider") != "iCloud" or entry.get("remoteName") != remote_name:
            continue
        declared = entry.get("iCloudService")
        service = "drive" if declared is None else str(declared)
        if service:
            found.add(service)
    if len(found) > 1:
        console.warn(
            f"multiple iCloud services are configured for remote '{remote_name}'; "
            "defaulting remote setup to 'drive' and letting mount commands "
            "override per entry."
        )
        return "drive"
    return next(iter(found), "drive")


def display_names(
    document: Mapping[str, jsonio.JSON],
) -> tuple[tuple[str, str], ...]:
    """Return ``(remoteName, name)`` for every named mount and replica.

    ``unique_by`` keeps the first entry per remote in a stable sort, so a
    replica that repeats a mount's remote never overrides it.
    """
    name = context.username()
    unique: dict[str, str] = {}
    for item in (*mounts(document, name), *replicas(document, name)):
        entry = context.object_of(item)
        if entry is None:
            continue
        remote = entry.get("remoteName")
        display = entry.get("name")
        if remote is None or display is None:
            continue
        unique.setdefault(str(remote), str(display))
    return tuple(sorted(unique.items()))


def enabled_mount_rows(
    document: Mapping[str, jsonio.JSON],
) -> tuple[tuple[str, str], ...]:
    """Return ``(id, remoteName)`` for every enabled, remote-bearing mount.

    ``.enable == true`` is a strict test, and ``.enable == null`` means enabled,
    so a value that is neither true nor absent excludes the mount.
    """
    name = context.username()
    rows: list[tuple[str, str]] = []
    for item in mounts(document, name):
        entry = context.object_of(item)
        if entry is None:
            continue
        if entry.get("enable") is not None and entry.get("enable") is not True:
            continue
        mount_id = entry.get("id")
        remote = entry.get("remoteName")
        if mount_id is None or remote is None:
            continue
        rows.append((str(mount_id), str(remote)))
    return tuple(rows)


def words(values: Sequence[str]) -> tuple[str, ...]:
    """Return ``values`` split into the words a shell ``for`` loop would take."""
    return tuple(" ".join(values).split())


def _block(
    document: Mapping[str, jsonio.JSON], name: str, field: str
) -> tuple[jsonio.JSON, ...]:
    """Return one array member of user ``name``'s ``cloudDrives`` block."""
    drives = cloud_drives(document, name)
    if drives is None:
        return ()
    return _items(drives.get(field))


def _items(value: jsonio.JSON | None) -> tuple[jsonio.JSON, ...]:
    """Return ``value`` as a tuple of its items, or nothing when it is not an array."""
    if isinstance(value, (list, tuple)):
        return tuple(value)
    return ()
