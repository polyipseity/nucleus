"""``cloud reset``: remove local replica data and rclone cache, local only.

Nothing here touches a remote. The shell cleared each enabled replica's local
tree and rclone's sync state so the next ``sync`` starts clean, and kept a
macOS iCloud Drive replica's symlink instead of recursing into the native
CloudDocs tree behind it. Those two exceptions are the whole of the logic.
"""

from collections.abc import Mapping, Sequence
from pathlib import Path

from nucleus.core import jsonio, process
from nucleus_cloud import console, context, registry, usage

"""Public API of this module."""
__all__ = ("run",)

"""The rclone cache families ``reset`` clears, relative to the home directory."""
_CACHE_DIRS: tuple[str, ...] = (
    ".cache/rclone/bisync",
    ".cache/rclone/bisync-lock",
    ".cache/rclone/sync",
    ".cache/rclone/sync-lock",
    "Library/Caches/rclone/bisync",
    "Library/Caches/rclone/bisync-lock",
    "Library/Caches/rclone/sync",
    "Library/Caches/rclone/sync-lock",
)


def run(arguments: Sequence[str]) -> int:
    """Run ``cloud reset`` and return its exit code."""
    dry_run = False
    replica_filter = ""
    repo_argument = ""
    index = 0
    while index < len(arguments):
        token = arguments[index]
        match token:
            case "--dry-run":
                dry_run = True
            case "--replica-id":
                index += 1
                if index >= len(arguments) or not arguments[index]:
                    console.error("--replica-id requires a value")
                replica_filter = arguments[index]
            case "--repo-root":
                index += 1
                if index >= len(arguments) or not arguments[index]:
                    console.error("--repo-root requires a value")
                repo_argument = arguments[index]
            case "-h" | "--help":
                usage.write()
                return 0
            case _ if token.startswith("--repo-root="):
                repo_argument = token.removeprefix("--repo-root=")
                if not repo_argument:
                    console.error("--repo-root requires a non-empty value")
            case _:
                console.error(f"unsupported argument '{token}'", show_usage=True)
        index += 1
    root = Path(repo_argument) if repo_argument else context.repository_root()
    users_root = root / "src" / "users"
    if not users_root.is_dir():
        console.error(f"users registry root not found at {users_root}")
    document = registry.load(root)
    name = context.username()
    host = context.host_name()
    rows = _replica_rows(document, name)
    if not rows:
        console.say(f"no enabled replicas for user '{name}'")
        return 0
    failures = _clear_replicas(rows, replica_filter, dry_run, host)
    failures += _clear_caches(dry_run)
    if failures:
        console.error(f"completed with {failures} failure(s)")
    console.say("completed successfully")
    return 0


def _replica_rows(
    document: Mapping[str, jsonio.JSON], name: str
) -> tuple[tuple[str, str, str, str], ...]:
    """Return ``(id, localPath, provider, iCloudService)`` for enabled replicas."""
    rows: list[tuple[str, str, str, str]] = []
    for item in registry.replicas(document, name):
        entry = context.object_of(item)
        if entry is None:
            continue
        if entry.get("enable") is not True or entry.get("remoteName") is None:
            continue
        service = entry.get("iCloudService")
        rows.append(
            (
                _text(entry.get("id")),
                _text(entry.get("localPath")),
                _text(entry.get("provider")),
                "drive" if service is None else _text(service),
            )
        )
    return tuple(rows)


def _clear_replicas(
    rows: Sequence[tuple[str, str, str, str]],
    replica_filter: str,
    dry_run: bool,
    host: str,
) -> int:
    """Clear each selected replica's local tree, counting the failures."""
    failures = 0
    home = context.home()
    for mount_id, local_path, provider, service in rows:
        if replica_filter and mount_id != replica_filter:
            continue
        local_root = home / local_path
        # WHY symlink only: a macOS iCloud Drive replica is a link into the
        # native CloudDocs tree, so reset removes the link and never recurses
        # into the tree behind it.
        if host == "MacBook" and provider == "iCloud" and service == "drive":
            if local_root.is_symlink():
                if not _run(("rm", "-f", str(local_root)), dry_run):
                    failures += 1
            elif local_root.exists():
                console.warn(
                    f"[{mount_id}] expected iCloud drive symlink at "
                    f"'{local_root}'; leaving non-symlink path untouched"
                )
            continue
        if local_root.exists() or local_root.is_symlink():
            # A previous sync can leave the tree read-only, so u+w comes first.
            _run(("chmod", "-R", "u+w", str(local_root)), dry_run, quiet=True)
            if not _run(("rm", "-rf", "--", str(local_root)), dry_run):
                failures += 1
    return failures


def _clear_caches(dry_run: bool) -> int:
    """Clear rclone's local sync state, counting the failures."""
    failures = 0
    home = context.home()
    for relative in _CACHE_DIRS:
        cache_dir = home / relative
        if cache_dir.is_dir() and not _run(
            ("rm", "-rf", "--", str(cache_dir)), dry_run
        ):
            failures += 1
    return failures


def _run(arguments: Sequence[str], dry_run: bool, *, quiet: bool = False) -> bool:
    """Run ``arguments``, or report them when ``dry_run`` is on."""
    if dry_run:
        console.dry_run(f"would run: {' '.join(arguments)}")
        return True
    completed = process.run(arguments, check=False)
    if not completed.ok and not quiet and completed.stderr.strip():
        # WHY forward stderr: `rm`'s own line names the path it refused, exactly
        # as it reached the terminal before.
        console.error_line(completed.stderr.rstrip("\n"))
    return completed.ok


def _text(value: jsonio.JSON | None) -> str:
    """Return a registry field as the ``jq -r`` interpolation printed it."""
    return "" if value is None else str(value)
