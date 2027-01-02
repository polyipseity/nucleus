"""The POSIX supervisor backends, one per host manager.

Each backend answers the questions :class:`nucleus_svc.watchdog._Supervisor`
already declares, so one rule table drives macOS, NixOS, and Windows. launchd and
systemd differ in how they address a job, so each backend binds its target in a
small frozen record and the seven callables take only the unit id, which is what
the shared contract passes.

A probe the manager cannot answer reports zero rather than raising, because zero
restarts is the truthful reading for a job that never ran. A verb reports its own
success, and :func:`adapter` wraps it so a failed repair raises instead of being
recorded as a successful one.
"""

import os
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import jsonio, stream
from nucleus.core.identity import SVC
from nucleus_svc import entries, registry, supervisor

"""Public API of this module."""
__all__ = ("Supervisor", "SupervisorError", "adapter")

"""Seconds to let the manager settle between the stop and the start that repairs it."""
SETTLE_SECONDS = 1

"""The ``systemctl`` scoping flag per nucleus scope."""
_SYSTEMD_SCOPE = {"system": "--system", "user": "--user"}

"""The states ``systemctl is-enabled`` reports for a unit the user switched off."""
_SYSTEMD_OFF = frozenset({"not-found", "disabled", "masked"})


class SupervisorError(RuntimeError):
    """Raised when a supervisor command cannot be run at all."""


@dataclass(frozen=True, slots=True)
class _Target:
    """One addressed job: what the manager calls it and how it is reached."""

    scope: str
    unit: str
    target: str
    prefix: tuple[str, ...]
    uid: int
    domain: str
    bootstrap: str


class Supervisor:
    """One host manager, reduced to the questions the watchdog asks."""

    __slots__ = (
        "enabled",
        "generation",
        "kind",
        "last_exit",
        "live",
        "repair",
        "start",
        "stop",
    )

    def __init__(
        self,
        kind: str,
        *,
        enabled: Callable[[str], bool],
        live: Callable[[str], bool],
        generation: Callable[[str], int],
        last_exit: Callable[[str], int],
        start: Callable[[str], bool],
        stop: Callable[[str], bool],
        repair: Callable[[str], bool],
    ) -> None:
        """Bind one backend's seven callables and its kind name."""
        self.kind = kind
        self.enabled = enabled
        self.live = live
        self.generation = generation
        self.last_exit = last_exit
        self.start = start
        self.stop = stop
        self.repair = repair


def adapter(
    entry: Mapping[str, jsonio.JSON],
    *,
    sudo_prefix: Sequence[str],
    report: stream.Report | None = None,
    stage: str = "apply",
) -> Supervisor:
    """Return the backend that owns ``entry``, chosen by its service type.

    The Windows service types have no backend here; :mod:`nucleus_svc.watchdog`
    answers those. Raising rather than guessing keeps a mistyped host entry from
    silently resolving to the wrong manager.
    """
    kind = entries.text(entry, "type", "")
    service = entries.text(entry, "service")
    match kind:
        case "macos-launchctl":
            return launchd(
                registry.scope_of_entry(entry),
                service,
                entries.text(entry, "launchdDomain", "gui"),
                sudo_prefix=sudo_prefix,
                report=report,
                stage=stage,
            )
        case "nixos-systemctl":
            return systemd(
                registry.scope_of_entry(entry),
                service,
                sudo_prefix=sudo_prefix,
                report=report,
                stage=stage,
            )
        case _:
            raise SupervisorError(f"no POSIX supervisor for service type {kind!r}")


def launchd(
    scope: str,
    label: str,
    domain: str,
    *,
    sudo_prefix: Sequence[str],
    report: stream.Report | None = None,
    stage: str = "apply",
) -> Supervisor:
    """Return the launchd backend for one declared job."""
    uid = supervisor.session_uid(report=report, stage=stage)
    # WHY both spellings: the reload verbs take the bare domain name and compose
    # their own service target, while the enable probe takes the domain target,
    # so passing the composed target to both addressed gui/<uid>/<uid>/<label>.
    named = "system" if scope == "system" else (domain or "gui")
    bound = _Target(
        scope=scope,
        unit=label,
        target=supervisor.resolve_target(
            scope, named, label, report=report, stage=stage
        ),
        prefix=tuple(sudo_prefix) if scope == "system" else (),
        uid=uid,
        domain=named,
        bootstrap=supervisor.bootstrap_domain(named, uid),
    )

    return Supervisor(
        "launchd",
        enabled=lambda _unit: _launchd_enabled(bound, report=report, stage=stage),
        live=lambda _unit: _launchd_live(bound, report=report, stage=stage),
        generation=lambda _unit: _launchd_generation(bound, report=report, stage=stage),
        last_exit=lambda _unit: _launchd_last_exit(bound, report=report, stage=stage),
        start=lambda _unit: supervisor.recover(
            bound.domain,
            bound.unit,
            bound.prefix,
            bound.uid,
            report=report,
            stage=stage,
        ),
        stop=lambda _unit: supervisor.bootout_wait(
            bound.target, bound.prefix, report=report, stage=stage
        ),
        repair=lambda unit: _launchd_repair(bound, unit, report=report, stage=stage),
    )


def systemd(
    scope: str,
    unit: str,
    *,
    sudo_prefix: Sequence[str],
    report: stream.Report | None = None,
    stage: str = "apply",
) -> Supervisor:
    """Return the systemd backend for one declared unit."""
    flag = (_SYSTEMD_SCOPE.get(scope, "--user"),)
    privilege = tuple(sudo_prefix) if scope == "system" else ()

    return Supervisor(
        "systemd",
        enabled=lambda _unit: _systemd_enabled(
            flag, unit, privilege, report=report, stage=stage
        ),
        live=lambda _unit: (
            "Active: active"
            in supervisor.systemd_state(
                flag, "status", unit, sudo_prefix=privilege, report=report, stage=stage
            )
        ),
        generation=lambda _unit: _int_or_zero(
            supervisor.systemd_show(
                flag,
                unit,
                "NRestarts",
                sudo_prefix=privilege,
                report=report,
                stage=stage,
            )
        ),
        last_exit=lambda _unit: _int_or_zero(
            supervisor.systemd_show(
                flag,
                unit,
                "ExecMainStatus",
                sudo_prefix=privilege,
                report=report,
                stage=stage,
            )
        ),
        start=lambda _unit: (
            supervisor.systemd_run(
                flag, "start", unit, sudo_prefix=privilege, report=report, stage=stage
            ).ok
        ),
        stop=lambda _unit: (
            supervisor.systemd_run(
                flag, "stop", unit, sudo_prefix=privilege, report=report, stage=stage
            ).ok
        ),
        repair=lambda _unit: (
            supervisor.systemd_run(
                flag,
                "restart",
                unit,
                sudo_prefix=privilege,
                report=report,
                stage=stage,
            ).ok
        ),
    )


def _launchd_enabled(
    bound: _Target, *, report: stream.Report | None = None, stage: str = "apply"
) -> bool:
    """Return whether the job is installed and the user has not switched it off.

    The plist check comes first: a declared-but-uninstalled job must read as not
    enabled so the watchdog reports it as not loaded instead of starting a plist
    that does not exist.
    """
    if not _launchd_plist(bound.scope, bound.unit).is_file():
        return False
    return (
        supervisor.service_enabled(
            bound.bootstrap, bound.unit, bound.prefix, report=report, stage=stage
        )
        == "enabled"
    )


def _launchd_live(
    bound: _Target, *, report: stream.Report | None = None, stage: str = "apply"
) -> bool:
    """Return whether launchd reports the job running."""
    return "state = running" in _launchctl_print(bound, report=report, stage=stage)


def _launchd_generation(
    bound: _Target, *, report: stream.Report | None = None, stage: str = "apply"
) -> int:
    """Return the job's monotonic run count, the token the watchdog diffs."""
    return _after_marker(_launchctl_print(bound, report=report, stage=stage), "runs =")


def _launchd_last_exit(
    bound: _Target, *, report: stream.Report | None = None, stage: str = "apply"
) -> int:
    """Return the job's last exit status as an integer, zero when it never exited."""
    return _after_marker(
        _launchctl_print(bound, report=report, stage=stage), "last exit code ="
    )


def _launchd_repair(
    bound: _Target,
    unit: str,
    *,
    report: stream.Report | None = None,
    stage: str = "apply",
) -> bool:
    """Stop the job, let launchd settle, and start it again."""
    if not supervisor.bootout_wait(
        bound.target, bound.prefix, report=report, stage=stage
    ):
        return False
    return supervisor.recover(
        bound.domain, bound.unit, bound.prefix, bound.uid, report=report, stage=stage
    )


def _systemd_enabled(
    flag: Sequence[str],
    unit: str,
    sudo_prefix: Sequence[str],
    *,
    report: stream.Report | None = None,
    stage: str = "apply",
) -> bool:
    """Return whether systemd considers the unit installed and not switched off."""
    state = supervisor.systemd_state(
        flag, "is-enabled", unit, sudo_prefix=sudo_prefix, report=report, stage=stage
    )
    return bool(state) and state not in _SYSTEMD_OFF


def _launchctl_print(
    bound: _Target, *, report: stream.Report | None = None, stage: str = "apply"
) -> str:
    """Return ``launchctl print`` output for the bound job."""
    return stream.run(
        (*bound.prefix, "launchctl", "print", bound.target),
        display=stream.Display.LIVE,
        label=SVC.name,
        out=sys.stderr,
        err=sys.stderr,
        check=False,
        report=report,
        stage=stage,
    ).stdout


def _launchd_plist(scope: str, label: str) -> Path:
    """Return the plist path a job installs to for ``scope``."""
    if scope == "system":
        return Path("/Library/LaunchDaemons") / f"{label}.plist"
    return (
        Path(os.environ.get("HOME", "")) / "Library" / "LaunchAgents" / f"{label}.plist"
    )


def _after_marker(printed: str, marker: str) -> int:
    """Return the leading integer after ``marker``, or zero when the marker is absent.

    ``launchctl`` writes values such as ``78: EX_CONFIG`` and ``(never exited)``,
    so only the leading integer is usable. Reading it is what makes the EX_CONFIG
    repair reachable, because ``78:`` never equals ``78``.
    """
    for line in printed.splitlines():
        if marker not in line:
            continue
        remainder = line.split(marker, 1)[1].strip()
        digits = ""
        for character in remainder:
            if character.isdigit() or (not digits and character == "-"):
                digits += character
                continue
            break
        return _int_or_zero(digits)
    return 0


def _int_or_zero(text: str) -> int:
    """Return ``text`` as an integer, or zero when the manager said nothing usable."""
    stripped = text.strip()
    if not stripped:
        return 0
    try:
        return int(stripped)
    except ValueError:
        return 0
