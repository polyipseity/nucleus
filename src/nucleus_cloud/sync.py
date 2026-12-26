"""``cloud sync``: the pull-only replica sync from remote to local.

Replicas are pull-only by policy, a push would overwrite cloud state. A replica
tree is read-only between runs, so the run unlocks it, syncs, and locks it
again; a filters file that cannot be found is a hard failure for a read-only
replica. Those are the replica rules.
"""

import os
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path

from nucleus.core import jsonio, process, stream
from nucleus_cloud import console, context, registry, usage

"""The label every cloud sync line carries."""
_LABEL = "cloud"

"""Public API of this module."""
__all__ = ("run",)

"""The icacls deny mask the Windows replica module applies to a locked tree."""
_WINDOWS_DENY = "(WD,AD,DC,D,WA,WEA)"

"""The ``lsf`` flags every bounded probe carries, after the depth and kind."""
_LSF_FLAGS: tuple[str, ...] = (
    "--disable",
    "ListR",
    "--log-level",
    "ERROR",
    "--retries",
    "1",
    "--low-level-retries",
    "1",
    "--timeout",
    "30s",
    "--contimeout",
    "10s",
    "--max-duration",
    "1m",
)


def run(arguments: Sequence[str]) -> int:
    """Run ``cloud sync`` and return its exit code."""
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
    environment = context.rclone_environment()
    name = context.username()
    host = context.host_name()
    rows = _replica_rows(document, name)
    if not rows:
        console.say(f"no enabled replicas for user '{name}'")
        return 0
    failures = _sync_replicas(
        rows, document, name, host, replica_filter, dry_run, environment
    )
    if failures:
        console.error(f"completed with {failures} failure(s)")
    console.say("completed successfully")
    return 0


def _replica_rows(
    document: Mapping[str, jsonio.JSON], name: str
) -> tuple[tuple[str, str, str, str, str, str, str, bool, str], ...]:
    """Return one tuple per enabled replica, in a fixed field order.

    The fields are ``id``, ``direction``, ``localPath``, ``remotePath``,
    ``provider``, ``iCloudService``, ``filtersFile``, ``readWrite``, and the
    display name. Every default applies to a missing or false flag alike.
    """
    rows: list[tuple[str, str, str, str, str, str, str, bool, str]] = []
    for item in registry.replicas(document, name):
        entry = context.object_of(item)
        if entry is None or entry.get("enable") is not True:
            continue
        mount_id = _text(entry.get("id"))
        display = _default(entry.get("name"), entry.get("id"))
        rows.append(
            (
                mount_id,
                _text(_default(entry.get("direction"), "pull")),
                _text(entry.get("localPath")),
                _text(_default(entry.get("remotePath"), "/")),
                _text(entry.get("provider")),
                _text(_default(entry.get("iCloudService"), "drive")),
                _text(entry.get("filtersFile")),
                entry.get("readWrite") is True,
                _text(display),
            )
        )
    return tuple(rows)


def _sync_replicas(
    rows: tuple[tuple[str, str, str, str, str, str, str, bool, str], ...],
    document: Mapping[str, jsonio.JSON],
    name: str,
    host: str,
    replica_filter: str,
    dry_run: bool,
    environment: Mapping[str, str] | None,
) -> int:
    """Sync every selected replica, counting the failures."""
    failures = 0
    home = context.home()
    for (
        mount_id,
        direction,
        local_path,
        remote_path,
        provider,
        service,
        filters_file,
        read_write,
        display,
    ) in rows:
        if replica_filter and mount_id != replica_filter:
            continue
        # WHY refuse empty and absolute paths: an empty localPath would name
        # $HOME itself and an absolute one would escape it, and the tree would
        # then be locked read-only. Refusing is the only safe reading, because
        # a home directory stripped of write permission is not a failure the
        # operator should discover after the run.
        if not local_path:
            console.error_line(
                f"[{display}] replica declares no localPath; sync is refused"
            )
            failures += 1
            continue
        if Path(local_path).is_absolute():
            console.error_line(
                f"[{display}] localPath '{local_path}' is absolute; sync is refused"
            )
            failures += 1
            continue
        # WHY skip: native iCloud already syncs this tree through the replica
        # symlink, so a second pull would race the platform's own copy. The skip
        # line is the row's last word only when the link is in place; a failed
        # check keeps its own error there instead of trailing it with a line
        # that reads like success.
        if host == "MacBook" and provider == "iCloud" and mount_id == "iCloud":
            if _ensure_icloud_symlink(local_path, dry_run):
                console.say(
                    f"[{display}] skipping on macOS (native iCloud handles sync)"
                )
            else:
                failures += 1
            continue
        file_globs = registry.replica_gc(document, name, provider, "files")
        dir_names = registry.replica_gc(document, name, provider, "dirs")
        remote_excludes = registry.replica_gc(
            document, name, provider, "remoteExcludes"
        )
        blocked_roots = registry.replica_gc(document, name, provider, "blockedRoots")
        if direction != "pull":
            console.warn(
                f"[{display}] unsupported direction '{direction}'; "
                "replicas are pull-only by policy"
            )
            failures += 1
            continue
        local_dir = home / local_path
        remote_ref = f"{mount_id}:{remote_path}"
        resolved_filters = _resolve_filter_path(filters_file)
        try:
            local_dir.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            console.error(
                f"[{display}] cannot create replica tree '{local_dir}': {error}"
            )
        if not _set_tree_writable(local_dir, dry_run):
            console.warn(f"[{display}] failed to unlock replica tree '{local_dir}'")
            failures += 1
            continue
        # A missing filters file is a hard failure for a read-only replica.
        if resolved_filters and not resolved_filters.is_file():
            console.warn(
                f"filters file '{resolved_filters}' not found for replica '{display}'"
            )
            if not read_write and not _set_tree_read_only(local_dir, dry_run):
                console.warn(
                    f"[{display}] failed to re-lock replica tree '{local_dir}' "
                    "after filter validation failure"
                )
                failures += 1
            failures += 1
            continue
        _gc_local_artifacts(local_dir, file_globs, dir_names, dry_run)
        options, runtime_filter = _sync_options(
            display,
            local_dir,
            remote_ref,
            remote_path,
            provider,
            service,
            resolved_filters,
            remote_excludes,
            blocked_roots,
            dry_run,
            environment,
        )
        console.say(f"[{display}] pull {remote_ref} -> {local_dir}")
        if not _run(
            ("rclone", "sync", remote_ref, str(local_dir), *options),
            dry_run,
            environment,
        ):
            failures += 1
        if runtime_filter is not None and runtime_filter.is_file():
            # WHY unchecked: the file lives in the temporary directory, and a
            # leftover filter cannot affect the next run.
            stream.run(
                ("rm", "-f", str(runtime_filter)),
                display=stream.Display.LIVE,
                label=_LABEL,
                check=False,
            )
        # Restore the read-only invariant after the run so replica trees stay
        # protected between runs.
        if not read_write and not _set_tree_read_only(local_dir, dry_run):
            console.warn(f"[{display}] failed to lock replica tree '{local_dir}'")
            failures += 1
    return failures


def _sync_options(
    display: str,
    local_dir: Path,
    remote_ref: str,
    remote_path: str,
    provider: str,
    service: str,
    resolved_filters: Path | None,
    remote_excludes: Sequence[str],
    blocked_roots: Sequence[str],
    dry_run: bool,
    environment: Mapping[str, str] | None,
) -> tuple[tuple[str, ...], Path | None]:
    """Return the extra ``rclone sync`` arguments and any runtime filter file."""
    options: list[str] = ["--log-level", "ERROR"]
    if provider == "iCloud":
        options += ["--iclouddrive-service", service]
    runtime_filter: Path | None = None
    if provider == "OneDrive":
        if remote_path == "/":
            runtime_filter = _onedrive_root_filter(
                display,
                local_dir,
                remote_ref,
                remote_excludes,
                blocked_roots,
                dry_run,
                environment,
            )
            if resolved_filters:
                options += ["--filter-from", str(resolved_filters)]
            options += ["--filter-from", str(runtime_filter)]
        elif resolved_filters:
            options += ["--filter-from", str(resolved_filters)]
    else:
        for pattern in registry.words(remote_excludes):
            options += ["--exclude", pattern]
        if resolved_filters:
            options += ["--filter-from", str(resolved_filters)]
    return tuple(options), runtime_filter


def _onedrive_root_filter(
    display: str,
    local_dir: Path,
    remote_ref: str,
    remote_excludes: Sequence[str],
    blocked_roots: Sequence[str],
    dry_run: bool,
    environment: Mapping[str, str] | None,
) -> Path:
    """Build the closed-world root filter a OneDrive mount at ``/`` needs.

    Only entries the provider actually serves are admitted: OneDrive refuses a
    full remote listing, so the root entries are probed one at a time and the
    trailing ``- **`` makes the filter exclude everything unproven.
    """
    filter_path = _temporary_file()
    lines: list[str] = [f"- {pattern}" for pattern in registry.words(remote_excludes)]
    blocked = registry.words(blocked_roots)
    dir_entries: list[str] = []
    file_entries: list[str] = []
    if not dry_run:
        for remote_dir in _lsf(remote_ref, dirs_only=True, environment=environment):
            name = remote_dir.removesuffix("/")
            if not name:
                continue
            if _blocked(name, blocked):
                console.warn(
                    f"[{display}] skipping inaccessible OneDrive root entry '{name}'"
                )
                continue
            if _top_level_accessible(remote_ref, name, environment):
                _record(dir_entries, name)
            else:
                console.warn(
                    f"[{display}] skipping inaccessible OneDrive root entry '{name}'"
                )
    if not dry_run:
        for remote_file in _lsf(remote_ref, dirs_only=False, environment=environment):
            if _blocked(remote_file, blocked):
                console.warn(
                    f"[{display}] skipping inaccessible OneDrive root entry "
                    f"'{remote_file}'"
                )
                continue
            _record(file_entries, remote_file)
    for local_entry in _local_entries(local_dir):
        name = local_entry.name
        if _blocked(name, blocked):
            console.warn(
                f"[{display}] skipping inaccessible OneDrive root entry '{name}'"
            )
            continue
        _record(dir_entries if local_entry.is_dir() else file_entries, name)
    for name in dir_entries:
        lines += [f"+ /{name}/", f"+ /{name}/**"]
    lines += [f"+ /{name}" for name in file_entries]
    lines.append("- **")
    filter_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return filter_path


def _lsf(
    remote_ref: str, *, dirs_only: bool, environment: Mapping[str, str] | None
) -> tuple[str, ...]:
    """Return one `rclone lsf` shallow listing, or nothing when it fails."""
    kind = "--dirs-only" if dirs_only else "--files-only"
    completed = stream.run(
        ("rclone", "lsf", remote_ref, "--max-depth", "1", kind, *_LSF_FLAGS),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
        env=environment,
        out=sys.stderr,
        err=sys.stderr,
    )
    if not completed.ok:
        return ()
    return tuple(line for line in completed.stdout.splitlines() if line)


def _top_level_accessible(
    remote_ref: str, name: str, environment: Mapping[str, str] | None
) -> bool:
    """Return whether one root entry answers a shallow listing."""
    probe = f"{remote_ref.removesuffix('/')}/{name}"
    return stream.run(
        ("rclone", "lsf", probe, "--max-depth", "1", "--disable", *_LSF_FLAGS),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
        env=environment,
        out=sys.stderr,
        err=sys.stderr,
    ).ok


def _gc_local_artifacts(
    local_dir: Path,
    file_globs: Sequence[str],
    dir_names: Sequence[str],
    dry_run: bool,
) -> None:
    """Remove the provider's local metadata files and directories."""
    if not local_dir.is_dir():
        return
    if dry_run:
        console.dry_run(f"local metadata gc in {local_dir}")
        return
    for pattern in registry.words(file_globs):
        # WHY find: the pattern is a glob no Python path walk reproduces
        # exactly.
        stream.run(
            ("find", str(local_dir), "-type", "f", "-name", pattern, "-delete"),
            display=stream.Display.LIVE,
            label=_LABEL,
            check=False,
        )
    for dir_name in registry.words(dir_names):
        stream.run(
            (
                "find",
                str(local_dir),
                "-type",
                "d",
                "-name",
                dir_name,
                "-prune",
                "-exec",
                "rm",
                "-rf",
                "--",
                "{}",
                "+",
            ),
            display=stream.Display.LIVE,
            label=_LABEL,
            check=False,
        )


def _set_tree_writable(local_dir: Path, dry_run: bool) -> bool:
    """Unlock a replica tree for one sync run, reporting whether it now is."""
    if not local_dir.is_dir():
        return True
    if dry_run:
        if sys.platform == "win32":
            console.dry_run(
                f"unlock replica tree {local_dir} "
                "(remove deny + clear read-only attributes)"
            )
        else:
            console.dry_run(
                f"unlock replica tree {local_dir} (owner write for sync run)"
            )
        return True
    # WHY the deny ACL: Windows has no mode bits, so a locked replica tree
    # carries an icacls deny plus the read-only attribute. Undoing exactly
    # those two is what unlocks it, and a tree left locked by an earlier run
    # must stay reachable from this one.
    if sys.platform == "win32":
        return _windows_remove_deny(local_dir) and _windows_attrib("-R", local_dir)
    owner = stream.run(
        ("chmod", "u+w", str(local_dir)),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
    ).ok
    dirs = _chmod_tree(local_dir, "d", "u+rwx")
    files = _chmod_tree(local_dir, "f", "u+rw")
    # WHY every step: checking only the last ``find`` would let a failing
    # ``chmod`` on the tree root pass silently. A tree left partly read-only
    # fails the sync anyway, and naming the failure here is the difference
    # between a warning and an unexplained permission error.
    return owner and dirs and files


def _set_tree_read_only(local_dir: Path, dry_run: bool) -> bool:
    """Lock a replica tree between runs."""
    if not local_dir.is_dir():
        return True
    if dry_run:
        if sys.platform == "win32":
            console.dry_run(f"lock replica tree {local_dir} (deny write/create/delete)")
        else:
            console.dry_run(f"lock replica tree {local_dir} (remove write perms)")
        return True
    if sys.platform == "win32":
        return (
            _windows_remove_deny(local_dir)
            and _windows_deny_write(local_dir)
            and _windows_attrib("+R", local_dir)
        )
    return stream.run(
        ("chmod", "-R", "a-w", str(local_dir)),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
    ).ok


def _chmod_tree(local_dir: Path, kind: str, mode: str) -> bool:
    """Apply one owner mode to every entry of ``kind`` under ``local_dir``."""
    return stream.run(
        ("find", str(local_dir), "-type", kind, "-exec", "chmod", mode, "{}", "+"),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
    ).ok


def _windows_principal() -> str:
    """Return the invoking user as ``icacls`` names it, ``DOMAIN\\user``."""
    domain = os.environ.get("USERDOMAIN", "")
    name = os.environ.get("USERNAME", "")
    return f"{domain}\\{name}" if domain else name


def _windows_remove_deny(local_dir: Path) -> bool:
    """Drop this user's deny entry from the whole tree, as ``/remove:d`` does."""
    return stream.run(
        (
            process.executable("icacls"),
            str(local_dir),
            "/remove:d",
            _windows_principal(),
            "/T",
            "/C",
        ),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
    ).ok


def _windows_deny_write(local_dir: Path) -> bool:
    """Deny writes, appends, creates, deletes, and attribute writes on the tree."""
    return stream.run(
        (
            process.executable("icacls"),
            str(local_dir),
            "/deny",
            f"{_windows_principal()}:{_WINDOWS_DENY}",
            "/T",
            "/C",
        ),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
    ).ok


def _windows_attrib(flag: str, local_dir: Path) -> bool:
    """Set or clear the read-only attribute on every file of the tree."""
    return stream.run(
        (process.executable("attrib"), flag, str(local_dir / "*"), "/S", "/D"),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
    ).ok


def _ensure_icloud_symlink(relative_path: str, dry_run: bool) -> bool:
    """Keep ``~/<localPath>`` pointing at the native iCloud Drive directory.

    macOS only: the replica loop reaches this under its MacBook gate, and native
    iCloud exists on no other host, so the link here never runs on Windows. A
    Windows replica tree is instead protected by the deny ACL.
    """
    native = context.home() / "Library" / "Mobile Documents"
    replica = context.home() / relative_path
    if not native.is_dir():
        console.error_line(
            f"[iCloud] native target missing at {native}; "
            "cannot protect iCloudReplica symlink"
        )
        return False
    if replica.is_symlink():
        # WHY the resolve: a link created by hand stores whatever target text it
        # was given, and Windows reports an absolute one in its extended-length
        # form, so comparing the stored text refuses a link that already reaches
        # the native directory.
        current = replica.resolve()
        if current == native.resolve():
            return True
        console.error_line(
            f"[iCloud] {replica} must symlink to {native} (found {current}); "
            "fix manually and re-run sync"
        )
        return False
    if replica.exists():
        console.error_line(
            f"[iCloud] {replica} exists and is not the native iCloud symlink; "
            "fix manually and re-run sync"
        )
        return False
    if dry_run:
        console.dry_run(f"would create iCloudReplica symlink {replica} -> {native}")
        return True
    if not stream.run(
        ("ln", "-s", str(native), str(replica)),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
    ).ok:
        return False
    console.say(f"[iCloud] linked {replica} -> {native}")
    return True


def _resolve_filter_path(candidate: str) -> Path | None:
    """Expand a ``filtersFile`` entry."""
    if not candidate:
        return None
    if candidate == "~":
        return context.home()
    if candidate.startswith("~/"):
        return context.home() / candidate.removeprefix("~/")
    if candidate.startswith("/"):
        return Path(candidate)
    return context.home() / candidate


def _local_entries(local_dir: Path) -> tuple[Path, ...]:
    """Return the root entries, ordered as the globs ``dir/*``, ``dir/.[!.]*``
    and ``dir/..?*`` would: plain names come first, then single-dot names,
    then ``..`` names.
    """
    try:
        entries = list(local_dir.iterdir())
    except OSError:
        return ()
    plain = sorted(entry for entry in entries if not entry.name.startswith("."))
    single = sorted(
        entry
        for entry in entries
        if entry.name.startswith(".") and not entry.name.startswith("..")
    )
    double = sorted(entry for entry in entries if entry.name.startswith(".."))
    return tuple(entry for entry in (*plain, *single, *double) if entry.exists())


def _blocked(name: str, blocked: Sequence[str]) -> bool:
    """Return whether ``name`` is one of the blocked root entries."""
    return bool(blocked) and name.lower() in blocked


def _record(names: list[str], name: str) -> None:
    """Append ``name`` unless it is already recorded."""
    if name and name not in names:
        names.append(name)


def _run(
    arguments: Sequence[str], dry_run: bool, environment: Mapping[str, str] | None
) -> bool:
    """Run ``arguments``, or report them when ``dry_run`` is on."""
    if dry_run:
        console.dry_run(f"would run: {' '.join(arguments)}")
        return True
    return stream.run(
        arguments,
        display=stream.Display.LIVE,
        label=_LABEL,
        env=environment,
        check=False,
    ).ok


def _temporary_file() -> Path:
    """Return a fresh temporary file path."""
    handle, name = tempfile.mkstemp(prefix="nucleus-cloud-")
    os.close(handle)
    return Path(name)


def _default(value: jsonio.JSON | None, fallback: jsonio.JSON) -> jsonio.JSON:
    """Return ``value`` unless it is ``None`` or ``False``, then ``fallback``."""
    return fallback if value is None or value is False else value


def _text(value: jsonio.JSON | None) -> str:
    """Return a registry field as a string, or the empty string when it is absent."""
    return "" if value is None else str(value)
