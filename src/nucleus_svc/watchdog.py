"""The service watchdog: one rule table, applied every tick.

The rules, their order, and the health-record fields are shared policy, so
this module states them once for every host. Host-specific supervisor adapters
supply the enabled, liveness, generation, start, stop, and repair operations.

The rule order is load-bearing, not illustrative. Rule 2 must precede Rule 4,
because a block is never auto-cleared and only a reboot or an explicit
``nucleus apply`` re-arm clears one:

1. user-disabled, or not registered: report once, do nothing
2. blocked record: report once, do nothing
4b. record already says not-loaded: report once, no action until apply
3. live and looping: block and stop
5. live and broken (exit 78, EX_CONFIG): repair in place
6. live but failing its liveness probe: repair in place
4. not live and not blocked: start, the only revival path; a refused start is
   recorded as a restart, and the tick continues with the next instance
"""

import os
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, platform_, process, stream
from nucleus_svc import (
    entries,
    health_records,
    log_management,
    registry,
    service_instance,
    supervisor,
    supervisor_schtask,
    supervisor_scm,
    supervisors,
)

"""Public API of this module."""
__all__ = (
    "REPAIR_TIMEOUT_SECONDS",
    "TICK_SECONDS",
    "WatchdogError",
    "instance_targets",
    "iteration",
    "managed_services",
    "run",
    "test_instance",
)

"""The seconds between watchdog iterations."""
TICK_SECONDS = 300

"""The wall-clock bound a repair may take before it is abandoned."""
REPAIR_TIMEOUT_SECONDS = 30

"""The exit status a service uses to say its configuration is broken."""
EX_CONFIG = 78

"""The command name every line carries."""
_COMMAND = "service-watchdog"

"""The environment variable that overrides the services registry path."""
_SERVICES_JSON_ENV = "NUCLEUS_SERVICES_JSON"


def _host() -> str:
    """Return the ``services.json`` host section this process should read.

    ``NUCLEUS_HOST`` wins so any host resolves its own section from the same
    registry; otherwise the platform picks. An unsupported platform raises
    rather than reading entries for a host that cannot run them.
    """
    try:
        return platform_.host_name()
    except ValueError as error:
        raise WatchdogError(
            f"no registry host for platform {sys.platform!r}"
        ) from error


"""The status that means the bound elapsed before the repair finished."""
_TIMED_OUT = 124


class WatchdogError(RuntimeError):
    """A registry entry names a service kind no supervisor adapter owns, or a verb failed."""


"""The failures a supervisor adapter may raise at runtime."""
ProcessError = (OSError, process.CommandFailed, LookupError, WatchdogError)


@dataclass(frozen=True, slots=True)
class _Supervisor:
    """The adapter a service kind resolves to.

    SCM, Task Scheduler, launchd, and systemd expose the same eight operations, so
    the rule bodies take this and never branch on the kind. The three verbs raise
    on failure on Windows; a POSIX backend that reports a boolean instead is
    wrapped here, so a failed repair is never recorded as a successful one.
    """

    kind: str
    enabled: Callable[[str], bool]
    live: Callable[[str], bool]
    generation: Callable[[str], int]
    last_exit: Callable[[str], int]
    start: Callable[[str], None]
    stop: Callable[[str], None]
    repair: Callable[[str], None]


"""The adapter per ``services.json`` host type."""
_ADAPTERS = {
    "windows-native": _Supervisor(
        kind=supervisor_scm.kind(),
        enabled=supervisor_scm.enabled,
        live=supervisor_scm.live,
        generation=supervisor_scm.generation,
        last_exit=supervisor_scm.last_exit,
        start=supervisor_scm.start,
        stop=supervisor_scm.stop,
        repair=supervisor_scm.repair,
    ),
    "windows-schtask": _Supervisor(
        kind=supervisor_schtask.kind(),
        enabled=supervisor_schtask.enabled,
        live=supervisor_schtask.live,
        generation=supervisor_schtask.generation,
        last_exit=supervisor_schtask.last_exit,
        start=supervisor_schtask.start,
        stop=supervisor_schtask.stop,
        repair=supervisor_schtask.repair,
    ),
}


def managed_services(
    document: Mapping[str, jsonio.JSON],
    *,
    scope: str | None = None,
) -> tuple[tuple[str, Mapping[str, jsonio.JSON], Mapping[str, jsonio.JSON]], ...]:
    """Return ``(key, service, host entry)`` for every watchdog-managed entry.

    Registry-level blocks (``$schema``, ``$logging``), entries with no host
    section for the resolved host, omitted entries, and socket-activated or
    on-demand ones are excluded. A prefix-match entry is kept, and expanded per
    instance during the iteration.
    """
    kept: list[tuple[str, Mapping[str, jsonio.JSON], Mapping[str, jsonio.JSON]]] = []
    for key, value in document.items():
        if key.startswith("$"):
            continue
        service = _object(value)
        if service is None:
            continue
        hosts = _object(service.get("hosts"))
        if hosts is None:
            continue
        host_entry = _object(hosts.get(_host()))
        if host_entry is None:
            continue
        # WHY before the scope filter: a host that omits a service carries no
        # scope, and reading one there ends the whole tick before any other
        # service is checked.
        if host_entry.get("type") == "omitted":
            continue
        if scope is not None and registry.scope_of_entry(host_entry) != scope:
            continue
        if host_entry.get("socketActivated") is True:
            continue
        if host_entry.get("onDemand") is True:
            continue
        kept.append((key, service, host_entry))
    return tuple(kept)


def instance_targets(
    key: str,
    host_entry: Mapping[str, jsonio.JSON],
    *,
    configured: Sequence[str],
    live: Sequence[str],
) -> tuple[tuple[str, str, bool], ...]:
    """Return ``(instance, target, is_configured)`` for one registry entry.

    A prefix-match entry contributes every instance the user registry declares
    and every one the machine runs, so a declared-but-unregistered mount is
    reported rather than silently skipped.
    """
    if host_entry.get("prefixMatch") is not True:
        target = (
            _text(host_entry, "taskPath")
            if host_entry.get("type") == entries.SCHEDULED_TASK_TYPE
            else _text(host_entry, "service")
        )
        return ((key, target, False),)
    declared = set(configured)
    every = sorted(declared | set(live))
    return tuple((name, name, name in declared) for name in every)


def test_instance(
    instance: str,
    target: str,
    *,
    store: health_records.HealthStore,
    is_configured: bool,
    service: Mapping[str, jsonio.JSON],
    host_entry: Mapping[str, jsonio.JSON],
    endpoint: Mapping[str, jsonio.JSON] | None = None,
    probe: Callable[[Mapping[str, jsonio.JSON]], bool | None] | None = None,
    report: stream.Report | None = None,
    stage: str = "apply",
) -> str:
    """Apply the rule table to one instance and return the rule that decided it.

    ``store`` is the scope-bound health store of the instance's registry row.
    ``service`` is the service entry, which owns the firing model; ``host_entry``
    is its host-filtered entry. ``probe`` is the liveness probe, injected so a
    test can decide its answer. It receives the endpoint and returns ``True``,
    ``False``, or ``None`` for live, dead, and unknown.
    """
    adapter = _adapter(host_entry, report=report, stage=stage)
    if not adapter.enabled(target):
        if is_configured:
            _not_loaded(instance, store=store, report=report, stage=stage)
        return "user-disabled"
    if store.is_blocked(instance, report=report, stage=stage):
        _report_blocked(instance, store=store, report=report, stage=stage)
        return "blocked"
    if store.field(instance, "state") == "not-loaded":
        _not_loaded(instance, store=store, report=report, stage=stage)
        return "not-loaded"
    firing = registry.firing_kind(service)
    live = adapter.live(target)
    generation = adapter.generation(target)
    last_exit = adapter.last_exit(target)
    if live:
        return _while_live(
            instance,
            target,
            adapter,
            store=store,
            generation=generation,
            last_exit=last_exit,
            endpoint=endpoint,
            probe=probe,
            report=report,
            stage=stage,
        )
    if firing == "timer":
        return "timer-idle"
    _notice(f"{instance} is not running, starting it")
    try:
        adapter.start(target)
    except ProcessError as error:
        # WHY a recorded restart and not a block: the failure is one attempt, so
        # a transient one retries on the next tick and a permanent one reaches the
        # loop threshold through the same accounting as a restart.
        store.add_restart(instance, "start-failed", report=report, stage=stage)
        _warn(f"could not start {instance}: {error}")
        return "start-failed"
    return "started"


def iteration(
    document: Mapping[str, jsonio.JSON],
    *,
    scope: str | None = None,
    probe: Callable[[Mapping[str, jsonio.JSON]], bool | None] | None = None,
    report: stream.Report | None = None,
    stage: str = "apply",
) -> tuple[str, ...]:
    """Run the rule table once over every managed instance.

    Returns the ``"<instance>:<rule>"`` decisions, so a caller can log them and a
    test can assert them without reading the health store.
    """
    decisions: list[str] = []
    for key, service, host_entry in managed_services(document, scope=scope):
        if _adapter_or_none(host_entry, report=report, stage=stage) is None:
            _info(f"unsupported type {_text(host_entry, 'type')} for {key}")
            continue
        network = _object(service.get("network"))
        endpoint = None if network is None else _object(network.get("default"))
        configured, live = _prefix_instances(host_entry, report=report, stage=stage)
        prefix = host_entry.get("prefixMatch") is True
        for instance, target, is_configured in instance_targets(
            key, host_entry, configured=configured, live=live
        ):
            entry = (
                entries.instance_entry(host_entry, instance) if prefix else host_entry
            )
            store = health_records.HealthStore.for_scope(
                registry.scope_of_document(document, instance)
            )
            decision = test_instance(
                instance,
                target,
                store=store,
                is_configured=is_configured,
                service=service,
                host_entry=entry,
                endpoint=endpoint,
                probe=probe,
                report=report,
                stage=stage,
            )
            decisions.append(f"{instance}:{decision}")
    return tuple(decisions)


def _prefix_instances(
    host_entry: Mapping[str, jsonio.JSON],
    *,
    report: stream.Report | None = None,
    stage: str = "apply",
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Return the configured and live ids a prefix-match entry expands to.

    Windows scheduled-task entries resolve through the Windows-only helpers.
    POSIX entries read configured ids from the user registry and live ids from
    the host manager, so a missing mount or unit never reaches a Windows probe.
    """
    if host_entry.get("prefixMatch") is not True:
        return (), ()
    kind = _text(host_entry, "type")
    if kind == entries.SCHEDULED_TASK_TYPE:
        return (
            service_instance.configured_instance_list(host_entry),
            service_instance.prefix_instance_list(
                host_entry, report=report, stage=stage
            ),
        )
    if kind in supervisor.SUPPORTED_TYPES:
        host = _host()
        return (
            entries.configured_instance_ids(
                host_entry, registry.configured_mounts(host)
            ),
            supervisor.live_instances(host_entry, report=report, stage=stage),
        )
    return (), ()


def run(
    *,
    oneshot: bool,
    probe: Callable[[Mapping[str, jsonio.JSON]], bool | None] | None = None,
    sleep: Callable[[float], None] | None = None,
    scope: str | None = None,
    report: stream.Report | None = None,
    stage: str = "apply",
) -> int:
    """Run the watchdog once, or forever, and return the exit status."""
    sleeper = time.sleep if sleep is None else sleep
    document = _object(jsonio.read(_services_path()))
    if document is None:
        _info(f"services registry is not an object at {_services_path()}")
        return 1
    while True:
        for decision in iteration(
            document, probe=probe, scope=scope, report=report, stage=stage
        ):
            _info(decision)
        if oneshot:
            return 0
        sleeper(TICK_SECONDS)


def _while_live(
    instance: str,
    target: str,
    adapter: _Supervisor,
    *,
    store: health_records.HealthStore,
    generation: int,
    last_exit: int,
    endpoint: Mapping[str, jsonio.JSON] | None,
    probe: Callable[[Mapping[str, jsonio.JSON]], bool | None] | None,
    report: stream.Report | None = None,
    stage: str = "apply",
) -> str:
    """Apply the live-service rules: loop, broken, wedged, then healthy.

    The health record is the only place a restart is counted, so the
    supervisor's generation token is folded in here. One restart per observed
    change, never ``current - stored``: the token is a run count on POSIX but a
    process identity or start time on Windows, so a difference would fabricate
    thousands of restarts out of one.
    """
    stored = store.field(instance, "generation")
    if stored is not None:
        if generation != stored:
            store.add_restart(instance, "supervisor", report=report, stage=stage)
        else:
            store.set_success(instance, report=report, stage=stage)
    store.set_field(instance, "generation", generation, report=report, stage=stage)
    store.set_last_exit_code(instance, last_exit, report=report, stage=stage)
    if store.is_looping(instance):
        _notice(f"{instance} is looping, stopping it")
        store.set_blocked(
            instance, "crash-loop", "restart-loop", report=report, stage=stage
        )
        try:
            adapter.stop(target)
        except ProcessError as error:
            _warn(f"could not stop {instance}: {error}")
        return "looping"
    if last_exit == EX_CONFIG:
        _notice(f"{instance} exited {EX_CONFIG} with EX_CONFIG, repairing it")
        _repair(instance, target, adapter)
        return "repaired-config"
    if endpoint is not None and probe is not None:
        verdict = probe(endpoint)
        if verdict is False:
            _notice(f"{instance} liveness probe failed, repairing it")
            _repair(instance, target, adapter)
            return "repaired-liveness"
        if verdict is None:
            _warn(f"{instance} liveness probe unreadable, not restarting")
    return "live"


def _repair(instance: str, target: str, adapter: _Supervisor) -> None:
    """Repair under the wall-clock bound and report a timeout or failure."""
    status = _bounded_repair(adapter, target)
    if status == _TIMED_OUT:
        _warn(f"repair of {instance} timed out after {REPAIR_TIMEOUT_SECONDS}s")
    elif status != 0:
        _warn(f"could not repair {instance}, status {status}")


def _bounded_repair(adapter: _Supervisor, target: str) -> int:
    """Run the repair and return 0, 1, or the timeout status.

    WHY a thread and not a signal: the repair shells out to the SCM and task
    scheduler cmdlets, which take no timeout of their own, so the bound has to be
    enforced around the call. The worker is abandoned rather than killed.
    """
    outcome: list[int] = []

    def attempt() -> None:
        """Run the repair and record whether it raised."""
        try:
            adapter.repair(target)
        except ProcessError:
            outcome.append(1)
            return
        outcome.append(0)

    worker = threading.Thread(target=attempt, name=f"repair-{target}", daemon=True)
    worker.start()
    worker.join(REPAIR_TIMEOUT_SECONDS)
    if worker.is_alive():
        return _TIMED_OUT
    return outcome[0] if outcome else 1


def _not_loaded(
    instance: str,
    *,
    store: health_records.HealthStore,
    report: stream.Report | None = None,
    stage: str = "apply",
) -> None:
    """Mark an instance not-loaded and report the transition once."""
    store.initialize(instance, report=report, stage=stage)
    if store.field(instance, "state") != "not-loaded":
        store.set_field(instance, "state", "not-loaded", report=report, stage=stage)
    if not store.reported(instance, "not-loaded"):
        _notice(f"{instance} is configured but not loaded")
        store.set_reported(instance, "not-loaded", report=report, stage=stage)


def _report_blocked(
    instance: str,
    *,
    store: health_records.HealthStore,
    report: stream.Report | None = None,
    stage: str = "apply",
) -> None:
    """Report a blocked record once per state and class pair."""
    state = store.field(instance, "state")
    blocked_class = store.field(instance, "class")
    expected = f"{state}:{blocked_class}"
    if store.reported(instance, expected):
        return
    remedy = store.field(instance, "remedy")
    _notice(f"{instance} is blocked for {blocked_class}: {remedy}")
    store.set_reported(instance, expected, report=report, stage=stage)


def _adapter(
    host_entry: Mapping[str, jsonio.JSON],
    *,
    report: stream.Report | None = None,
    stage: str = "apply",
) -> _Supervisor:
    """Return the adapter for ``host_entry``, or raise for an unowned kind."""
    adapter = _adapter_or_none(host_entry, report=report, stage=stage)
    if adapter is None:
        raise WatchdogError(
            f"no supervisor adapter for type {_text(host_entry, 'type')!r}"
        )
    return adapter


def _adapter_or_none(
    host_entry: Mapping[str, jsonio.JSON],
    *,
    report: stream.Report | None = None,
    stage: str = "apply",
) -> _Supervisor | None:
    """Return the adapter for ``host_entry``, or ``None`` when no kind owns it.

    The Windows kinds resolve from this module's table; the POSIX kinds resolve
    from :mod:`nucleus_svc.supervisors`, so one rule table drives every host and
    the calling host decides which backend is reachable.
    """
    kind = _text(host_entry, "type")
    owned = _ADAPTERS.get(kind)
    if owned is not None:
        return owned
    try:
        posix = supervisors.adapter(
            host_entry, sudo_prefix=(), report=report, stage=stage
        )
    except supervisors.SupervisorError:
        return None
    return _Supervisor(
        kind=posix.kind,
        enabled=posix.enabled,
        live=posix.live,
        generation=posix.generation,
        last_exit=posix.last_exit,
        start=_raising(posix.start, "start"),
        stop=_raising(posix.stop, "stop"),
        repair=_raising(posix.repair, "repair"),
    )


def _raising(verb: Callable[[str], bool], name: str) -> Callable[[str], None]:
    """Wrap a boolean POSIX verb so a failure raises like the Windows verb does."""
    return partial(_require, verb, name)


def _require(verb: Callable[[str], bool], name: str, target: str) -> None:
    """Run ``verb`` and raise when it reports the verb did not take effect."""
    if not verb(target):
        raise WatchdogError(f"{name} failed for {target}")


def _services_path() -> Path:
    """Return the services registry path, preferring ``NUCLEUS_SERVICES_JSON``."""
    override = os.environ.get(_SERVICES_JSON_ENV)
    if bool(override):
        return Path(override)
    return log_management.repo_root() / "src" / "nucleus_svc" / "services.json"


def _object(value: jsonio.JSON | None) -> Mapping[str, jsonio.JSON] | None:
    """Return ``value`` as a string-keyed object, or ``None`` when it is not one."""
    if not isinstance(value, Mapping):
        return None
    # WHY the cast: the recursive `JSON` alias loses its type arguments.
    return cast("Mapping[str, jsonio.JSON]", value)


def _text(entry: Mapping[str, jsonio.JSON], key: str, default: str = "") -> str:
    """Return ``entry[key]`` when it is a string, else ``default``."""
    value = entry.get(key)
    return value if isinstance(value, str) else default


def _notice(message: str) -> None:
    """Write one NOTICE line under the watchdog's command name."""
    print(f"{_COMMAND}: NOTICE: {message}", flush=True)


def _warn(message: str) -> None:
    """Write one WARNING line under the watchdog's command name."""
    print(f"{_COMMAND}: WARNING: {message}", flush=True)


def _info(message: str) -> None:
    """Write one INFO line under the watchdog's command name."""
    print(f"{_COMMAND}: INFO: {message}", flush=True)
