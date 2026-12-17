"""The cloud mounts and replicas: mount directories plus one generated task.

``Sync-CloudDriveCatalog.ps1`` created each enabled mount's local directory and
wrote a per-mount wrapper script that a scheduled task runs at logon. The wrapper
is generated because the task runs as the logged-in user, so the rclone config
password must arrive through a user-readable environment variable rather than a
secret file.

What ports here is the wrapper and its argument literal, which encode real
reasoning: the rclone directory is prepended at run time because the task runs
``pwsh -NoProfile`` and cannot rely on the registry PATH, every value is escaped
because each lands inside a single-quoted literal, and the extras travel as an
array literal so a value with spaces stays one element.
"""

import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import fs, output, process
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = ("Mount", "Replica", "catalog", "converge", "wrapper")

"""The command every reported line carries."""
_LABEL = "cloud-drives"

"""The base rclone flags every mount receives, verbatim from the pre-rewrite pair."""
_BASE_ARGUMENTS: tuple[str, ...] = (
    "--vfs-cache-mode",
    "full",
    "--vfs-cache-max-age",
    "1h",
    "--dir-cache-time",
    "5m",
    "--poll-interval",
    "1m",
    "--log-level",
    "NOTICE",
)

"""A double quote, which PowerShell needs around the wrapper path."""
_QUOTE = '"'

"""The rclone config password file, below the profile."""
_CONFIG_PASS = Path("AppData", "Local", "nucleus", "secrets", "rclone-config-pass")

"""The task folder the watchdog resolves this service under."""
_TASK_PATH = "\\NucleusCloudMount\\"

"""The handover helper each generated wrapper dot-sources."""
_RUNNER = Path("src", "scripts", "lib", "python-handover.ps1")

"""The command the wrapper hands the mount to."""
_COMMAND = "svc"

"""The package that command resolves in."""
_MODULE = "nucleus_svc"


class CloudDriveError(RuntimeError):
    """A mount path is occupied by something this step did not create."""


@dataclass(frozen=True, slots=True)
class Mount:
    """One declared mount and everything its wrapper needs."""

    identifier: str
    """The id the log directory and task name are built from."""

    path: Path
    """The local directory rclone mounts at."""

    remote_name: str
    """The rclone remote the mount reads."""

    remote_path: str = "/"
    """The path inside the remote."""

    provider: str = ""
    """The backing provider, which selects the iCloud service flag."""

    icloud_service: str = "drive"
    """The iCloud service, used only when the provider is iCloud."""

    read_write: bool = True
    """Whether the mount is writable, which only a false value changes."""

    extra_args: tuple[str, ...] = ()
    """Additional rclone arguments, appended verbatim."""


@dataclass(frozen=True, slots=True)
class Replica:
    """One declared replica: a directory this step keeps in place."""

    identifier: str
    """The id the reported line names."""

    path: Path
    """The local directory the replica syncs into."""

    provider: str = ""
    """The backing provider, reported only."""


def catalog(
    home: Path, config: Mapping[str, JSON], *, logs: Path
) -> tuple[tuple[Mount, ...], tuple[Replica, ...]]:
    """Return the enabled mounts and replicas one user's config declares.

    A mount defaults to enabled when it omits ``enable``, because the watchdog
    still expects it; a replica defaults to disabled.

    Raises:
        CloudDriveError: When a mount declares no ``localPath`` or no
            ``remoteName``, since neither can be defaulted.
    """
    mounts: list[Mount] = []
    for entry in _rows(config, "mounts"):
        if not _enabled(entry, default=True):
            continue
        mounts.append(_mount(home, entry, logs))
    replicas: list[Replica] = []
    for entry in _rows(config, "replicas"):
        if not _enabled(entry, default=False):
            continue
        path = entry.get("localPath")
        if not isinstance(path, str) or not path:
            raise CloudDriveError("a replica declares no localPath")
        replicas.append(
            Replica(
                identifier=str(entry.get("id", "")),
                path=home / path,
                provider=str(entry.get("provider", "")),
            )
        )
    return tuple(mounts), tuple(replicas)


def _rows(config: Mapping[str, JSON], key: str) -> tuple[Mapping[str, JSON], ...]:
    """Return the object rows ``config[key]`` declares."""
    declared = config.get(key)
    if not isinstance(declared, list):
        return ()
    return tuple(
        cast("Mapping[str, JSON]", row)
        for row in cast("list[JSON]", declared)
        if isinstance(row, Mapping)
    )


def _enabled(entry: Mapping[str, JSON], *, default: bool) -> bool:
    """Answer whether ``entry`` is enabled, applying the declared default."""
    declared = entry.get("enable")
    return default if not isinstance(declared, bool) else declared


def _mount(home: Path, entry: Mapping[str, JSON], logs: Path) -> Mount:
    """Return one mount from its declared row.

    Raises:
        CloudDriveError: When the row omits what the wrapper cannot invent.
    """
    local = entry.get("localPath")
    if not isinstance(local, str) or not local:
        raise CloudDriveError("a mount declares no localPath")
    remote = entry.get("remoteName")
    if not isinstance(remote, str) or not remote:
        raise CloudDriveError(f"mount {entry.get('id')!r} declares no remoteName")
    extra = entry.get("extraArgs")
    extras = (
        tuple(
            item for item in cast("list[JSON]", extra) if isinstance(item, str) and item
        )
        if isinstance(extra, list)
        else ()
    )
    return Mount(
        identifier=str(entry.get("id", "")),
        path=home / local,
        remote_name=remote,
        remote_path=str(entry.get("remotePath", "/")) or "/",
        provider=str(entry.get("provider", "")),
        icloud_service=str(entry.get("iCloudService", "drive")) or "drive",
        read_write=entry.get("readWrite") is not False,
        extra_args=extras,
    )


def arguments(mount: Mount) -> tuple[str, ...]:
    """Return the rclone arguments one mount receives, in order."""
    values = list(_BASE_ARGUMENTS)
    if not mount.read_write:
        values.append("--read-only")
    if mount.provider == "iCloud":
        values.extend(["--iclouddrive-service", mount.icloud_service])
    values.extend(mount.extra_args)
    return tuple(values)


def _quoted(value: str) -> str:
    """Return ``value`` escaped for a single-quoted PowerShell literal."""
    return value.replace("'", "''")


def _literal(values: Sequence[str]) -> str:
    """Return ``values`` as a PowerShell array literal.

    The runner takes a real ``string[]``, so a value carrying spaces must stay one
    element rather than a joined string the runner would re-split.
    """
    if not values:
        return "@()"
    return "@(" + ", ".join(f"'{_quoted(value)}'" for value in values) + ")"


def wrapper(
    *,
    instance: str,
    rclone_dir: str | Path,
    runner: str | Path,
    repo_root: str | Path,
    mount_point: str | Path,
    remote_spec: str,
    arguments: Sequence[str],
    log_file: str | Path,
    stdout_log: str | Path,
    stderr_log: str | Path,
    password_file: str | Path | None,
) -> str:
    """Return the per-mount wrapper the scheduled task runs.

    ``runner`` is the checkout's Python handover helper, and ``repo_root`` its
    checkout: the mount loop itself is ``nucleus_svc``, so the wrapper only
    binds the environment and the positional contract. ``password_file`` is
    emitted only when it exists, which is how the original avoided exporting an
    empty password into the task's environment.
    """
    package = (
        "daemon",
        "rclone-mount",
        "mount",
        instance,
        str(log_file),
        str(mount_point),
        remote_spec,
        *arguments,
    )
    lines = [
        "# Auto-generated by the cloud-drive catalog.",
        f"$env:PATH = '{_quoted(str(rclone_dir))};' + $env:PATH",
    ]
    if password_file is not None:
        lines.append(
            f"$env:RCLONE_CONFIG_PASS = (Get-Content '{_quoted(str(password_file))}' -Raw).Trim()"
        )
    lines.extend(
        (
            f". '{_quoted(str(runner))}'",
            (
                "Invoke-NucleusPythonHandover "
                f"-Command '{_COMMAND}' -Module '{_MODULE}' "
                f"-RepoRoot '{_quoted(str(repo_root))}' "
                f"-Arguments {_literal(package)} "
                f"1>> '{_quoted(str(stdout_log))}' 2>> '{_quoted(str(stderr_log))}'"
            ),
        )
    )
    return "\r\n".join(lines) + "\r\n"


def converge(
    home: Path,
    config: Mapping[str, JSON],
    repo_root: Path,
    rclone_dir: Path,
    *,
    logs: Path,
    cloud_drive_dir: Path,
    effects: _Effects | None = None,
) -> None:
    """Create each mount and replica directory, then register each mount task.

    ``logs`` is the nucleus log root the per-mount directories hang below.

    Raises:
        CloudDriveError: When a declared path is occupied by a symlink or a file,
            because overwriting it would destroy something this step never made.
    """
    applied = _default_effects() if effects is None else effects
    mounts, replicas = catalog(home, config, logs=logs)
    for mount in mounts:
        _ensure_directory(mount.path)
        log_dir = logs / f"cloud-drive-mount-{mount.identifier}"
        log_dir.mkdir(parents=True, exist_ok=True)
        _register(
            name=applied.instance(_TASK_PATH, f"NucleusCloudMount-{mount.identifier}"),
            mount=mount,
            home=home,
            repo_root=repo_root,
            rclone_dir=rclone_dir,
            log_dir=log_dir,
            effects=applied,
        )
    for replica in replicas:
        _ensure_directory(replica.path)
        _report(
            Level.NOTICE,
            f"replica {replica.identifier!r} provisioned at {replica.path}",
        )
    _report(Level.NOTICE, "provisioning complete.")


def _ensure_directory(path: Path) -> None:
    """Create ``path`` as a managed directory, refusing anything else.

    Raises:
        CloudDriveError: When ``path`` is a symlink or not a directory.
    """
    if path.is_symlink() or (path.exists() and not path.is_dir()):
        raise CloudDriveError(
            f"path {path} is not a managed directory; fix manually and re-apply"
        )
    path.mkdir(parents=True, exist_ok=True)


@dataclass(frozen=True, slots=True)
class _Effects:
    """Every side effect the convergence needs, named once."""

    instance: Callable[[str, str], str]
    """Return the folder-qualified instance id for one task name."""

    run_task: Callable[[str], None]
    """Register one scheduled task from the program that declares it."""

    write: Callable[[Path, str], None]
    """Write one file."""


def _default_effects() -> _Effects:
    """Return the effects bound to the real scheduled-task boundary."""
    return _Effects(
        run_task=_run_task,
        write=fs.write_text,
        instance=_instance_id,
    )


def _run_task(script: str) -> None:
    """Register one scheduled task through PowerShell.

    Raises:
        CloudDriveError: When the registration fails, because the mount would then
            never start.
    """
    completed = process.run(
        (process.executable("powershell"), "-NoProfile", "-Command", script),
        check=False,
    )
    if not completed.ok:
        raise CloudDriveError(
            f"failed to register the mount task (exit {completed.returncode}): "
            f"{completed.stderr}"
        )


def _instance_id(task_folder: str, task_name: str) -> str:
    """Return the folder-qualified instance id the watchdog resolves.

    A bare task name would write a registry record that the watchdog's loop
    detection never reads.
    """
    return f"{task_folder}{task_name}"


def _register(
    *,
    name: str,
    mount: Mount,
    home: Path,
    repo_root: Path,
    rclone_dir: Path,
    log_dir: Path,
    effects: _Effects,
) -> None:
    """Write one mount's wrapper and register the task that runs it.

    Raises:
        CloudDriveError: When the task cannot be registered, because a mount with
            no task would silently never start.
    """
    wrapper_path = log_dir / f"mount-{mount.identifier}.ps1"
    content = wrapper(
        instance=name,
        rclone_dir=rclone_dir,
        runner=repo_root / _RUNNER,
        repo_root=repo_root,
        mount_point=mount.path,
        remote_spec=f"{mount.remote_name}:{mount.remote_path}",
        arguments=arguments(mount),
        log_file=log_dir / "mount.log",
        stdout_log=log_dir / "stdout.log",
        stderr_log=log_dir / "stderr.log",
        password_file=home / _CONFIG_PASS if (home / _CONFIG_PASS).is_file() else None,
    )
    effects.write(wrapper_path, content)
    task_name = f"NucleusCloudMount-{mount.identifier}"
    effects.run_task(_task_script(task_name, wrapper_path))


def _task_script(task_name: str, wrapper_path: Path) -> str:
    """Return the program that registers one mount's logon task.

    The settings are the original's: restart on failure is defence in depth for a
    dead wrapper process, bounded so a broken install cannot restart forever, and
    an unlimited execution time so the supervisor loop is never killed.
    """
    user = 'if ($env:USERDOMAIN) { "$env:USERDOMAIN\\$env:USERNAME" } else { $env:USERNAME }'
    action = (
        "$action = New-ScheduledTaskAction -Execute 'pwsh.exe' -Argument '"
        "-WindowStyle Hidden -NoLogo -ExecutionPolicy Bypass -NoProfile -File "
        + _QUOTE
        + str(wrapper_path)
        + _QUOTE
        + "'"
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
                f"Get-ScheduledTask -TaskName '{task_name}' -TaskPath '{_TASK_PATH}' "
                "| Unregister-ScheduledTask -Confirm:$false"
            ),
            (
                f"Register-ScheduledTask -TaskName '{task_name}' -TaskPath '{_TASK_PATH}' "
                "-Action $action -Trigger $trigger -Settings $settings "
                "-Principal $principal -Force > $null"
            ),
        )
    )


def _report(level: Level | None, message: str) -> None:
    """Write one console line for ``message``."""
    output.emit(
        _LABEL,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
