"""The ``nucleus svc`` entry point: dispatch, the usage text, and the exit code.

The parse is two-pass: global flags may precede or follow the action, and the
flags a later parser owns (``logs``' ``-n``/``--since``/``--raw``) are left in
place for it to read.
"""

import os
import shutil
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import NoReturn, TextIO

from nucleus import Invocation
from nucleus.core import jsonio, sudo
from nucleus_svc import (
    actions,
    console,
    context,
    daemons,
    endpoint,
    entries,
    health,
    health_cli,
    health_records,
    host_services,
    listing,
    logview,
    supervisor,
)
from nucleus_svc import (
    registry as registry_module,
)

"""Public API of this module."""
__all__ = ("main",)

"""The usage text the command prints."""
_USAGE = """usage: nucleus svc list|status|start|stop|restart|enable|disable|unblock|verify|endpoint|logs|log-paths|log-config|reset-health [service...] [options]
  list [service...]                 List services with status (instance ids included).
  status [service...]               Show status of specified services (all if omitted).
  --user                            Show only user-domain services (no sudo needed).
  --system                          Show only system-domain services (requires sudo).
  start <service>                   Start a service.
  stop <service>                    Stop a service.
  restart <service>                 Restart a service, repairing a blocked cloud mount first if needed.
  enable <service>                  Enable auto-start.
  disable <service>                 Disable auto-start.
  reset-health                      Wipe every health record; the watchdog recreates them. Runs at apply time, before the agents start.
  unblock <service...>              Clear blocked/restart health state for services.
  health <verb> ...                 Read or write one health record (verbs:
                                    clear, field, is-blocked, set-blocked,
                                    state-file).
  verify [service...]               Check all (or specified) services, warn if inactive.
  --list-services                   Print host-filtered service instance IDs, one per line.
  endpoint <service> [<name>]       Show network endpoint(s) for a service.
  --list-endpoints <service>        Print endpoint names for a service.
  logs [service...]                 Show service logs (list available if no service).
  -n|--lines <count>                logs: number of log lines to show (default: 10).
  --since <timestamp>               logs: show entries since timestamp (journald).
  --raw                             logs: show unsanitized log output.
  log-paths [service...]            Print log file path(s).
  log-config [service...]           Show effective logging configuration.
  --json                            Machine-readable JSON output.
  --verbose                         Show action result summaries (start/restart).
  --disable                         With stop: disable auto-start after stopping.
  --enable                          With start: enable auto-start before starting.
  --unblock                         With start/restart: clear blocked state before the action.
  -h|--help                         Show usage.

  stop warns when the platform will bring the service back: a persistent
  launchd job, or an enabled scheduled task. start warns when the service is not
  enabled. Pass --disable or --enable to apply the remedy in the same run. Pass
  --unblock with start or restart to clear blocked health state first.

  Services are registry keys from src/nucleus_svc/services.json. Entries flagged
  prefixMatch stand in for one runtime service per instance: list and status
  print each instance id, and any action accepts either the registry key (acts
  on every live instance) or an exact instance id printed by list/status.
  A prefix-match key with no live instance is reported as n/a, and an action on
  it fails with "no instances found".
"""

"""The subcommands the first parse pass dispatches."""
_ACTIONS = frozenset(
    {
        "list",
        "status",
        "start",
        "stop",
        "restart",
        "enable",
        "disable",
        "health",
        "unblock",
        "verify",
        "endpoint",
        "logs",
        "log-paths",
        "log-config",
        "reset-health",
    }
)

"""The subcommand summary the missing-action error carries."""
_ACTION_LIST = (
    "list, status, start, stop, restart, enable, disable, unblock, verify, "
    "endpoint, logs, log-paths, log-config"
)

"""The scopes ``SVC_DOMAIN_FILTER`` and the flags accept."""
_DOMAINS = frozenset({"user", "system", "all"})


@dataclass(frozen=True, slots=True)
class _Options:
    """The parse result: the action, its names, and the flags before or after it."""

    action: str = ""
    names: tuple[str, ...] = ()
    as_json: bool = False
    verbose: bool = False
    list_services: bool = False
    stop_disable: bool = False
    start_enable: bool = False
    action_unblock: bool = False
    domain_filter: str = ""


def main(invocation: Invocation) -> int:
    """Run ``nucleus svc`` and return its exit code."""
    try:
        return _run(invocation.args)
    except console.SvcError as error:
        if not error.reported:
            console.error_line(str(error))
        return error.code
    except sudo.SudoAuthError as error:
        console.error_line(str(error))
        return 1


def _run(arguments: Sequence[str]) -> int:
    """Parse ``arguments``, validate the domain, and dispatch the action."""
    # WHY before parsing: a daemon verb takes its own positional argv, which the
    # service-option parser would reject.
    if arguments[:1] == ("daemon",):
        return daemons.run(arguments[1:])
    options = _parse(arguments)
    if options is None:
        _write_usage(sys.stdout)
        return 0
    # WHY before the registry load: a health verb reads one record, so it needs
    # no registry, no service manager, and no host name to answer.
    if options.action == "health":
        return health_cli.run(options.names)
    host = context.host_name()
    if host not in ("MacBook", "NixOS"):
        console.error(f"unsupported host '{host}'")
    options = _validate(options)
    elevated = context.elevated()
    sudo_available = shutil.which("sudo") is not None
    if options.domain_filter == "system" and not elevated and not sudo_available:
        console.error("--system requires sudo; run as root or with sudo")
    options = _resolve_domain(options, elevated, sudo_available)
    if not options.action and not options.list_services:
        _usage_failure(f"missing action ({_ACTION_LIST})")
    registry = registry_module.Registry.load(host, sudo_prefix=())
    session = sudo.SudoSession(interactive=sudo.is_interactive())
    started = False
    try:
        if _needs_session(options, registry, elevated, sudo_available):
            session.start()
            started = True
        sudo_prefix = session.prefix if started else ()
        if not options.action:
            return _list_services(host, options.domain_filter, sudo_prefix)
        registry = replace(registry, sudo_prefix=tuple(sudo_prefix))
        return _dispatch(
            options,
            registry,
            elevated,
            sudo_available,
            sudo_prefix=sudo_prefix,
            session=session if started else None,
        )
    finally:
        if started:
            session.stop()


def _parse(arguments: Sequence[str]) -> _Options | None:
    """Return the options ``arguments`` name, or ``None`` when ``--help`` came first."""
    options = _Options()
    names: tuple[str, ...] = ()
    index = 0
    while index < len(arguments):
        token = arguments[index]
        if token in ("-h", "--help"):
            return None
        if token == "--list-services":
            options = replace(options, list_services=True)
        elif token == "--json":
            options = replace(options, as_json=True)
        elif token == "--verbose":
            options = replace(options, verbose=True)
        elif token == "--user":
            options = replace(options, domain_filter="user")
        elif token == "--system":
            options = replace(options, domain_filter="system")
        elif token in _ACTIONS:
            names = tuple(arguments[index + 1 :])
            options = replace(options, action=token, names=names)
            break
        else:
            _usage_failure(f"unsupported argument '{token}'")
        index += 1
    if not options.action:
        return options
    return _post_filter(options)


def _post_filter(options: _Options) -> _Options:
    """Move the flags that follow the action out of its names."""
    names: list[str] = []
    for token in options.names:
        if token == "--json":
            options = replace(options, as_json=True)
        elif token == "--verbose":
            options = replace(options, verbose=True)
        elif token == "--user":
            options = replace(options, domain_filter="user")
        elif token == "--system":
            options = replace(options, domain_filter="system")
        elif token == "--disable":
            options = replace(options, stop_disable=True)
        elif token == "--enable":
            options = replace(options, start_enable=True)
        elif token == "--unblock":
            options = replace(options, action_unblock=True)
        else:
            names.append(token)
    return replace(options, names=tuple(names))


def _validate(options: _Options) -> _Options:
    """Refuse a remedy flag that does not belong to the action."""
    if options.stop_disable and options.action != "stop":
        raise console.SvcError("--disable is only valid with stop")
    if options.start_enable and options.action != "start":
        raise console.SvcError("--enable is only valid with start")
    if options.action_unblock and options.action not in ("start", "restart"):
        raise console.SvcError("--unblock is only valid with start and restart")
    return options


def _resolve_domain(
    options: _Options, elevated: bool, sudo_available: bool
) -> _Options:
    """Apply ``SVC_DOMAIN_FILTER`` and refuse a domain this process cannot query."""
    configured = os.environ.get("SVC_DOMAIN_FILTER", "all")
    if configured not in _DOMAINS:
        raise console.SvcError(
            f"SVC_DOMAIN_FILTER={configured}: must be user, system, or all"
        )
    domain = options.domain_filter or configured
    if domain == "all" and not elevated and not sudo_available:
        console.error("system-domain operations require sudo; run as root or with sudo")
    return replace(options, domain_filter=domain)


def _needs_session(
    options: _Options,
    registry: registry_module.Registry,
    elevated: bool,
    sudo_available: bool,
) -> bool:
    """Return whether this invocation needs a system sudo session."""
    if elevated or not sudo_available or options.domain_filter == "user":
        return False
    if options.list_services:
        names: tuple[str, ...] = ()
    elif options.action in (
        "list",
        "status",
        "verify",
        "start",
        "stop",
        "restart",
        "enable",
        "disable",
    ):
        names = options.names
    else:
        return False
    return registry_module.uses_system_launchd(registry, names)


def _domain_warning(domain_filter: str) -> str:
    """Return the note the list footer carries for a narrowed domain."""
    if domain_filter == "user":
        return "listing user-domain services only"
    if domain_filter == "system":
        return "listing system-domain services only"
    return ""


def _dispatch(
    options: _Options,
    registry: registry_module.Registry,
    elevated: bool,
    sudo_available: bool,
    *,
    sudo_prefix: Sequence[str],
    session: sudo.SudoSession | None,
) -> int:
    """Run the action and return its exit code."""
    match options.action:
        case "list":
            return listing.render_list(
                registry,
                registry.resolve(options.names),
                as_json=options.as_json,
                domain_filter=options.domain_filter,
                elevated=elevated,
                sudo_available=sudo_available,
                sudo_prefix=sudo_prefix,
                warning=_domain_warning(options.domain_filter),
            )
        case "status":
            return listing.render_status(
                registry,
                registry.resolve(options.names),
                as_json=options.as_json,
                domain_filter=options.domain_filter,
                elevated=elevated,
                sudo_available=sudo_available,
                sudo_prefix=sudo_prefix,
            )
        case "reset-health":
            # WHY every record and not one: the apply-time re-arm wipes stale
            # state so no blocked record survives an apply, and a single-instance
            # clear is what `unblock` is for.
            health_records.clear_all()
            return 0
        case "verify":
            return listing.render_verify(
                registry.resolve(options.names),
                domain_filter=options.domain_filter,
                elevated=elevated,
                sudo_available=sudo_available,
                sudo_prefix=sudo_prefix,
            )
        case "endpoint":
            return endpoint.run(registry.document, options.names)
        case "logs":
            return logview.run(
                context.services_document(),
                registry,
                options.names,
                as_json=options.as_json,
            )
        case "log-paths":
            return logview.paths(context.services_document(), registry, options.names)
        case "log-config":
            return logview.config(
                context.services_document(),
                registry,
                options.names,
                as_json=options.as_json,
            )
        case action:
            return _act(
                registry,
                action,
                options,
                elevated=elevated,
                sudo_available=sudo_available,
                sudo_prefix=sudo_prefix,
                session=session,
            )


def _act(
    registry: registry_module.Registry,
    action: str,
    options: _Options,
    *,
    elevated: bool,
    sudo_available: bool,
    sudo_prefix: Sequence[str],
    session: sudo.SudoSession | None,
) -> int:
    """Run a state-changing action over every resolved row."""
    if not options.names:
        raise console.SvcError(f"missing service name for {action}")
    if action in ("start", "stop", "restart") and session is not None:
        session.verify()
    overall = 0
    for row in registry.resolve(options.names):
        if row.is_error:
            console.warn(f"{row.instance} — {row.error}")
            overall = 1
            continue
        if row.row_class == "pseudo":
            console.error_line(
                f"{row.key} — no instances found "
                f"(prefix '{entries.text(row.entry, 'service')}')"
            )
            overall = 1
            continue
        if (
            entries.text(row.entry, "scope", "system") == "system"
            and not elevated
            and not sudo_available
            and entries.text(row.entry, "type") not in host_services.SERVICE_TYPES
        ):
            console.error_line(
                f"{row.instance} — system-domain operations require sudo; "
                "run as root or with sudo"
            )
            overall = 1
            continue
        prefix_entry = _prefix_entry(registry, row)
        if action == "unblock":
            if row.row_class in ("live", "configured"):
                health.clear(row.instance)
                console.say(f"unblocked {row.instance}")
            continue
        if row.row_class == "configured":
            if row.instance in options.names:
                console.error_line(
                    f"{row.instance} — configured but not loaded (run "
                    "'nucleus apply', or start it with the service manager)"
                )
                overall = 1
            else:
                console.warn(f"{row.instance} — configured but not loaded")
            continue
        if action in ("start", "restart") and options.action_unblock:
            health.clear(row.instance)
        enabled = True
        if (
            action == "start"
            and options.start_enable
            and not actions.perform(
                registry,
                "enable",
                row.instance,
                row.entry,
                prefix_entry,
                sudo_prefix=sudo_prefix,
            )
        ):
            console.warn(f"{row.instance} — enable before start failed")
            enabled = False
            overall = 1
        if enabled and not actions.perform(
            registry,
            action,
            row.instance,
            row.entry,
            prefix_entry,
            sudo_prefix=sudo_prefix,
            stop_disable=options.stop_disable,
        ):
            console.warn(f"{row.instance} — action {action} failed")
            overall = 1
        if (
            action == "stop"
            and options.stop_disable
            and not actions.perform(
                registry,
                "disable",
                row.instance,
                row.entry,
                prefix_entry,
                sudo_prefix=sudo_prefix,
            )
        ):
            console.warn(f"{row.instance} — disable after stop failed")
            overall = 1
        if options.verbose and action in ("start", "restart"):
            status = supervisor.status(row.instance, row.entry, sudo_prefix)
            if status.get("running") is True:
                pid = status.get("pid")
                console.say(
                    f"{action} {row.instance} → active "
                    f"(pid {'-' if pid is None else pid})"
                )
    return overall


def _prefix_entry(
    registry: registry_module.Registry, row: registry_module.Row
) -> Mapping[str, jsonio.JSON] | None:
    """Return the registry key's host entry when it expands per instance."""
    document = registry.document.get(row.key)
    service = context.object_of(document)
    if service is None:
        return None
    host_entry = context.object_of(service.get("hostEntry"))
    if host_entry is None or host_entry.get("prefixMatch") is not True:
        return None
    return host_entry


def _list_services(host: str, domain_filter: str, sudo_prefix: Sequence[str]) -> int:
    """Print the target ids of every service, optionally narrowed by scope."""
    targets = registry_module.live_targets(host, sudo_prefix=sudo_prefix)
    if domain_filter == "all":
        for target in targets:
            print(target)
        return 0
    registry = registry_module.Registry.load(host, sudo_prefix=sudo_prefix)
    for target in targets:
        if registry_module.scope_of(registry, target) == domain_filter:
            print(target)
    return 0


def _usage_failure(message: str) -> NoReturn:
    """Report one caller mistake with the usage text and abandon the run."""
    console.error_line(message)
    _write_usage(sys.stderr)
    raise console.SvcError(message, 1, reported=True)


def _write_usage(stream: TextIO) -> None:
    """Write the usage text to ``stream``."""
    stream.write(_USAGE)
