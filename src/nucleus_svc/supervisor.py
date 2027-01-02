"""The supervisor probes: launchd and systemd state, plus the launchctl verbs.

A system-scope launchd probe or action receives the active session prefix from
its caller, so a read fails fast instead of prompting inside a status table.
"""

import os
import platform
import re
import sys
from collections.abc import Mapping, Sequence
from typing import cast

from nucleus.core import jsonio, process, stream
from nucleus.core.identity import SVC
from nucleus.core.progress import Progress
from nucleus_svc import (
    console,
    context,
    entries,
    health_records,
    host_services,
    timing,
)

"""Public API of this module."""
__all__ = (
    "bootout_wait",
    "bootstrap_domain",
    "bootstrap_plist",
    "diagnostic",
    "job_loaded",
    "live_instances",
    "recover",
    "resolve_target",
    "service_disable",
    "service_enable",
    "service_enabled",
    "session_uid",
    "status",
)

"""The launchctl print replies that settle loaded-ness in either direction."""
_DEFINITIVE = (
    "state =",
    "pid =",
    "last exit code =",
    "Could not find service",
    "could not find service",
    "Bad request",
)

"""The service registry types this command drives."""
SUPPORTED_TYPES = frozenset({"macos-launchctl", "nixos-systemctl"})


def session_uid(*, report: stream.Report | None = None, stage: str = "apply") -> int:
    """Return the console user's uid, which a root process needs for the gui domain."""
    uid = context.uid()
    if uid != 0:
        return uid
    completed = stream.run(
        ("/usr/bin/stat", "-f%u", "/dev/console"),
        display=stream.Display.HIDDEN,
        label=SVC.name,
        reason=stream.HiddenReason.BACKGROUND,
        check=False,
        report=report,
        stage=stage,
    )
    answer = completed.stdout.strip()
    return int(answer) if answer.isdigit() else 0


def target(domain: str, uid: int, label: str) -> str:
    """Return the service target ``launchctl`` addresses for ``domain``."""
    match domain:
        case "system":
            return f"system/{label}"
        case "gui" | "user":
            return f"{domain}/{uid}/{label}"
        case _:
            return f"{domain}/{uid}/{label}"


def resolve_target(
    scope: str,
    domain: str,
    label: str,
    *,
    report: stream.Report | None = None,
    stage: str = "apply",
) -> str:
    """Return the target for ``scope``, ignoring a per-user domain for the system scope."""
    if scope == "system":
        return target("system", 0, label)
    return target(domain or "gui", session_uid(report=report, stage=stage), label)


def bootstrap_domain(domain: str, uid: int) -> str:
    """Return the domain target ``launchctl bootstrap`` takes."""
    match domain:
        case "system":
            return "system"
        case "gui" | "user":
            return f"{domain}/{uid}"
        case _:
            return f"{domain}/{uid}"


def job_loaded(
    service_target: str,
    prefix: Sequence[str] = (),
    *,
    report: stream.Report | None = None,
    stage: str = "apply",
    progress: Progress | None = None,
) -> bool:
    """Return whether launchd holds ``service_target``, telling absence from a failed read."""
    completed = stream.run(
        (*prefix, "launchctl", "print", service_target),
        display=stream.Display.HIDDEN,
        label=SVC.name,
        reason=stream.HiddenReason.BACKGROUND,
        check=False,
        report=report,
        stage=stage,
        progress=progress,
    )
    return completed.ok


def service_enabled(
    domain_target: str,
    label: str,
    prefix: Sequence[str],
    *,
    report: stream.Report | None = None,
    stage: str = "apply",
) -> str:
    """Return ``enabled``, ``disabled``, or ``unknown``, reading only that exact pair of lines."""
    completed = stream.run(
        (*prefix, "launchctl", "print-disabled", domain_target),
        display=stream.Display.HIDDEN,
        label=SVC.name,
        reason=stream.HiddenReason.BACKGROUND,
        check=False,
        report=report,
        stage=stage,
    )
    if not completed.ok:
        return "unknown"
    output = completed.stdout
    if "disabled services" not in output:
        return "unknown"
    # WHY the quotes: without them a shorter label also matches a longer one
    # that starts the same way.
    if f'"{label}" => disabled' in output:
        return "disabled"
    if f'"{label}" => enabled' in output:
        return "enabled"
    return "unknown"


def service_enable(service_target: str, prefix: Sequence[str]) -> tuple[bool, str]:
    """Clear the disabled gate, leaving loading to ``start``."""
    completed = stream.run(
        (*prefix, "launchctl", "enable", service_target),
        display=stream.Display.LIVE,
        label=SVC.name,
        out=sys.stderr,
        err=sys.stderr,
        check=False,
    )
    return completed.ok, (completed.stdout + completed.stderr).strip()


def service_disable(service_target: str, prefix: Sequence[str]) -> tuple[bool, str]:
    """Set the disabled gate, then unload the job and wait for it to be absent."""
    completed = stream.run(
        (*prefix, "launchctl", "disable", service_target),
        display=stream.Display.LIVE,
        label=SVC.name,
        out=sys.stderr,
        err=sys.stderr,
        check=False,
    )
    if not completed.ok:
        return False, (completed.stdout + completed.stderr).strip()
    if not bootout_wait(service_target, prefix):
        return False, f"launchctl bootout did not unload {service_target}"
    return True, ""


def bootout_wait(
    service_target: str,
    prefix: Sequence[str],
    *,
    report: stream.Report | None = None,
    stage: str = "apply",
    progress: Progress | None = None,
) -> bool:
    """Unload ``service_target`` and wait until launchd no longer knows it.

    macOS 26+ unloads asynchronously, so a bootstrap issued right after a
    bootout can fail with "Bootstrap failed: 5" while the job is still loaded.
    ``--wait`` covers that; the poll covers older macOS, which lacks the flag.

    The unload is hidden because ``launchctl bootout`` reports an unloaded job
    as "Could not find service", which the poll below already decides.

    The version comes from the standard library rather than from a ``sw_vers``
    child: ``/usr/bin/sw_vers`` exists only on macOS, and spawning an absolute
    path a host lacks raises instead of answering, which ended the action before
    it could report anything. A host with no macOS version answers the empty
    string and takes the polled branch.
    """
    major = platform.mac_ver()[0].split(".", 1)[0]
    if major.isdigit() and int(major) >= 26:
        stream.run(
            (*prefix, "launchctl", "bootout", "--wait", service_target),
            display=stream.Display.HIDDEN,
            label=SVC.name,
            reason=stream.HiddenReason.BACKGROUND,
            check=False,
            report=report,
            stage=stage,
            progress=progress,
        )
    else:
        stream.run(
            (*prefix, "launchctl", "bootout", service_target),
            display=stream.Display.HIDDEN,
            label=SVC.name,
            reason=stream.HiddenReason.BACKGROUND,
            check=False,
            report=report,
            stage=stage,
            progress=progress,
        )
    interval = _poll_interval(0.5)
    for _ in range(_attempts(5.0, interval)):
        if not job_loaded(
            service_target, prefix, report=report, stage=stage, progress=progress
        ):
            return True
        timing.sleep(interval)
    return False


def bootstrap_plist(
    domain: str,
    plist: str,
    service_target: str,
    prefix: Sequence[str],
    *,
    report: stream.Report | None = None,
    stage: str = "apply",
    progress: Progress | None = None,
) -> tuple[bool, str]:
    """Load ``plist`` into ``domain``, retrying the asynchronous-unload race.

    The bootstrap is hidden because launchd answers a job it already holds with
    "Bad request", which the ``job_loaded`` probe above already decides.
    """
    if job_loaded(
        service_target, prefix, report=report, stage=stage, progress=progress
    ):
        return True, ""
    output = ""
    for _ in range(3):
        completed = stream.run(
            (*prefix, "launchctl", "bootstrap", domain, plist),
            display=stream.Display.HIDDEN,
            label=SVC.name,
            reason=stream.HiddenReason.BACKGROUND,
            check=False,
            report=report,
            stage=stage,
            progress=progress,
        )
        if completed.ok:
            return True, ""
        output = (completed.stdout + completed.stderr).strip()
        if "Bootstrap failed: 5:" in output:
            bootout_wait(
                service_target, prefix, report=report, stage=stage, progress=progress
            )
            continue
        break
    return False, output


def recover(
    domain: str,
    label: str,
    prefix: Sequence[str],
    uid: int,
    *,
    report: stream.Report | None = None,
    stage: str = "apply",
) -> bool:
    """Reload a job stuck in a state ``launchctl start`` cannot clear.

    Spawn-scheduled, waiting, and exit 78 (``EX_CONFIG``, which launchd will not
    retry) all need a full bootout and bootstrap to clear the exit memory.
    """
    service_target = target(domain, uid, label)
    completed = stream.run(
        (*prefix, "launchctl", "print", service_target),
        display=stream.Display.HIDDEN,
        label=SVC.name,
        reason=stream.HiddenReason.BACKGROUND,
        check=False,
        report=report,
        stage=stage,
    )
    output = completed.stdout
    if not any(
        marker in output
        for marker in (
            "state = spawn scheduled",
            "state = waiting",
            "last exit code = 78",
        )
    ):
        return False
    if domain == "system":
        plist = f"/Library/LaunchDaemons/{label}.plist"
    else:
        plist = f"{os.environ.get('HOME', '')}/Library/LaunchAgents/{label}.plist"
    if not bootout_wait(service_target, prefix, report=report, stage=stage):
        console.error_line(
            f"{label} — launchctl bootout did not unload {service_target}"
        )
        return False
    loaded, output = bootstrap_plist(
        bootstrap_domain(domain, uid),
        plist,
        service_target,
        prefix,
        report=report,
        stage=stage,
    )
    if loaded:
        return True
    console.error_line(f"{label} — launchctl bootstrap failed: {output}")
    return False


def live_instances(
    entry: Mapping[str, jsonio.JSON],
    sudo_prefix: Sequence[str] = (),
    *,
    report: stream.Report | None = None,
    stage: str = "apply",
) -> tuple[str, ...]:
    """Return the live runtime ids ``entry`` stands for, sorted as ``LC_ALL=C`` sorts."""
    if entry.get("prefixMatch") is not True:
        return ()
    prefix = entries.text(entry, "service")
    if not prefix:
        return ()
    match entry.get("type"):
        case "macos-launchctl":
            matches = _launchd_instances(
                entry, prefix, sudo_prefix, report=report, stage=stage
            )
        case "nixos-systemctl":
            matches = _systemd_instances(
                entry, prefix, sudo_prefix, report=report, stage=stage
            )
        case _:
            return ()
    if not matches:
        return ()
    return tuple(sorted(set(matches)))


def status(
    name: str,
    entry: Mapping[str, jsonio.JSON],
    sudo_prefix: Sequence[str] = (),
) -> dict[str, jsonio.JSON]:
    """Return the supervisor state of ``name`` in a stable key order."""
    svc_type = entries.text(entry, "type")
    svc_id = entries.text(entry, "service") or entries.text(entry, "taskPath")
    platform: dict[str, jsonio.JSON]
    match svc_type:
        case "macos-launchctl":
            platform = _macos_status(entry, svc_id, sudo_prefix)
        case "nixos-systemctl":
            platform = _systemd_status(entry, svc_id, sudo_prefix)
        case "windows-native" | "windows-schtask" | "windows-user-autostart":
            platform = host_services.status(entry)
        case _:
            platform = {
                "status": "unknown",
                "running": False,
                "enabled": None,
                "pid": None,
                "state": None,
                "exitCode": None,
            }
    store = health_records.HealthStore.for_scope(_entry_scope(entry))
    if store.is_blocked(name):
        blocked: jsonio.JSON = store.field(name, "class")
        remedy: jsonio.JSON = store.field(name, "remedy") or None
    else:
        blocked = None
        remedy = None
    platform["blocked"] = blocked
    platform["blockedRemedy"] = remedy
    return platform


def _entry_scope(entry: Mapping[str, jsonio.JSON]) -> health_records.Scope:
    """Return the scope a registry host entry declares."""
    value = entry.get("scope")
    if value == "user":
        return "user"
    if value == "system":
        return "system"
    raise console.SvcError(
        f"service row declares scope {value!r}, expected 'user' or 'system'"
    )


def diagnostic(
    entry: Mapping[str, jsonio.JSON],
    sudo_prefix: Sequence[str] = (),
) -> str:
    """Return one short supervisor state line, or ``unreadable`` when nothing answered."""
    svc_type = entries.text(entry, "type")
    svc_id = entries.text(entry, "service")
    match svc_type:
        case "macos-launchctl":
            scope = _entry_scope(entry)
            domain = entries.text(entry, "launchdDomain", "gui")
            prefix = sudo_prefix if scope == "system" else ()
            service_target = resolve_target(scope, domain, svc_id)
            completed = stream.run(
                (*prefix, "launchctl", "print", service_target),
                display=stream.Display.HIDDEN,
                label=SVC.name,
                reason=stream.HiddenReason.BACKGROUND,
                check=False,
            )
            output = completed.stdout + completed.stderr
            state = _last_state_of(output)
            exit_code = _last_exit_of(output)
            if state:
                suffix = f", exit={exit_code}" if exit_code else ""
                return f"state={state}{suffix}"
            return "unreadable"
        case "nixos-systemctl":
            scope = _entry_scope(entry)
            scope_flag = ("--user",) if scope == "user" else ()
            privilege = sudo_prefix if scope == "system" else ()
            completed = stream.run(
                (
                    *privilege,
                    "systemctl",
                    *scope_flag,
                    "--no-pager",
                    "-l",
                    "status",
                    svc_id,
                ),
                display=stream.Display.HIDDEN,
                label=SVC.name,
                reason=stream.HiddenReason.BACKGROUND,
                check=False,
            )
            output = completed.stdout + completed.stderr
            for line in output.splitlines():
                if "Active: " in line:
                    return line.split("Active: ", 1)[1]
            return "unreadable"
        case "windows-native" | "windows-schtask" | "windows-user-autostart":
            state = host_services.status(entry).get("state")
            return (
                f"state={state}" if isinstance(state, str) and state else "unreadable"
            )
        case _:
            return "unreadable"


def systemd_state(
    scope_flag: Sequence[str],
    verb: str,
    unit: str,
    *,
    sudo_prefix: Sequence[str] = (),
    report: stream.Report | None = None,
    stage: str = "apply",
) -> str:
    """Return one ``systemctl is-`` answer, empty when the unit does not exist."""
    completed = stream.run(
        (*sudo_prefix, "systemctl", *scope_flag, verb, unit),
        display=stream.Display.HIDDEN,
        label=SVC.name,
        reason=stream.HiddenReason.BACKGROUND,
        check=False,
        report=report,
        stage=stage,
    )
    return completed.stdout.strip()


def systemd_show(
    scope_flag: Sequence[str],
    unit: str,
    prop: str,
    *,
    sudo_prefix: Sequence[str] = (),
    report: stream.Report | None = None,
    stage: str = "apply",
) -> str:
    """Return one ``systemctl show -p`` value, empty when the unit does not exist."""
    completed = stream.run(
        (*sudo_prefix, "systemctl", *scope_flag, "show", "-p", prop, unit),
        display=stream.Display.HIDDEN,
        label=SVC.name,
        reason=stream.HiddenReason.BACKGROUND,
        check=False,
        report=report,
        stage=stage,
    )
    value = completed.stdout.strip()
    return value.removeprefix(f"{prop}=")


def systemd_run(
    scope_flag: Sequence[str],
    verb: str,
    unit: str,
    *,
    sudo_prefix: Sequence[str] = (),
    report: stream.Report | None = None,
    stage: str = "apply",
) -> process.Completed:
    """Run one ``systemctl`` verb without raising on a non-zero status."""
    return stream.run(
        (*sudo_prefix, "systemctl", *scope_flag, verb, unit),
        display=stream.Display.LIVE,
        label=SVC.name,
        out=sys.stderr,
        err=sys.stderr,
        check=False,
        report=report,
        stage=stage,
    )


def _invoking_user_list_argv(label: str) -> tuple[str, ...]:
    """Return the elevated ``launchctl list`` argv for the invoking user's domain.

    Raises:
        SvcError: When an elevated run cannot name the invoking user, so no root
            or nobody domain is probed instead.
    """
    invoking = context.invoking_user()
    if invoking is None:
        raise console.SvcError(
            f"{label} — cannot resolve the invoking user while elevated, "
            "run as that user or with sudo so SUDO_USER and SUDO_UID are set"
        )
    return ("launchctl", "asuser", str(invoking.uid), "launchctl", "list")


def _macos_status(
    entry: Mapping[str, jsonio.JSON],
    svc_id: str,
    sudo_prefix: Sequence[str] = (),
) -> dict[str, jsonio.JSON]:
    """Probe one launchd job, telling an unreadable probe from a stopped job."""
    scope = _entry_scope(entry)
    domain = entries.text(entry, "launchdDomain", "gui")
    domain_prefix = sudo_prefix if scope == "system" else ()
    socket_activated = entry.get("socketActivated") is True
    list_line = ""
    running = True
    pid = ""
    print_output = ""
    definitive = True

    if scope == "user" and context.elevated():
        list_line = _launchctl_list_line(_invoking_user_list_argv(svc_id), svc_id)
    elif scope == "system":
        service_target = resolve_target(scope, domain, svc_id)
        completed = stream.run(
            (*domain_prefix, "launchctl", "print", service_target),
            display=stream.Display.HIDDEN,
            label=SVC.name,
            reason=stream.HiddenReason.PROTOCOL,
            check=False,
        )
        output = completed.stdout + completed.stderr
        definitive = completed.ok or any(marker in output for marker in _DEFINITIVE)
        if definitive:
            print_output = output
            if "state = running" in output:
                running = True
                pid = _pid_of(output)
            else:
                running = False
            list_line = _launchctl_list_line(
                (*domain_prefix, "launchctl", "list"), svc_id
            )
        if definitive and not pid and list_line:
            pid = _first_field(list_line)
    else:
        list_line = _launchctl_list_line((*domain_prefix, "launchctl", "list"), svc_id)

    if scope != "system":
        if not list_line:
            running = False
        else:
            pid = _first_field(list_line)
            last_exit = _second_field(list_line)
            if not pid and last_exit != "0":
                running = False
        if not running:
            # WHY capture-only: an absent service is the legitimate answer here,
            # so this print is parsed for its state and deliberately not forwarded.
            completed = stream.run(
                (
                    *domain_prefix,
                    "launchctl",
                    "print",
                    resolve_target(scope, domain, svc_id),
                ),
                display=stream.Display.HIDDEN,
                label=SVC.name,
                reason=stream.HiddenReason.PROTOCOL,
                check=False,
            )
            output = completed.stdout + completed.stderr
            print_output = output
            if "state = running" in output:
                running = True
                pid = _pid_of(output)

    if scope == "system":
        domain_target = bootstrap_domain("system", 0)
    else:
        domain_target = bootstrap_domain(domain or "gui", session_uid())
    enabled_text = service_enabled(domain_target, svc_id, domain_prefix)
    enabled: jsonio.JSON = None
    if enabled_text == "enabled":
        enabled = True
    elif enabled_text == "disabled":
        enabled = False

    status_text = ""
    state_text = ""
    exit_code = ""
    if not definitive:
        status_text = "unknown"
        running = False
        pid = ""
    elif running:
        status_text = "active"
    elif socket_activated:
        status_text = "listening"
        exit_code = _exit_of(print_output)
    else:
        status_text = "inactive"
        state_text = _state_of(print_output)
        exit_code = _exit_of(print_output)

    return {
        "status": status_text,
        "running": running,
        "enabled": enabled,
        "pid": int(pid) if pid.isdigit() else None,
        "state": state_text or None,
        "exitCode": int(exit_code) if _integer(exit_code) else None,
    }


def _systemd_status(
    entry: Mapping[str, jsonio.JSON],
    svc_id: str,
    sudo_prefix: Sequence[str] = (),
) -> dict[str, jsonio.JSON]:
    """Probe one systemd unit, keeping ``systemctl``'s own status words."""
    scope = _entry_scope(entry)
    scope_flag = ("--user",) if scope == "user" else ()
    privilege = sudo_prefix if scope == "system" else ()
    is_active = (
        systemd_state(scope_flag, "is-active", svc_id, sudo_prefix=privilege)
        or "inactive"
    )
    is_enabled = (
        systemd_state(scope_flag, "is-enabled", svc_id, sudo_prefix=privilege)
        or "disabled"
    )
    running = is_active == "active"
    pid = ""
    exit_code = ""
    if running:
        pid = systemd_show(scope_flag, svc_id, "MainPID", sudo_prefix=privilege)
        if pid == "0":
            pid = ""
    else:
        exit_code = systemd_show(
            scope_flag, svc_id, "ExecMainStatus", sudo_prefix=privilege
        )
    return {
        "status": is_active,
        "running": running,
        "enabled": is_enabled == "enabled",
        "pid": int(pid) if pid.isdigit() else None,
        "state": is_active or None,
        "exitCode": int(exit_code) if _integer(exit_code) else None,
    }


def _launchd_instances(
    entry: Mapping[str, jsonio.JSON],
    prefix: str,
    sudo_prefix: Sequence[str] = (),
    *,
    report: stream.Report | None = None,
    stage: str = "apply",
) -> tuple[str, ...]:
    """Return the launchd labels that start with ``prefix``."""
    scope = _entry_scope(entry)
    if scope == "user" and context.elevated():
        # WHY: root owns no user-scope launchd domain, so the elevated probe
        # addresses the invoking user's domain and reports a run that cannot
        # name that user instead of listing root's or nobody's.
        argv: tuple[str, ...] = _invoking_user_list_argv(prefix)
    else:
        privilege = sudo_prefix if scope == "system" else ()
        argv = (*privilege, "launchctl", "list")
    completed = stream.run(
        argv,
        display=stream.Display.HIDDEN,
        label=SVC.name,
        reason=stream.HiddenReason.PROTOCOL,
        check=False,
        report=report,
        stage=stage,
    )
    if not completed.ok:
        console.error_line(
            f"{prefix} — launchctl list failed with status {completed.returncode}"
        )
        return ()
    matches: list[str] = []
    for line in completed.stdout.splitlines()[1:]:
        fields = line.split()
        if len(fields) >= 3 and fields[2].startswith(prefix):
            matches.append(fields[2])
    return tuple(matches)


def _systemd_instances(
    entry: Mapping[str, jsonio.JSON],
    prefix: str,
    sudo_prefix: Sequence[str] = (),
    *,
    report: stream.Report | None = None,
    stage: str = "apply",
) -> tuple[str, ...]:
    """Return the systemd units that start with ``prefix``."""
    scope = _entry_scope(entry)
    scope_flag = ("--user",) if scope == "user" else ()
    privilege = sudo_prefix if scope == "system" else ()
    completed = stream.run(
        (
            *privilege,
            "systemctl",
            *scope_flag,
            "--no-pager",
            "list-units",
            "--all",
            f"{prefix}*",
            "--no-legend",
        ),
        display=stream.Display.HIDDEN,
        label=SVC.name,
        reason=stream.HiddenReason.BACKGROUND,
        check=False,
        report=report,
        stage=stage,
    )
    if not completed.ok:
        return ()
    matches: list[str] = []
    for line in completed.stdout.splitlines():
        fields = line.split()
        if fields and fields[0].startswith(prefix):
            matches.append(fields[0])
    return tuple(matches)


def _launchctl_list_line(argv: Sequence[str], label: str) -> str:
    """Return the first ``launchctl list`` row for ``label``."""
    completed = stream.run(
        argv,
        display=stream.Display.HIDDEN,
        label=SVC.name,
        reason=stream.HiddenReason.PROTOCOL,
        check=False,
    )
    if not completed.ok:
        return ""
    for line in completed.stdout.splitlines()[1:]:
        fields = line.split()
        if len(fields) >= 3 and fields[2] == label:
            return f"{fields[0]} {fields[1]}"
    return ""


def _first_field(line: str) -> str:
    """Return the first whitespace-separated field, with ``-`` read as absent."""
    fields = line.split()
    if not fields or fields[0] == "-":
        return ""
    return fields[0]


def _second_field(line: str) -> str:
    """Return the second whitespace-separated field, empty when there is none."""
    fields = line.split()
    return fields[1] if len(fields) > 1 else ""


def _pid_of(output: str) -> str:
    """Return the digits after ``pid = `` on the first line that carries them."""
    for line in output.splitlines():
        match = re.search(r".*pid = ([0-9]+)", line)
        if match is not None:
            return cast("str", match.group(1))
    return ""


def _state_of(output: str) -> str:
    """Return the first ``state = `` value in ``output``."""
    for line in output.splitlines():
        if "state = " in line:
            return line.rsplit("state = ", 1)[1]
    return ""


def _exit_of(output: str) -> str:
    """Return the first ``last exit code = `` value without its trailing detail."""
    for line in output.splitlines():
        if "last exit code = " in line:
            return line.rsplit("last exit code = ", 1)[1].split(":", 1)[0]
    return ""


def _last_state_of(output: str) -> str:
    """Return the last ``state = `` value, as the diagnostic formatter reads it."""
    values = [
        line.rsplit("= ", 1)[1] for line in output.splitlines() if "state =" in line
    ]
    return values[-1] if values else ""


def _last_exit_of(output: str) -> str:
    """Return the last ``last exit code`` value, as the diagnostic formatter reads it."""
    values = [
        line.rsplit("= ", 1)[1]
        for line in output.splitlines()
        if "last exit code" in line
    ]
    return values[-1] if values else ""


def _integer(text: str) -> bool:
    """Return whether ``text`` is a signed integer."""
    return re.fullmatch(r"-?[0-9]+", text) is not None


def _poll_interval(default: float) -> float:
    """Return the poll interval, honouring the suite's override."""
    raw = os.environ.get("NUCLEUS_TEST_POLL_INTERVAL")
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def _attempts(bound: float, interval: float) -> int:
    """Return how many ``interval`` polls fit in ``bound`` seconds, rounded up."""
    return int(bound / interval + 0.999999)
