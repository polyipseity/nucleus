"""The daemons nucleus runs as a service process rather than a unit verb.

Each converts its supervisor's environment into the argv the vendor binary
expects, creating the state directories first. On POSIX they exec-and-wait: the
supervisor owns restart and logging, so nothing here retries or reports. The
Windows rclone mount is the exception: its scheduled task owns revival, so that
branch runs the retry loop the task expects.
"""

import os
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from nucleus import Invocation
from nucleus.core import output, process, stream
from nucleus.core.output import Level
from nucleus_cloud import main as cloud_main
from nucleus_svc import camilladsp_heartbeat as heartbeat
from nucleus_svc import console, context

# WHY: import the module rather than the function -- importing
# nucleus_windows.service_entries loads nucleus_integrations and nucleus_svc,
# which reaches this module before service_entries defines watchdog_main.
from nucleus_windows import service_entries

"""Public API of this module."""
__all__ = (
    "caddy",
    "camilladsp_heartbeat",
    "camilladsp_run",
    "jellyfin",
    "litellm_daemon",
    "rclone_mount",
    "replica_sync",
    "run",
)

"""The Caddyfile an unset ``CADDYFILE_PATH`` leaves to caddy's own default."""
_JELLYFIN_STATE_DEFAULT = "/Users/Shared/Jellyfin"

"""The label CamillaDSP lines carry."""
_CAMILLADSP = "camilladsp-run"

"""The label LiteLLM lines carry."""
_LITELLM = "litellm-daemon"

"""The label rclone-mount lines carry."""
_RCLONE = "rclone-mount"

"""The CamillaDSP websocket port an unset ``WS_PORT`` leaves."""
_DEFAULT_WS_PORT = "1234"

"""The CamillaDSP state file, relative to the invoking user's home."""
_DEFAULT_STATE_FILE = Path(".local/state/camilladsp/statefile.yml")

"""The delay between one Windows rclone exit and the next attempt.

WHY 30: the cadence is the policy, identical to launchd ThrottleInterval and
systemd RestartSec on the POSIX hosts.
"""
_RETRY_SECONDS = 30

"""How long one attempt gets to prove Redis is reachable."""
_REDIS_TIMEOUT_SECONDS = 1.0


def run(argv: Sequence[str]) -> int:
    """Dispatch on the leading daemon verb."""
    verbs = {
        "caddy": caddy,
        "camilladsp-heartbeat": camilladsp_heartbeat,
        "camilladsp-run": camilladsp_run,
        "jellyfin": jellyfin,
        "litellm-daemon": litellm_daemon,
        "rclone-mount": rclone_mount,
        "replica-sync": replica_sync,
        "watchdog": service_entries.watchdog_main,
    }
    if not argv or argv[0] not in verbs:
        console.error_line(f"usage: nucleus svc daemon {{{'|'.join(verbs)}}}")
        return 2
    return verbs[argv[0]](argv[1:])


def caddy(argv: Sequence[str]) -> int:
    """Run ``caddy run`` with its state under the managed root.

    ``XDG_CONFIG_HOME`` and ``XDG_DATA_HOME`` are redirected so the CA and the
    autosaved config land in the service root rather than in the operator's home.
    """
    root = context.user_root() / "caddy"
    config_dir = root / "config"
    data_dir = root / "data"
    for directory in (config_dir, data_dir):
        directory.mkdir(parents=True, exist_ok=True)
    os.environ["XDG_CONFIG_HOME"] = str(config_dir)
    os.environ["XDG_DATA_HOME"] = str(data_dir)
    caddyfile = os.environ.get("CADDYFILE_PATH") or (argv[0] if argv else "")
    return _exec(("caddy", "run", "--config", caddyfile, "--adapter", "caddyfile"))


def camilladsp_heartbeat(argv: Sequence[str]) -> int:
    """Run the resident playback-device binding loop.

    The loop is the only component that pushes a config, so nothing else here
    resolves a device. It keeps running with both runtime toggles off, which is
    what leaves the websocket API up for camillagui without binding a device.
    """
    return heartbeat.main(argv)


def camilladsp_run(argv: Sequence[str]) -> int:
    """Run camilladsp with no config and let the supervisor watch it.

    This never pushes a config. The heartbeat is the only pusher, which keeps one
    writer for the audio graph and lets ``camilladsp.enable`` gate binding in one
    place. Pushing here too meant two writers racing at boot, each tearing down
    and rebuilding the CoreAudio graph.
    """
    port = os.environ.get("WS_PORT") or _DEFAULT_WS_PORT
    state_file = Path.home() / _DEFAULT_STATE_FILE
    log_text = ""
    index = 0
    while index < len(argv):
        token = argv[index]
        index += 1
        match token:
            case "--port":
                port = _option(argv, index, port)
                index += 1
            case "--statefile":
                state_file = Path(_option(argv, index, str(state_file)))
                index += 1
            case "--logfile":
                log_text = _option(argv, index, log_text)
                index += 1
            case _:
                _error(_CAMILLADSP, f"unknown argument: {token}")
                return 1
    log_file = (
        Path(log_text) if log_text else context.log_dir() / "camilladsp/camilladsp.log"
    )
    state_file.parent.mkdir(parents=True, exist_ok=True)
    log_file.parent.mkdir(parents=True, exist_ok=True)
    if shutil.which("camilladsp") is None:
        _error(_CAMILLADSP, "camilladsp is required but was not found in PATH")
        return 1
    return _replace(
        (
            "camilladsp",
            "-p",
            port,
            "--statefile",
            str(state_file),
            "-w",
            "--no_config",
            "-o",
            str(log_file),
        ),
        _CAMILLADSP,
    )


def litellm_daemon(argv: Sequence[str]) -> int:
    """Start the LiteLLM gateway with SOPS-decrypted API key files.

    Usage: ``litellm-daemon <config> <poll_ticks> [KEYFILE:ENVVAR ...]``.
    ``LITELLM_CONFIG`` and ``LITELLM_EVAL_TIMEOUT`` may replace the first two
    positionals, and a poll count of zero reads a key file without waiting.
    """
    usage = "litellm-daemon <config> <poll_timeout> [KEYFILE:ENVVAR ...]"
    config = os.environ.get("LITELLM_CONFIG") or _argument(argv, 0)
    poll_text = os.environ.get("LITELLM_EVAL_TIMEOUT") or _argument(argv, 1)
    if config is None or poll_text is None:
        console.error_line(f"usage: {usage}")
        return 2
    ticks = _integer(poll_text, _LITELLM)
    if ticks is None:
        return 1
    for spec in argv[2:]:
        # WHY the last colon: a Windows keyfile path starts with a drive letter,
        # so the first colon there names no variable; a variable name never
        # carries one.
        keyfile, separator, variable = spec.rpartition(":")
        if not separator or not variable:
            _error(_LITELLM, f"invalid KEYFILE:ENVVAR pair {spec!r}")
            return 2
        value = _wait_for_keyfile(keyfile, ticks) if ticks > 0 else _read_file(keyfile)
        if value is not None:
            os.environ[variable] = value
    _database_url()
    if not _wait_for_redis():
        return 1
    log_config = os.environ.get("LITELLM_LOG_CONFIG", "")
    deadline_text = os.environ.get("LITELLM_LOG_CONFIG_WAIT_SECONDS") or "60"
    deadline = _integer(deadline_text, _LITELLM)
    if deadline is None:
        return 1
    if log_config and not Path(log_config).is_file():
        console.warn(
            f"waiting for the litellm logging config at {log_config} ...",
            label=_LITELLM,
        )
        remaining = deadline
        while remaining > 0 and not Path(log_config).is_file():
            time.sleep(5)
            remaining -= 5
    if log_config and not Path(log_config).is_file():
        _error(
            _LITELLM,
            f"LITELLM_LOG_CONFIG={log_config} does not exist after {deadline}s; "
            "home.activation.seedLitellmConfig did not converge",
        )
        return 1
    # WHY the flag is appended as its own argument rather than assembled into a
    # string: the macOS path has a space, and an unquoted expansion would split
    # it into a truncated value plus a stray positional.
    command = [
        "litellm",
        "--config",
        config,
        "--port",
        "4000",
        "--host",
        "127.0.0.1",
        "--drop_params",
    ]
    if log_config:
        command.extend(("--log_config", log_config))
    return _replace(tuple(command), _LITELLM)


def rclone_mount(argv: Sequence[str]) -> int:
    """Clean stale mount state and hand the mount to rclone.

    ``mount <instance> <log-file> <mount-point> <remote-spec> [rclone-flags...]``
    cleans and execs rclone in the foreground, so launchd KeepAlive or systemd
    ``Restart=always`` owns revival. ``clean <mount-point>`` is the systemd
    ``ExecStartPre`` pass. On Windows the scheduled task owns revival, so the
    same mode runs the retry loop instead of one pass.

    There is no health record, no attach loop, and no classification by design:
    rclone's own exit plus the retained log is the entire failure surface
    (rclone/rclone#9899: supervisors own backoff).
    """
    if not argv:
        _rclone_usage()
        return 2
    mode = argv[0]
    if mode == "clean":
        if len(argv) != 2:
            _rclone_usage()
            return 2
        if not _posix_tools():
            return 1
        _clean_mount_point(argv[1])
        return 0
    if mode != "mount" or len(argv) < 5:
        _rclone_usage()
        return 2
    instance, log_text, mount_point, remote = argv[1:5]
    arguments = (remote, mount_point, *argv[5:])
    log_file = Path(log_text)
    if _windows():
        return _windows_mount(instance, log_file, arguments)
    if not _posix_tools():
        return 1
    _clean_mount_point(mount_point)
    log_file.parent.mkdir(parents=True, exist_ok=True)
    return _exec_with_log(("rclone", "mount", *arguments), log_file)


def jellyfin(argv: Sequence[str]) -> int:
    """Run the media server with its config, data, cache, and log dirs pointed."""
    state = Path(
        os.environ.get("JELLYFIN_STATE_ROOT")
        or (argv[0] if argv else _JELLYFIN_STATE_DEFAULT)
    )
    log_dir = Path(
        os.environ.get("JELLYFIN_LOG_DIR")
        or (argv[1] if len(argv) > 1 else context.log_dir() / "jellyfin")
    )
    binary = os.environ.get("JELLYFIN_BIN") or (
        argv[2] if len(argv) > 2 else "jellyfin"
    )
    config_dir = state / "config"
    data_dir = state / "data"
    cache_dir = state / "cache"
    for directory in (config_dir, data_dir, cache_dir, log_dir):
        directory.mkdir(parents=True, exist_ok=True)
    return _exec(
        (
            binary,
            "--configdir",
            str(config_dir),
            "--datadir",
            str(data_dir),
            "--cachedir",
            str(cache_dir),
            "--logdir",
            str(log_dir),
        )
    )


def replica_sync(argv: Sequence[str]) -> int:
    """Run one scheduled replica sync through the cloud command.

    ``NUCLEUS_REPLICA_ID`` is required: a timer without it would sync every
    replica, which is not what a per-replica unit means.
    """
    replica_id = os.environ.get("NUCLEUS_REPLICA_ID")
    if not bool(replica_id):
        console.error_line("NUCLEUS_REPLICA_ID is required for a replica sync")
        return 2
    os.environ["NUCLEUS_REPO_ROOT"] = str(context.repository_root())

    return cloud_main(
        Invocation(
            "cloud",
            (
                "sync",
                "--replica-id",
                replica_id,
                "--repo-root",
                os.environ["NUCLEUS_REPO_ROOT"],
            ),
            frozenset(),
            {},
        )
    )


def _wait_for_keyfile(path: str, ticks: int) -> str | None:
    """Poll for ``path`` and return its value, warning once per missing tick.

    Called only when ``ticks`` is positive; POSIX hosts need the wait to cover
    the boot-time race with sops-install-secrets, which systemd on NixOS wins
    quickly enough without.
    """
    remaining = ticks
    while not Path(path).is_file() and remaining > 0:
        console.warn(f"waiting for {path} ...", label=_LITELLM)
        time.sleep(5)
        remaining -= 1
    if Path(path).is_file():
        return _read_file(path)
    console.warn(
        f"WARNING {path} not found after {ticks * 5}s, continuing without it",
        label=_LITELLM,
    )
    return None


def _read_file(path: str) -> str | None:
    """Return the file's text without trailing newlines, or ``None``.

    WHY the strip: bash's ``$(cat file)`` removes every trailing newline, and the
    exported value must stay identical to what the shell exported.
    """
    try:
        return Path(path).read_text(encoding="utf-8").rstrip("\n")
    except OSError:
        return None


def _database_url() -> None:
    """Build ``DATABASE_URL`` when every part of the connection is present.

    The host, port, database, and user come from the static unit environment;
    the password comes from the SOPS-decrypted ``POSTGRES_PASSWORD`` the keyfile
    loop exported. The owner must replace the placeholder in
    ``src/secrets/system.yml`` with a real password.
    """
    parts = (
        os.environ.get("LITELLM_POSTGRES_HOST"),
        os.environ.get("LITELLM_POSTGRES_PORT"),
        os.environ.get("LITELLM_POSTGRES_DATABASE"),
        os.environ.get("LITELLM_POSTGRES_USER"),
        os.environ.get("POSTGRES_PASSWORD"),
    )
    if not all(parts):
        return
    host, port, database, user, password = parts
    os.environ["DATABASE_URL"] = (
        f"postgresql://{user}:{password}@{host}:{port}/{database}"
    )


def _wait_for_redis() -> bool:
    """Wait for Redis when ``LITELLM_REDIS_POLL_TICKS`` opts in.

    launchd has no ordering primitive, unlike systemd's ``After=``, so the macOS
    daemon polls a TCP connect. A host that leaves the variable unset starts
    litellm immediately.
    """
    ticks_text = os.environ.get("LITELLM_REDIS_POLL_TICKS") or "0"
    ticks = _integer(ticks_text, _LITELLM)
    if ticks is None:
        return False
    if ticks <= 0:
        return True
    host = os.environ.get("LITELLM_REDIS_HOST") or "127.0.0.1"
    port_text = os.environ.get("LITELLM_REDIS_PORT") or "6379"
    port = _integer(port_text, _LITELLM)
    if port is None:
        return False
    remaining = ticks
    while remaining > 0 and not _redis_reachable(host, port):
        console.warn(f"waiting for Redis at {host}:{port} ...", label=_LITELLM)
        time.sleep(5)
        remaining -= 1
    if remaining == 0 and not _redis_reachable(host, port):
        console.warn(
            f"WARNING Redis not reachable at {host}:{port} after timeout, "
            "starting litellm anyway (it will reconnect)",
            label=_LITELLM,
        )
    return True


def _redis_reachable(host: str, port: int) -> bool:
    """Return whether a TCP connection to Redis succeeds."""
    try:
        with socket.create_connection((host, port), timeout=_REDIS_TIMEOUT_SECONDS):
            return True
    except OSError:
        return False


def _argument(argv: Sequence[str], index: int) -> str | None:
    """Return ``argv[index]``, or ``None`` when the caller omitted it."""
    return argv[index] if index < len(argv) else None


def _integer(text: str, label: str) -> int | None:
    """Parse a whole number, reporting a bad value under ``label``."""
    try:
        return int(text)
    except ValueError:
        _error(label, f"expected a whole number, got {text!r}")
        return None


def _option(argv: Sequence[str], index: int, default: str) -> str:
    """Return the option's value, or ``default`` when the flag ends the line."""
    return argv[index] if index < len(argv) else default


def _windows() -> bool:
    """Return whether this process is the Windows scheduled-task payload."""
    return sys.platform == "win32"


def _posix_tools() -> bool:
    """Resolve ``mount`` and ``umount`` and put their directory on PATH.

    WHY: mount(8) and umount(8) are OS tools outside the managed profile, so
    they are resolved explicitly and prepended into PATH instead of trusted from
    an ambient PATH the unit does not control.
    """
    mount = shutil.which("mount")
    umount = shutil.which("umount")
    if mount is None:
        _error(_RCLONE, "mount(8) must be resolvable on PATH")
        return False
    if umount is None:
        _error(_RCLONE, "umount(8) must be resolvable on PATH")
        return False
    prefix = f"{Path(mount).parent}:{Path(umount).parent}"
    os.environ["PATH"] = f"{prefix}:{os.environ.get('PATH', '')}"
    return True


def _mounted(mount_point: str) -> bool:
    """Return whether the mount table carries an entry for ``mount_point``."""
    listing = process.run(("mount",), check=False).stdout
    return f" on {mount_point} (" in listing


def _clean_mount_point(mount_point: str) -> None:
    """Force-unmount a stale entry, then guarantee a fresh empty directory.

    Every step is best-effort because the mount may be healthy or already gone;
    the mount-table check after the poll is what decides, and rclone reports a
    real failure itself.
    """
    if _mounted(mount_point):
        # WHY silent: a stale unmount is best effort and the poll below re-checks.
        process.run(("umount", "-f", mount_point), check=False)
        interval_text = os.environ.get("NUCLEUS_TEST_POLL_INTERVAL") or "1"
        interval = float(interval_text)
        for _ in range(5):
            if not _mounted(mount_point):
                break
            time.sleep(interval)
    # WHY rmdir before mkdir: a mount torn down uncleanly can leave an inode the
    # kernel refuses to traverse; recreating the directory clears it. rmdir
    # fails harmlessly on a non-empty directory, which then stays put.
    # WHY silent: the recreate is best effort and rclone fails loudly if the path
    # stays bad.
    process.run(("rmdir", mount_point), check=False)
    Path(mount_point).mkdir(parents=True, exist_ok=True)


def _exec_with_log(argv: tuple[str, ...], log_file: Path) -> int:
    """Append ``argv``'s output to ``log_file``, then replace this process.

    WHY the dup2: the shell opened the log with ``>>`` at exec time, so the
    client inherits the file as stdout and stderr and the log stays the whole
    failure surface.
    """
    descriptor = os.open(log_file, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    os.dup2(descriptor, 1)
    os.dup2(descriptor, 2)
    if descriptor > 2:
        os.close(descriptor)
    return _replace(argv, _RCLONE)


def _windows_mount(instance: str, log_file: Path, arguments: tuple[str, ...]) -> int:
    """Supervise rclone on Windows, where the scheduled task owns revival."""
    log_file.parent.mkdir(parents=True, exist_ok=True)
    # WHY before the first attempt: a mount that fails silently would otherwise
    # leave no failure surface at all. Create the file only when missing so a
    # restart keeps the prior log.
    log_file.touch(exist_ok=True)
    while True:
        code = _stream(("rclone", "mount", *arguments), log_file)
        print(
            f"{instance}: rclone exited with status {code}; "
            f"retrying in {_RETRY_SECONDS}s",
            flush=True,
        )
        time.sleep(_RETRY_SECONDS)


def _stream(argv: tuple[str, ...], log_file: Path) -> int:
    """Run ``argv``, appending every merged output line to the log and stdout.

    WHY merged and live: this is the design's single failure surface per
    instance, and a manual run still shows rclone's output while the file keeps
    it, the way ``Tee-Object`` did.

    Raises:
        RuntimeError: When the child's output pipe could not be opened.
    """
    with log_file.open("a", encoding="utf-8", errors="replace") as log:
        handle = subprocess.Popen(
            list(argv),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        if handle.stdout is None:
            handle.terminate()
            handle.wait()
            raise RuntimeError(
                f"{_RCLONE}: process output pipe could not be opened for '{argv[0]}'"
            )
        for line in handle.stdout:
            log.write(line)
            log.flush()
            stream.forward_text(sys.stdout, line)
        return handle.wait()


def _rclone_usage() -> None:
    """Write the two accepted forms to stderr."""
    sys.stderr.write(
        "usage: nucleus svc daemon rclone-mount "
        "mount <instance> <log-file> <mount-point> <remote-spec> [rclone-flags...]\n"
    )
    sys.stderr.write("usage: nucleus svc daemon rclone-mount clean <mount-point>\n")


def _error(label: str, message: str) -> None:
    """Write one F1 error line under the daemon's own label."""
    output.emit(
        label,
        message,
        level=Level.ERROR,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )


def _exec(argv: tuple[str, ...]) -> int:
    """Run ``argv`` with the supervisor's streams and return its status."""
    try:
        return process.run(argv, check=False).returncode
    except OSError as error:
        console.error_line(f"{argv[0]} could not be started: {error}")
        return 1


def _replace(argv: tuple[str, ...], label: str) -> int:
    """Replace this process with ``argv``, keeping the supervisor's streams.

    WHY exec: launchd and systemd must supervise the vendor binary itself, not a
    Python wrapper, so a stop signal reaches it directly and the process tree
    stays correct.
    """
    try:
        os.execvpe(argv[0], list(argv), os.environ)
    except OSError as error:
        _error(label, f"{argv[0]} could not be started ({error}).")
        return 1
    return 1
