"""Clearing and repairing the managed-service enable gates around a rebuild.

The registry tells which services exist on a host, ``svc`` clears each enable
gate before the rebuild and starts each missing job after it. The probes mirror
``supervisor_resolve_target``/``launchctl_job_loaded`` in
``src/scripts/lib/macos-launch-services.sh`` and ``supervisor_enabled`` in
``src/scripts/lib/supervisor-systemd.sh``; those files stay for ``scripts/svc.sh``.
"""

import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, process
from nucleus_apply import console
from nucleus_apply.console import ApplyError

"""Public API of this module."""
__all__ = ("clear", "repair")

"""The bash program that prints the host's concrete service targets."""
_TARGETS_PROGRAM = """set -euo pipefail
. "$1"
shift
service_targets_for_host "$@"
"""

"""The label every gate line carries."""
_LABEL = "enable"

"""The systemd ``is-enabled`` answers that mean the unit cannot be started."""
_DISABLED_STATES = frozenset({"not-found", "disabled", "masked"})


def clear(root: Path, host: str) -> tuple[str, ...]:
    """Clear every managed enable gate for ``host`` and return the targets cleared.

    Raises:
        ApplyError: When the enable pass or the target listing fails.
    """
    registry = root / "src" / "modules" / "services.json"
    svc = root / "scripts" / "svc.sh"
    enable = root / "src" / "scripts" / "services" / "managed-services-enable.sh"
    enabled = process.run(
        ("bash", str(enable), str(registry), host, str(svc)), check=False
    )
    if not enabled.ok:
        console.die(
            f"could not clear managed service enable gates for {host}", label=_LABEL
        )
    listed = process.run(
        (
            "bash",
            "-c",
            _TARGETS_PROGRAM,
            "nucleus-apply-targets",
            str(root / "src" / "scripts" / "lib" / "service-targets.sh"),
            str(registry),
            host,
        ),
        check=False,
    )
    if not listed.ok:
        console.die(f"could not list managed service targets for {host}", label=_LABEL)
    return tuple(line for line in listed.stdout.splitlines() if line)


def repair(root: Path, host: str, targets: Sequence[str]) -> None:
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
        if not _loaded(entry, target):
            console.say(f"starting {target} after rebuild", label=_LABEL)
            started = process.run(
                (str(root / "scripts" / "svc.sh"), "start", target), check=False
            )
            if not started.ok:
                console.die(f"could not start {target} after rebuild", label=_LABEL)


def _registry(root: Path) -> Mapping[str, jsonio.JSON]:
    """Return the parsed service registry."""
    document = _object(jsonio.read(root / "src" / "modules" / "services.json"))
    if document is None:
        raise ApplyError("the service registry is not a JSON object")
    return document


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


def _loaded(entry: Mapping[str, jsonio.JSON], target: str) -> bool:
    """Return whether the supervisor already holds ``target`` as a loaded job."""
    svc_type = entry.get("type")
    declared_scope = entry.get("scope")
    scope = declared_scope if isinstance(declared_scope, str) else "system"
    match svc_type:
        case "macos-launchctl":
            return _launchd_loaded(entry, target, scope)
        case "nixos-systemctl":
            return _systemd_loaded(entry, target, scope)
        case _:
            console.die(
                f"unsupported service type '{svc_type}' for {target}", label=_LABEL
            )


def _launchd_loaded(entry: Mapping[str, jsonio.JSON], target: str, scope: str) -> bool:
    """Return whether launchd knows ``target``, telling absence from a failed probe."""
    if shutil.which("launchctl") is None:
        console.die(f"launchctl is unavailable; cannot probe {target}", label=_LABEL)
    prefix: tuple[str, ...] = ("sudo",) if scope == "system" else ()
    domain = entry.get("launchdDomain")
    resolved = _resolve_target(
        scope,
        domain if isinstance(domain, str) else "gui",
        _instance(entry, target),
    )
    print_probe = process.run((*prefix, "launchctl", "print", resolved), check=False)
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


def _systemd_loaded(entry: Mapping[str, jsonio.JSON], target: str, scope: str) -> bool:
    """Return whether systemd holds ``target`` loaded, failing closed when unknown."""
    if shutil.which("systemctl") is None:
        console.die(f"systemctl is unavailable; cannot probe {target}", label=_LABEL)
    scope_flag = "--system" if scope == "system" else "--user"
    unit = _instance(entry, target)
    if not _systemd_enabled(unit, scope_flag):
        return False
    load_state = process.run(
        ("systemctl", scope_flag, "show", "-p", "LoadState", "--value", unit),
        check=False,
    )
    if not load_state.ok:
        console.die(f"could not read the load state of {target}", label=_LABEL)
    state = load_state.stdout.strip()
    if state == "loaded":
        return True
    if state in _DISABLED_STATES:
        return False
    console.die(f"unexpected load state '{state}' for {target}", label=_LABEL)


def _systemd_enabled(unit: str, scope_flag: str) -> bool:
    """Return whether ``unit`` has install information, as ``supervisor_enabled`` asks."""
    state = process.run(
        ("systemctl", scope_flag, "is-enabled", unit), check=False
    ).stdout.strip()
    return bool(state) and state not in _DISABLED_STATES


def _instance(entry: Mapping[str, jsonio.JSON], target: str) -> str:
    """Return the supervisor id ``target`` names: the target or the row's service."""
    if entry.get("prefixMatch") is True:
        return target
    service = entry.get("service")
    if isinstance(service, str):
        return service
    return target


def _resolve_target(scope: str, domain: str, label: str) -> str:
    """Return the launchd target ``supervisor_resolve_target`` builds."""
    if scope == "system":
        return f"system/{label}"
    uid = _session_uid()
    if domain == "gui":
        return f"gui/{uid}/{label}"
    if domain == "user":
        return f"user/{uid}/{label}"
    return f"{domain}/{uid}/{label}"


def _session_uid() -> str:
    """Return the session owner's uid, the console user when this process is root."""
    uid = process.run(("id", "-u"), check=False).stdout.strip()
    if uid != "0":
        return uid
    # WHY: /dev/console is unreadable when nobody is logged in, and root is
    # then the only uid left, so an empty reading falls back to "0".
    console_owner = process.run(("/usr/bin/stat", "-f%u", "/dev/console"), check=False)
    return console_owner.stdout.strip() or uid


def _object(value: jsonio.JSON) -> Mapping[str, jsonio.JSON] | None:
    """Return ``value`` as a string-keyed object, or ``None`` when it is not one."""
    if not isinstance(value, Mapping):
        return None
    # WHY the cast: narrowing the recursive `JSON` alias's `Mapping` member drops
    # its type arguments, so name the shape the `isinstance` above just proved.
    return cast("Mapping[str, jsonio.JSON]", value)
