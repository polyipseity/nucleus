"""Starting, stopping, restarting, enabling and disabling one resolved instance.

Each action selects its platform arm, reports the outcome through the console,
and returns whether it succeeded. Every error path reports and returns a false
verdict rather than raising, so one failed action never ends a multi-service
run.
"""

import os
import sys
from collections.abc import Mapping, Sequence

from nucleus.core import jsonio, process, stream
from nucleus.core.identity import SVC
from nucleus_svc import (
    console,
    context,
    entries,
    host_services,
    mounts,
    ports,
    supervisor,
    timing,
)
from nucleus_svc import (
    registry as registry_module,
)

"""Public API of this module."""
__all__ = (
    "perform",
    "poll_ready",
    "poll_status",
    "warning",
)

"""How long a mount point may stay attached before the reload is refused."""
CLOUD_MOUNT_RELEASE_TIMEOUT = 30.0

"""How many ``poll_service_status`` checks and how long each waits."""
_STATUS_POLLS = 8

"""The seconds ``poll_service_status`` waits between checks."""
_STATUS_INTERVAL = 0.5


def warning(action: str, entry: Mapping[str, jsonio.JSON], enabled: bool | None) -> str:
    """Return the consequence a stop or start carries, or the empty string."""
    svc_type = entries.text(entry, "type")
    if action == "stop" and svc_type == "macos-launchctl":
        if entry.get("onDemand") is True:
            return ""
        return (
            "launchd restarts a persistent job after a stop, use --disable to "
            "stop it for good"
        )
    if action == "start" and enabled is False:
        return (
            "the service is not enabled, so it will not start on its own, "
            "use --enable to enable it"
        )
    if svc_type in host_services.SERVICE_TYPES:
        return host_services.warning(action, entry, enabled)
    return ""


def perform(
    registry: registry_module.Registry,
    action: str,
    name: str,
    entry: Mapping[str, jsonio.JSON],
    prefix_entry: Mapping[str, jsonio.JSON] | None,
    *,
    sudo_prefix: Sequence[str],
    stop_disable: bool = False,
) -> bool:
    """Run ``action`` on ``name`` and return whether it succeeded."""
    instance = entries.text(entry, "service") or entries.text(entry, "taskPath") or name
    mount = (
        registry.mount_point(prefix_entry, instance) if prefix_entry is not None else ""
    )
    match entries.text(entry, "type"):
        case "macos-launchctl":
            return _launchd(action, name, entry, mount, stop_disable, sudo_prefix)
        case "nixos-systemctl":
            return _systemd(action, name, entry, stop_disable, sudo_prefix)
        case "windows-native" | "windows-schtask" | "windows-user-autostart":
            return host_services.action(entry, action)
        case other:
            print(f'{{"error":"unsupported service type: {other}"}}')
            return False


def poll_status(
    name: str,
    entry: Mapping[str, jsonio.JSON],
    *,
    sudo_prefix: Sequence[str],
) -> tuple[dict[str, jsonio.JSON], bool]:
    """Return the first status that reports running, or the last one after the budget."""
    status: dict[str, jsonio.JSON] = supervisor.status(name, entry, sudo_prefix)
    for _ in range(_STATUS_POLLS):
        status = supervisor.status(name, entry, sudo_prefix)
        if status.get("running") is True:
            return status, True
        timing.sleep(_STATUS_INTERVAL)
    return status, False


def poll_ready(
    name: str,
    entry: Mapping[str, jsonio.JSON],
    *,
    sudo_prefix: Sequence[str],
) -> tuple[dict[str, jsonio.JSON], bool]:
    """Wait for the process, then for every declared port, before calling a start good."""
    status, running = poll_status(name, entry, sudo_prefix=sudo_prefix)
    if not running:
        return status, False
    for host, port in ports.extract(entry):
        if not port:
            continue
        if not ports.wait_for_port(port, 5):
            console.warn(f"{name} — running but port {port} on {host} not listening")
            return status, False
    return status, True


def _launchd(
    action: str,
    name: str,
    entry: Mapping[str, jsonio.JSON],
    mount: str,
    stop_disable: bool,
    sudo_prefix: Sequence[str],
) -> bool:
    """Run one launchd arm."""
    scope = registry_module.scope_of_entry(entry)
    domain = entries.text(entry, "launchdDomain", "gui")
    # WHY: the system domain is implied by scope and carries no uid.
    if scope == "system":
        domain = "system"
    svc_id = entries.text(entry, "service") or entries.text(entry, "taskPath")
    uid = context.real_uid()
    prefix = sudo_prefix if scope == "system" else ()
    service_target = supervisor.resolve_target(scope, domain, svc_id)
    if scope == "system":
        plist = f"/Library/LaunchDaemons/{svc_id}.plist"
    else:
        plist = f"{os.environ.get('HOME', '')}/Library/LaunchAgents/{svc_id}.plist"

    match action:
        case "status":
            supervisor.status(name, entry, sudo_prefix)
            return True
        case "start":
            enabled = _launchd_enabled(
                supervisor.bootstrap_domain(domain, uid), svc_id, prefix
            )
            note = warning("start", entry, enabled)
            if note:
                console.warn(note)
            ports.cleanup(entry)
            if not supervisor.recover(domain, svc_id, prefix, uid):
                start_domain = supervisor.bootstrap_domain(domain, uid)
                if supervisor.job_loaded(service_target, prefix):
                    stream.run(
                        (*prefix, "launchctl", "enable", service_target),
                        display=stream.Display.LIVE,
                        label=SVC.name,
                        out=sys.stderr,
                        err=sys.stderr,
                        check=False,
                    )
                    started = stream.run(
                        (*prefix, "launchctl", "start", svc_id),
                        display=stream.Display.LIVE,
                        label=SVC.name,
                        out=sys.stderr,
                        err=sys.stderr,
                        check=False,
                    )
                    if not started.ok:
                        console.error_line(
                            f"{name} — launchctl start failed: {_both(started)}"
                        )
                        return False
                else:
                    loaded, output = supervisor.bootstrap_plist(
                        start_domain, plist, service_target, prefix
                    )
                    if not loaded:
                        console.error_line(
                            f"{name} — launchctl bootstrap failed: {output}"
                        )
                        return False
            if mount:
                return _wait_attached(name, mount, service_target, prefix)
            return _ready(name, entry, "started", sudo_prefix=sudo_prefix)
        case "stop":
            if not stop_disable:
                note = warning("stop", entry, None)
                if note:
                    console.warn(note)
            stopped = stream.run(
                (*prefix, "launchctl", "kill", "SIGTERM", service_target),
                display=stream.Display.LIVE,
                label=SVC.name,
                out=sys.stderr,
                err=sys.stderr,
                check=False,
            )
            if not _wait_released(name, mount):
                return False
            return stopped.ok
        case "restart":
            ports.cleanup(entry)
            if mount:
                stream.run(
                    (*prefix, "launchctl", "kill", "SIGTERM", service_target),
                    display=stream.Display.LIVE,
                    label=SVC.name,
                    out=sys.stderr,
                    err=sys.stderr,
                    check=False,
                )
                if not _wait_released(name, mount):
                    return False
            if not supervisor.recover(domain, svc_id, prefix, uid):
                stream.run(
                    (*prefix, "launchctl", "kill", "SIGTERM", service_target),
                    display=stream.Display.LIVE,
                    label=SVC.name,
                    out=sys.stderr,
                    err=sys.stderr,
                    check=False,
                )
                for _ in range(5):
                    if "state = running" not in _print(prefix, service_target):
                        break
                    timing.sleep(1)
                if not supervisor.bootout_wait(service_target, prefix):
                    console.error_line(
                        f"{name} — launchctl bootout did not unload "
                        f"{service_target}, service not reloaded"
                    )
                    return False
                loaded, output = supervisor.bootstrap_plist(
                    supervisor.bootstrap_domain(domain, uid),
                    plist,
                    service_target,
                    prefix,
                )
                if not loaded:
                    console.error_line(f"{name} — launchctl bootstrap failed: {output}")
                    return False
                for _ in range(4):
                    if "state = running" in _print(prefix, service_target):
                        break
                    timing.sleep(0.5)
                if "state = running" not in _print(prefix, service_target):
                    stream.run(
                        (*prefix, "launchctl", "enable", service_target),
                        display=stream.Display.LIVE,
                        label=SVC.name,
                        out=sys.stderr,
                        err=sys.stderr,
                        check=False,
                    )
                    started = stream.run(
                        (*prefix, "launchctl", "start", svc_id),
                        display=stream.Display.LIVE,
                        label=SVC.name,
                        out=sys.stderr,
                        err=sys.stderr,
                        check=False,
                    )
                    if not started.ok:
                        console.error_line(
                            f"{name} — restart: failed to start service after reload"
                        )
            if mount:
                return _wait_attached(name, mount, service_target, prefix)
            return _ready(name, entry, "restarted", sudo_prefix=sudo_prefix)
        case "enable":
            enabled, output = supervisor.service_enable(service_target, prefix)
            if not enabled:
                console.error_line(f"{name} — launchctl enable failed: {output}")
                return False
            console.say(f"{name} — enabled")
            return True
        case "disable":
            disabled, output = supervisor.service_disable(service_target, prefix)
            if not disabled:
                console.error_line(f"{name} — launchctl disable failed: {output}")
                return False
            console.say(f"{name} — disabled and unloaded")
            return True
        case _:
            return False


def _systemd(
    action: str,
    name: str,
    entry: Mapping[str, jsonio.JSON],
    stop_disable: bool,
    sudo_prefix: Sequence[str],
) -> bool:
    """Run one systemd arm."""
    scope = registry_module.scope_of_entry(entry)
    scope_flag = ("--user",) if scope == "user" else ()
    privilege = sudo_prefix if scope == "system" else ()
    svc_id = entries.text(entry, "service") or entries.text(entry, "taskPath")
    match action:
        case "status":
            supervisor.status(name, entry, sudo_prefix)
            return True
        case "start":
            enabled_text = supervisor.systemd_state(
                scope_flag, "is-enabled", svc_id, sudo_prefix=privilege
            )
            # WHY only the exact disabled verdict: static and generated units are
            # not enabled but cannot be enabled.
            enabled = False if enabled_text == "disabled" else None
            note = warning("start", entry, enabled)
            if note:
                console.warn(note)
            ports.cleanup(entry)
            supervisor.systemd_run(scope_flag, "start", svc_id, sudo_prefix=privilege)
            return _ready(name, entry, "started", sudo_prefix=sudo_prefix)
        case "stop":
            if not stop_disable:
                note = warning("stop", entry, None)
                if note:
                    console.warn(note)
            supervisor.systemd_run(scope_flag, "stop", svc_id, sudo_prefix=privilege)
            return True
        case "restart":
            ports.cleanup(entry)
            supervisor.systemd_run(scope_flag, "restart", svc_id, sudo_prefix=privilege)
            return _ready(name, entry, "restarted", sudo_prefix=sudo_prefix)
        case "enable":
            supervisor.systemd_run(scope_flag, "enable", svc_id, sudo_prefix=privilege)
            return True
        case "disable":
            supervisor.systemd_run(scope_flag, "disable", svc_id, sudo_prefix=privilege)
            return True
        case _:
            return False


def _ready(
    name: str,
    entry: Mapping[str, jsonio.JSON],
    verb: str,
    *,
    sudo_prefix: Sequence[str],
) -> bool:
    """Report a start or restart that never became ready."""
    _status, ready = poll_ready(name, entry, sudo_prefix=sudo_prefix)
    if ready:
        return True
    console.warn(
        f"{name} — {verb} but not running, "
        f"{supervisor.diagnostic(entry, sudo_prefix)}, "
        f"check 'nucleus svc logs {name}'"
    )
    return False


def _wait_released(name: str, mount: str) -> bool:
    """Refuse to reload an agent while its previous volume is still attached."""
    if not mount:
        return True
    if mounts.wait_released(mount, CLOUD_MOUNT_RELEASE_TIMEOUT):
        return True
    console.error_line(
        f"{name} — mount point {mount} is still mounted after "
        f"{CLOUD_MOUNT_RELEASE_TIMEOUT:g}s, not reloading the agent over a stale volume"
    )
    return False


def _wait_attached(
    name: str, mount: str, service_target: str, prefix: Sequence[str]
) -> bool:
    """Wait for the volume, which is the success criterion, not the job's state."""
    if not mount:
        return True
    budget = _attach_budget()
    if budget is None:
        console.error_line(
            f"{name} — services.json cloud-drive.lifecycle."
            "mountAttachTimeoutSeconds is missing or invalid"
        )
        return False
    if mounts.remount_until(mount, service_target, prefix, budget):
        console.say(f"{name} — {mount} is mounted")
        return True
    console.error_line(
        f"{name}: {mount} did not attach within {budget:g}s, "
        f"check 'nucleus cloud status' and 'nucleus svc logs {name}'"
    )
    return False


def _attach_budget() -> float | None:
    """Return ``cloud-drive.lifecycle.mountAttachTimeoutSeconds``, or ``None``."""
    document = context.services_document()
    cloud = context.object_of(document.get("cloud-drive"))
    if cloud is None:
        return None
    lifecycle = context.object_of(cloud.get("lifecycle"))
    if lifecycle is None:
        return None
    value = lifecycle.get("mountAttachTimeoutSeconds")
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _launchd_enabled(
    domain_target: str, svc_id: str, prefix: Sequence[str]
) -> bool | None:
    """Return the enable gate one launchd job carries, or ``None`` when unknown."""
    answer = supervisor.service_enabled(domain_target, svc_id, prefix)
    if answer == "enabled":
        return True
    if answer == "disabled":
        return False
    return None


def _print(prefix: Sequence[str], service_target: str) -> str:
    """Return a launchctl print reply, stderr dropped."""
    completed = stream.run(
        (*prefix, "launchctl", "print", service_target),
        display=stream.Display.LIVE,
        label=SVC.name,
        out=sys.stderr,
        err=sys.stderr,
        check=False,
    )
    return completed.stdout


def _both(completed: process.Completed) -> str:
    """Return both captured streams of one completed child, trimmed."""
    return (completed.stdout + completed.stderr).strip()
