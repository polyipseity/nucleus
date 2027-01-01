"""Clearing and repairing the managed-service enable gates around a rebuild.

The registry tells which services exist on a host, ``svc`` clears each enable
gate before the rebuild and starts each missing job after it. The probes mirror ``resolve_target`` and
``job_loaded`` in ``src/nucleus_svc.supervisor``.
"""

import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, process, services, stream, sudo
from nucleus.core.command import command_argv
from nucleus.core.progress import Progress
from nucleus_apply import console
from nucleus_apply.console import ApplyError
from nucleus_svc import registry as registry_module
from nucleus_svc.console import SvcError

"""Public API of this module."""
__all__ = ("clear", "repair")

"""The label every gate line carries."""
_LABEL = "enable"

"""The label a gate state or session probe carries."""
_PROBE_LABEL = "gate"

"""The systemd ``is-enabled`` answers that mean the unit cannot be started."""
_DISABLED_STATES = frozenset({"not-found", "disabled", "masked"})


def clear(
    root: Path,
    host: str,
    *,
    report: stream.Report | None = None,
    stage: str = "preflight",
    progress: Progress | None = None,
) -> tuple[str, ...]:
    """Clear every managed enable gate for ``host`` and return the targets cleared.

    Raises:
        ApplyError: When the target listing or the enable pass fails.
    """
    try:
        targets = registry_module.gate_targets(root, host, report=report, stage=stage)
    except SvcError:
        console.die(f"could not list managed service targets for {host}", label=_LABEL)
    for target in targets:
        enabled = stream.run(
            command_argv(root / "src", "svc", "enable", target),
            display=stream.Display.HIDDEN,
            label="",
            reason=stream.HiddenReason.BACKGROUND,
            env=sudo.with_noninteractive_env({}),
            check=False,
            report=report,
            stage=stage,
            progress=progress,
        )
        if not enabled.ok:
            console.die(f"could not enable {target}", label=_LABEL)
    return targets


def repair(
    root: Path,
    host: str,
    targets: Sequence[str],
    *,
    prefix: tuple[str, ...],
    report: stream.Report | None = None,
    stage: str = "rebuild",
    progress: Progress | None = None,
) -> None:
    """Start every ``targets`` entry the rebuild left unloaded.

    A target that is already loaded is left alone, which is what keeps a
    successful activation from restarting a healthy daemon.
    """
    if not targets:
        return
    registry = _registry(root)
    seen: set[str] = set()
    for target in targets:
        if target in seen:
            continue
        seen.add(target)
        entry = _entry(registry, host, target)
        if entry is None:
            console.die(f"no registry entry for {target}", label=_LABEL)
        if not _loaded(entry, target, prefix=prefix, report=report, stage=stage):
            console.say(f"starting {target} after rebuild", label=_LABEL)
            started = stream.run(
                command_argv(root / "src", "svc", "start", target),
                display=stream.Display.HIDDEN,
                label="",
                reason=stream.HiddenReason.BACKGROUND,
                env=sudo.with_noninteractive_env({}),
                check=False,
                report=report,
                stage=stage,
                progress=progress,
            )
            if not started.ok:
                console.die(f"could not start {target}", label=_LABEL)


def _registry(root: Path) -> Mapping[str, jsonio.JSON]:
    """Return the parsed service registry."""
    try:
        return services.read_registry(services.registry_path(root))
    except services.ServicesError as error:
        raise ApplyError(str(error)) from error


def _entry(
    registry: Mapping[str, jsonio.JSON], host: str, target: str
) -> Mapping[str, jsonio.JSON] | None:
    """Return the registry host entry ``target`` resolves to, exact match first.

    WHY the prefix pass: a prefix-match row stands for every live instance, so
    an instance id that is not a registry key resolves through its row.
    """
    exact = _object(registry.get(target))
    if exact is not None:
        hosts = _object(exact.get("hosts"))
        if hosts is not None:
            found = _object(hosts.get(host))
            if found is not None:
                return found
    for value in registry.values():
        service = _object(value)
        if service is None:
            continue
        hosts = _object(service.get("hosts"))
        if hosts is None:
            continue
        entry = _object(hosts.get(host))
        if entry is None:
            continue
        if entry.get("prefixMatch") is not True:
            continue
        service = entry.get("service")
        if isinstance(service, str) and target.startswith(service):
            return entry
    return None


def _loaded(
    entry: Mapping[str, jsonio.JSON],
    target: str,
    *,
    prefix: tuple[str, ...],
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> bool:
    """Return whether the supervisor already holds ``target`` as a loaded job."""
    svc_type = entry.get("type")
    declared_scope = entry.get("scope")
    scope = declared_scope if isinstance(declared_scope, str) else "system"
    match svc_type:
        case "macos-launchctl":
            return _launchd_loaded(
                entry, target, scope, prefix=prefix, report=report, stage=stage
            )
        case "nixos-systemctl":
            return _systemd_loaded(entry, target, scope, report=report, stage=stage)
        case _:
            console.die(
                f"unsupported service type '{svc_type}' for {target}", label=_LABEL
            )


def _launchd_loaded(
    entry: Mapping[str, jsonio.JSON],
    target: str,
    scope: str,
    *,
    prefix: tuple[str, ...],
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> bool:
    """Return whether launchd knows ``target``, telling absence from a failed probe."""
    if shutil.which("launchctl") is None:
        console.die(f"launchctl is unavailable, cannot probe {target}", label=_LABEL)
    effective = prefix if scope == "system" else ()
    domain = entry.get("launchdDomain")
    resolved = _resolve_target(
        scope,
        domain if isinstance(domain, str) else "gui",
        _instance(entry, target),
        report=report,
        stage=stage,
    )
    print_probe = _probe(
        (*effective, "launchctl", "print", resolved), report=report, stage=stage
    )
    if print_probe.ok:
        return True
    if print_probe.returncode == 113:
        return False
    combined = print_probe.stdout + print_probe.stderr
    if "Could not find service" in combined or "could not find service" in combined:
        return False
    console.die(
        f"loaded-state probe for {target} failed with launchctl exit "
        f"{print_probe.returncode}",
        label=_LABEL,
    )


def _systemd_loaded(
    entry: Mapping[str, jsonio.JSON],
    target: str,
    scope: str,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> bool:
    """Return whether systemd holds ``target`` loaded, failing closed when unknown."""
    if shutil.which("systemctl") is None:
        console.die(f"systemctl is unavailable, cannot probe {target}", label=_LABEL)
    scope_flag = "--system" if scope == "system" else "--user"
    unit = _instance(entry, target)
    if not _systemd_enabled(unit, scope_flag, report=report, stage=stage):
        return False
    load_state = _probe(
        ("systemctl", scope_flag, "show", "-p", "LoadState", "--value", unit),
        report=report,
        stage=stage,
    )
    if not load_state.ok:
        console.die(f"could not read the load state of {target}", label=_LABEL)
    state = load_state.stdout.strip()
    if state == "loaded":
        return True
    if state in _DISABLED_STATES:
        return False
    console.die(f"unexpected load state '{state}' for {target}", label=_LABEL)


def _systemd_enabled(
    unit: str,
    scope_flag: str,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> bool:
    """Return whether ``unit`` has install information, as ``service_enabled`` asks."""
    probe = _probe(
        ("systemctl", scope_flag, "is-enabled", unit), report=report, stage=stage
    )
    state = probe.stdout.strip()
    # WHY the answer decides, not the status: ``is-enabled`` reports a switched-off
    # unit with a non-zero status, so only a run that answered nothing is unreadable.
    if not probe.ok and not state:
        console.die(f"could not read the enabled state of {unit}", label=_LABEL)
    return bool(state) and state not in _DISABLED_STATES


def _instance(entry: Mapping[str, jsonio.JSON], target: str) -> str:
    """Return the supervisor id ``target`` names: the target or the row's service."""
    if entry.get("prefixMatch") is True:
        return target
    service = entry.get("service")
    if isinstance(service, str):
        return service
    return target


def _resolve_target(
    scope: str,
    domain: str,
    label: str,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> str:
    """Return the launchd target ``supervisor_resolve_target`` builds."""
    if scope == "system":
        return f"system/{label}"
    uid = _session_uid(report=report, stage=stage)
    if domain == "gui":
        return f"gui/{uid}/{label}"
    if domain == "user":
        return f"user/{uid}/{label}"
    return f"{domain}/{uid}/{label}"


def _session_uid(*, report: stream.Report | None = None, stage: str = "rebuild") -> str:
    """Return the session owner's uid, the console user when this process is root."""
    probe = _probe(("id", "-u"), report=report, stage=stage)
    if not probe.ok:
        console.die("could not read the session uid", label=_LABEL)
    uid = probe.stdout.strip()
    if uid != "0":
        return uid
    # WHY: /dev/console is unreadable when nobody is logged in, and root is
    # then the only uid left, so an empty reading falls back to "0".
    console_owner = _probe(
        ("/usr/bin/stat", "-f%u", "/dev/console"), report=report, stage=stage
    )
    return console_owner.stdout.strip() or uid


def _probe(
    argv: Sequence[str],
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> process.Completed:
    """Run one state probe hidden, keeping its parsed output off every sink."""
    return stream.run(
        argv,
        display=stream.Display.HIDDEN,
        label=_PROBE_LABEL,
        reason=stream.HiddenReason.PROTOCOL,
        env=sudo.with_noninteractive_env({}),
        check=False,
        report=report,
        stage=stage,
    )


def _object(value: jsonio.JSON) -> Mapping[str, jsonio.JSON] | None:
    """Return ``value`` as a string-keyed object, or ``None`` when it is not one."""
    if not isinstance(value, Mapping):
        return None
    # WHY the cast: narrowing the recursive `JSON` alias's `Mapping` member drops
    # its type arguments, so name the shape the `isinstance` above just proved.
    return cast("Mapping[str, jsonio.JSON]", value)
