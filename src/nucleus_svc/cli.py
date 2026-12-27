"""The ``nucleus svc`` entry point: dispatch, action validation, and the exit code."""

import os
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from nucleus import Invocation
from nucleus.core import cli as core_cli
from nucleus.core import jsonio, sudo
from nucleus.core.cli import CommandSpec, Option, Parsed, Positional, Subcommand
from nucleus_svc import (
    actions,
    console,
    context,
    daemons,
    endpoint,
    entries,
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
from nucleus_svc.daemon_spec import DAEMON_SUBCOMMAND

"""Public API of this module."""
__all__ = ("COMMAND_SPEC", "main")

"""The ``--help`` option: Show help."""
_HELP_OPTION = Option(
    long="--help",
    short="-h",
    dest="help",
    takes_value=False,
    help="Show help.",
)

"""The ``--json`` option: Machine-readable JSON output."""
_JSON = Option(
    long="--json",
    short=None,
    dest="json",
    takes_value=False,
    help="Machine-readable JSON output.",
)

"""The ``--verbose`` option: Show action result summaries for start and restart."""
_VERBOSE = Option(
    long="--verbose",
    short=None,
    dest="verbose",
    takes_value=False,
    help="Show action result summaries for start and restart.",
)

"""The ``--system`` option: Show only system-domain services."""
_SYSTEM = Option(
    long="--system",
    short=None,
    dest="system",
    takes_value=False,
    help="Show only system-domain services.",
)

"""The ``--user`` option: Show only user-domain services."""
_USER = Option(
    long="--user",
    short=None,
    dest="user",
    takes_value=False,
    help="Show only user-domain services.",
)

"""The reset-health ``--user`` option: Clear only the USER health store."""
_RESET_USER = Option(
    long="--user",
    short=None,
    dest="user",
    takes_value=False,
    help="Clear only the USER health store.",
)

"""The reset-health ``--system`` option: Clear only the SYSTEM health store."""
_RESET_SYSTEM = Option(
    long="--system",
    short=None,
    dest="system",
    takes_value=False,
    help="Clear only the SYSTEM health store (elevates with sudo when needed).",
)

"""The ``--disable`` option: With stop: disable auto-start after stopping."""
_DISABLE = Option(
    long="--disable",
    short=None,
    dest="disable",
    takes_value=False,
    help="With stop: disable auto-start after stopping.",
)

"""The ``--enable`` option: With start: enable auto-start before starting."""
_ENABLE = Option(
    long="--enable",
    short=None,
    dest="enable",
    takes_value=False,
    help="With start: enable auto-start before starting.",
)

"""The ``--unblock`` option: With start or restart: clear blocked state before the action."""
_UNBLOCK = Option(
    long="--unblock",
    short=None,
    dest="unblock",
    takes_value=False,
    help="With start or restart: clear blocked state before the action.",
)

"""The ``--list-services`` option: Print host-filtered service instance IDs, one per line."""
_LIST_SERVICES = Option(
    long="--list-services",
    short=None,
    dest="list_services",
    takes_value=False,
    help="Print host-filtered service instance IDs, one per line.",
)

"""The ``--list-endpoints`` option: Print endpoint names for <service>, one per line."""
_LIST_ENDPOINTS = Option(
    long="--list-endpoints",
    short=None,
    dest="list_endpoints",
    takes_value=False,
    help="Print endpoint names for <service>, one per line.",
)

"""Options shared by service commands."""
_COMMON = (_JSON, _SYSTEM, _USER)

"""Options shared by service action commands."""
_ACTION_COMMON = (*_COMMON, _VERBOSE)

"""The optional positional service name."""
_SERVICE_OPTIONAL = (
    Positional(
        name="service",
        required=False,
        variadic=True,
        value_source="services",
        help="Service name or instance id.",
    ),
)

"""The required positional service name."""
_SERVICE_REQUIRED = (
    Positional(
        name="service",
        required=True,
        variadic=False,
        value_source="services",
        help="Service name or instance id.",
    ),
)

"""Options for the service log command."""
_LOGS_OPTIONS = (
    *_COMMON,
    Option(
        long="--lines",
        short="-n",
        dest="lines",
        takes_value=True,
        help="Number of log lines to show.",
        metavar="COUNT",
        value_type="count",
    ),
    Option(
        long="--since",
        short=None,
        dest="since",
        takes_value=True,
        help="Show entries since timestamp (journald).",
        metavar="TIMESTAMP",
    ),
    Option(
        long="--raw",
        short=None,
        dest="raw",
        takes_value=False,
        help="Show unsanitized log output.",
    ),
)

"""The service domains the registry can query."""
_DOMAINS = ("all", "system", "user")

"""The action names available when a bare invocation asks for help."""
_ACTION_LIST = (
    "list, status, start, stop, restart, enable, disable, unblock, verify, "
    "endpoint, logs, log-paths, log-config, reset-health, health"
)

"""The declarative grammar of ``nucleus svc``."""
COMMAND_SPEC = CommandSpec(
    name="svc",
    summary="List and control nucleus services.",
    description="List, inspect, and control nucleus service instances.",
    options=(*_COMMON, _LIST_SERVICES, _LIST_ENDPOINTS, _HELP_OPTION),
    subcommands=(
        Subcommand(
            name="list",
            summary="List services with status (instance ids included).",
            handler="list",
            options=(*_COMMON, _LIST_SERVICES),
            positionals=_SERVICE_OPTIONAL,
        ),
        Subcommand(
            name="status",
            summary="Show status of specified services (all if omitted).",
            handler="status",
            options=(*_COMMON, _LIST_SERVICES),
            positionals=_SERVICE_OPTIONAL,
        ),
        Subcommand(
            name="start",
            summary="Start a service.",
            handler="start",
            options=(*_ACTION_COMMON, _ENABLE, _UNBLOCK),
            positionals=_SERVICE_REQUIRED,
        ),
        Subcommand(
            name="stop",
            summary="Stop a service.",
            handler="stop",
            options=(*_COMMON, _DISABLE),
            positionals=_SERVICE_REQUIRED,
        ),
        Subcommand(
            name="restart",
            summary="Restart a service, repairing a blocked cloud mount first if needed.",
            handler="restart",
            options=(*_ACTION_COMMON, _UNBLOCK),
            positionals=_SERVICE_REQUIRED,
        ),
        Subcommand(
            name="enable",
            summary="Enable auto-start.",
            handler="enable",
            options=_COMMON,
            positionals=_SERVICE_REQUIRED,
        ),
        Subcommand(
            name="disable",
            summary="Disable auto-start.",
            handler="disable",
            options=_COMMON,
            positionals=_SERVICE_REQUIRED,
        ),
        Subcommand(
            name="unblock",
            summary="Clear blocked/restart health state for services.",
            handler="unblock",
            options=_COMMON,
            positionals=(
                Positional(
                    name="service",
                    required=True,
                    variadic=True,
                    value_source="services",
                    help="Service name or instance id.",
                ),
            ),
        ),
        Subcommand(
            name="verify",
            summary="Check all (or specified) services, warn if inactive.",
            handler="verify",
            options=_COMMON,
            positionals=_SERVICE_OPTIONAL,
        ),
        Subcommand(
            name="endpoint",
            summary="Show network endpoint(s) for a service.",
            handler="endpoint",
            options=(*_COMMON, _LIST_ENDPOINTS),
            positionals=(
                Positional(
                    name="service",
                    required=True,
                    value_source="services",
                    help="Service name",
                ),
                Positional(
                    name="name",
                    required=False,
                    value_source="endpoints",
                    help="Endpoint name",
                ),
            ),
        ),
        Subcommand(
            name="logs",
            summary="Show service logs (list available if no service).",
            handler="logs",
            options=_LOGS_OPTIONS,
            positionals=_SERVICE_OPTIONAL,
        ),
        Subcommand(
            name="log-paths",
            summary="Print log file path(s).",
            handler="log-paths",
            options=_COMMON,
            positionals=_SERVICE_OPTIONAL,
        ),
        Subcommand(
            name="log-config",
            summary="Show effective logging configuration.",
            handler="log-config",
            options=_COMMON,
            positionals=_SERVICE_OPTIONAL,
        ),
        Subcommand(
            name="reset-health",
            summary="Clear health records for the selected scope so the watchdog recreates them.",
            handler="reset-health",
            options=(_RESET_USER, _RESET_SYSTEM),
        ),
        Subcommand(
            name="health",
            summary="Read or write one health record.",
            handler="health",
            subcommands=health_cli.HEALTH_SUBCOMMANDS,
        ),
        DAEMON_SUBCOMMAND,
    ),
)


@dataclass(frozen=True, slots=True)
class _Options:
    """The resolved action, names, and flags for one service operation."""

    action: str = ""
    names: tuple[str, ...] = ()
    as_json: bool = False
    verbose: bool = False
    list_services: bool = False
    stop_disable: bool = False
    start_enable: bool = False
    action_unblock: bool = False
    domain_filter: str = ""
    listing: bool = False
    health_verb: str = ""


def main(invocation: Invocation) -> int:
    """Run ``nucleus svc`` and return its exit code."""
    try:
        try:
            parsed = core_cli.parse_invocation(
                COMMAND_SPEC, invocation, allow_hidden=True
            )
            if parsed.help:
                return core_cli.write_help(COMMAND_SPEC, parsed.command)
            return _run(parsed, invocation)
        except core_cli.UsageError as error:
            return core_cli.fail_usage(COMMAND_SPEC, error)
    except console.SvcError as error:
        if not error.reported:
            console.error_line(str(error))
        return error.code
    except sudo.SudoAuthError as error:
        console.error_line(str(error))
        return 1


def _options_from_parsed(parsed: Parsed) -> _Options:
    """Translate a parsed invocation into the action options."""
    command = parsed.command
    action = ""
    names: tuple[str, ...] = ()
    health_verb = ""
    if command:
        if command[0] == "health":
            health_verb = command[-1] if len(command) > 1 else ""
            raw_instance = parsed.values.get("instance")
            if isinstance(raw_instance, str):
                names = (raw_instance,)
        else:
            action = command[-1]
            if "service" in parsed.values:
                raw = parsed.values["service"]
                names = raw if isinstance(raw, tuple) else (str(raw),)
    listing = core_cli.flag(parsed, "list_endpoints")
    system = core_cli.flag(parsed, "system")
    user = core_cli.flag(parsed, "user")
    if system and user:
        raise core_cli.UsageError(
            "--system and --user cannot be combined",
            core_cli.render_usage(COMMAND_SPEC, command=command),
        )
    domain = "system" if system else "user" if user else ""
    return _Options(
        action=action,
        names=names,
        as_json=core_cli.flag(parsed, "json"),
        verbose=core_cli.flag(parsed, "verbose"),
        list_services=core_cli.flag(parsed, "list_services"),
        stop_disable=core_cli.flag(parsed, "disable"),
        start_enable=core_cli.flag(parsed, "enable"),
        action_unblock=core_cli.flag(parsed, "unblock"),
        domain_filter=domain,
        listing=listing,
        health_verb=health_verb,
    )


def _run(parsed: Parsed, invocation: Invocation) -> int:
    """Validate the resolved options, then dispatch the action."""
    if parsed.command[:1] == ("daemon",):
        return daemons.run(parsed)
    if parsed.command[:1] == ("health",) and len(parsed.command) < 2:
        raise core_cli.UsageError(
            "missing action (clear, field, is-blocked, set-blocked, state-file)",
            core_cli.render_usage(COMMAND_SPEC, command=parsed.command),
        )
    if parsed.command == ("reset-health",):
        user = core_cli.flag(parsed, "user")
        system = core_cli.flag(parsed, "system")
        if user == system:
            raise core_cli.UsageError(
                "reset-health requires exactly one of --user or --system",
                core_cli.render_usage(COMMAND_SPEC, command=parsed.command),
            )
    options = _options_from_parsed(parsed)
    host = context.host_name()
    elevated = context.elevated()
    sudo_available = shutil.which("sudo") is not None
    if options.action == "reset-health":
        if host not in ("MacBook", "NixOS"):
            console.error(f"unsupported host '{host}'")
        return _run_reset_health(options, elevated, sudo_available)
    if options.health_verb:
        health_cli.validate(parsed)
        registry = registry_module.Registry.load(host, sudo_prefix=())
        if options.names:
            health_cli.scope_for(parsed, options.names[0], registry)
        session = sudo.SudoSession(interactive=sudo.is_interactive())
        started = False
        try:
            if _needs_session(options, registry, elevated, sudo_available):
                session.start()
                started = True
            sudo_prefix = session.prefix if started else ()
            reentry = core_cli.replay_arguments(
                COMMAND_SPEC, invocation, allow_hidden=True
            )
            return health_cli.run(
                parsed,
                registry=registry,
                elevated=elevated,
                sudo_available=sudo_available,
                sudo_prefix=sudo_prefix,
                reentry_arguments=reentry,
            )
        finally:
            if started:
                session.stop()
    if host not in ("MacBook", "NixOS"):
        console.error(f"unsupported host '{host}'")
    if options.domain_filter == "system" and not elevated and not sudo_available:
        console.error("--system requires sudo; run as root or with sudo")
    options = _resolve_domain(options, elevated, sudo_available)
    if not options.action and not options.list_services:
        raise core_cli.UsageError(
            f"missing action ({_ACTION_LIST})",
            core_cli.render_usage(COMMAND_SPEC),
        )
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
            parsed,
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


def _run_reset_health(options: _Options, elevated: bool, sudo_available: bool) -> int:
    """Clear only the selected scope, elevating SYSTEM with one sudo session."""
    if options.domain_filter == "user":
        health_records.reset_scope("user")
        return 0
    if elevated:
        health_records.reset_scope("system")
        return 0
    command = ("nucleus", "svc", "reset-health", "--system")
    if not sudo_available:
        raise console.SvcError(
            f"{health_cli.elevation_required(command)}; sudo is not on PATH"
        )
    session = sudo.SudoSession(interactive=sudo.is_interactive())
    session.start()
    try:
        return health_cli.run_elevated(
            ("reset-health", "--system"), sudo_prefix=session.prefix
        )
    finally:
        session.stop()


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
    if options.health_verb:
        if options.health_verb not in health_cli.MUTATING_VERBS:
            return False
        return _targets_system_scope(registry, options.names)
    if (
        options.action == "unblock"
        or (options.action in ("start", "restart") and options.action_unblock)
    ) and _targets_system_scope(registry, options.names):
        return True
    # WHY every action and flag variant: any command that resolves, reads, or
    # changes a system-launchd row needs the shared session prefix, and the
    # registry answers that from the rows the operation names or all of them.
    names = options.names
    return registry_module.uses_system_launchd(registry, names)


def _targets_system_scope(
    registry: registry_module.Registry, names: Sequence[str]
) -> bool:
    """Return whether an explicit or implicit name selection includes a system row."""
    if not names:
        return any(
            registry_module.scope_of(registry, key) == "system"
            for key in registry.document
        )
    for name in names:
        try:
            if registry_module.scope_of(registry, name) == "system":
                return True
        except console.SvcError:
            continue
    return False


def _domain_warning(domain_filter: str) -> str:
    """Return the note the list footer carries for a narrowed domain."""
    if domain_filter == "user":
        return "listing user-domain services only"
    if domain_filter == "system":
        return "listing system-domain services only"
    return ""


def _dispatch(
    parsed: Parsed,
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
        case "verify":
            return listing.render_verify(
                registry.resolve(options.names),
                domain_filter=options.domain_filter,
                elevated=elevated,
                sudo_available=sudo_available,
                sudo_prefix=sudo_prefix,
            )
        case "endpoint":
            return endpoint.run(registry.document, parsed)
        case "logs":
            return logview.run(
                context.services_document(),
                registry,
                parsed,
                as_json=options.as_json,
                sudo_prefix=sudo_prefix,
            )
        case "log-paths":
            return logview.paths(context.services_document(), registry, options.names)
        case "log-config":
            return logview.config(
                context.services_document(),
                registry,
                parsed,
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
            registry_module.scope_of_entry(row.entry) == "system"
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
                status = _clear_health(
                    registry,
                    row,
                    elevated=elevated,
                    sudo_available=sudo_available,
                    sudo_prefix=sudo_prefix,
                )
                if status == 0:
                    console.say(f"unblocked {row.instance}")
                else:
                    overall = status if overall == 0 else overall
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
            status = _clear_health(
                registry,
                row,
                elevated=elevated,
                sudo_available=sudo_available,
                sudo_prefix=sudo_prefix,
            )
            if status != 0:
                overall = status if overall == 0 else overall
                continue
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


def _clear_health(
    registry: registry_module.Registry,
    row: registry_module.Row,
    *,
    elevated: bool,
    sudo_available: bool,
    sudo_prefix: Sequence[str],
) -> int:
    """Clear one row's health state, replaying through sudo when elevated is needed."""
    scope = registry_module.scope_of(registry, row.instance)
    return health_cli.mutate(
        scope,
        lambda store: _clear_row(store, row.instance),
        elevated=elevated,
        sudo_available=sudo_available,
        sudo_prefix=sudo_prefix,
        reentry_arguments=("health", "clear", row.instance),
    )


def _clear_row(store: health_records.HealthStore, instance: str) -> int:
    """Clear one instance's health record and answer success."""
    store.clear(instance)
    return 0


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
