"""The read-only tables ``list``, ``status`` and ``verify`` print.

The columns, widths, JSON shapes and exit codes for ``list``, ``status`` and
``verify`` live here. ``status --json`` reuses the list renderer, so the JSON
shape lives in one place.
"""

import json
import sys
from collections.abc import Mapping, Sequence

from nucleus.core import jsonio
from nucleus_svc import (
    console,
    context,
    health_records,
    liveness,
    logview,
    supervisor,
)
from nucleus_svc import (
    registry as registry_module,
)

"""Public API of this module."""
__all__ = (
    "is_idle_oneshot",
    "placeholder",
    "render_list",
    "render_status",
    "render_verify",
    "status_json",
)

"""The dashes under the list header, wide enough for the seven fixed columns."""
_RULE_WIDTH = 102

"""The placeholder rows, with keys in the order they serialize."""
_PLACEHOLDERS: Mapping[str, tuple[tuple[str, jsonio.JSON], ...]] = {
    "pseudo": (
        ("status", "n/a"),
        ("running", False),
        ("enabled", False),
        ("pid", None),
        ("crashLoop", "-"),
        ("liveness", "n/a"),
    ),
    "configured": (
        ("status", "not-loaded"),
        ("running", False),
        ("enabled", False),
        ("pid", None),
        ("configured", True),
        ("crashLoop", "-"),
        ("liveness", "n/a"),
    ),
}


def placeholder(row_class: str) -> dict[str, jsonio.JSON]:
    """Return the typed row a non-live instance reports."""
    return dict(_PLACEHOLDERS[row_class])


def is_idle_oneshot(row: registry_module.Row) -> bool:
    """Return whether ``row`` fires on a schedule and so idles between runs."""
    return row.firing_kind == "timer"


def _idles_between_runs(row: registry_module.Row) -> bool:
    """Return whether ``row`` is healthy while it is not running.

    WHY these three together: a scheduled oneshot, a socket-activated job, and
    an on-demand job are each absent by design until something asks for them,
    so an idle exit is never an inactivity finding. A non-zero exit still is.
    """
    return (
        is_idle_oneshot(row)
        or row.entry.get("socketActivated") is True
        or row.entry.get("onDemand") is True
    )


def status_json(
    registry: registry_module.Registry,
    row: registry_module.Row,
    *,
    sudo_prefix: Sequence[str],
) -> dict[str, jsonio.JSON]:
    """Return one live row's supervisor status with the health and liveness cells."""
    status = supervisor.status(row.instance, row.entry, sudo_prefix)
    store = health_records.HealthStore.for_scope(
        registry_module.scope_of(registry, row.instance)
    )
    status["crashLoop"] = store.status(row.instance, quiet=True)
    status["liveness"] = liveness.column(registry.document, row.key, row.row_class)
    return status


def render_list(
    registry: registry_module.Registry,
    rows: Sequence[registry_module.Row],
    *,
    as_json: bool,
    domain_filter: str,
    elevated: bool,
    sudo_available: bool,
    sudo_prefix: Sequence[str],
    warning: str,
) -> int:
    """Print the list table and return 1 when any name failed to resolve."""
    if as_json:
        return _render_json(
            registry,
            rows,
            domain_filter,
            elevated,
            sudo_available,
            sudo_prefix,
        )
    print(
        f"{'ID':<20} {'Name':<24} {'Status':<10} {'Running':<8} "
        f"{'PID':<10} {'CrashLoop':<10} Liveness"
    )
    print("-" * _RULE_WIDTH)
    has_error = False
    for row in rows:
        if row.is_error:
            print(_row_line(row.instance, "", "n/a", "-", "-", "-", "n/a"))
            has_error = True
            continue
        if not _include(row, domain_filter):
            continue
        _refuse_unqueryable(row, domain_filter, elevated, sudo_available)
        if row.row_class != "live":
            status = placeholder(row.row_class)
            print(
                _row_line(
                    row.instance,
                    row.display,
                    str(status["status"]),
                    "-",
                    "-",
                    "-",
                    "n/a",
                )
            )
            continue
        status = status_json(registry, row, sudo_prefix=sudo_prefix)
        print(_live_line(row, status))
        _print_blocked_note(status)
    if warning:
        print()
        console.warn(warning)
    return 1 if has_error else 0


def render_status(
    registry: registry_module.Registry,
    rows: Sequence[registry_module.Row],
    *,
    as_json: bool,
    domain_filter: str,
    elevated: bool,
    sudo_available: bool,
    sudo_prefix: Sequence[str],
) -> int:
    """Print the per-service status lines and return 1 when any name failed to resolve."""
    if as_json:
        return _render_json(
            registry,
            rows,
            domain_filter,
            elevated,
            sudo_available,
            sudo_prefix,
        )
    has_error = False
    for row in rows:
        if row.is_error:
            console.warn(f"{row.instance} — {row.error}")
            has_error = True
            continue
        if not _include(row, domain_filter):
            continue
        _refuse_unqueryable(row, domain_filter, elevated, sudo_available)
        if row.row_class != "live":
            status = placeholder(row.row_class)
            print(
                _row_line(
                    row.instance,
                    row.display,
                    str(status["status"]),
                    "-",
                    "-",
                    "-",
                    "n/a",
                )
            )
            continue
        status = status_json(registry, row, sudo_prefix=sudo_prefix)
        print(_live_line(row, status))
        _print_blocked_note(status)
    return 1 if has_error else 0


def render_verify(
    rows: Sequence[registry_module.Row],
    *,
    domain_filter: str,
    elevated: bool,
    sudo_available: bool,
    sudo_prefix: Sequence[str],
) -> int:
    """Report every inactive instance and return non-zero so cron or CI can alert."""
    any_inactive = False
    inactive = 0
    active = 0
    document: Mapping[str, jsonio.JSON] | None = None
    for row in rows:
        if row.is_error:
            console.warn(f"{row.instance} — {row.error}")
            any_inactive = True
            inactive += 1
            continue
        if row.row_class == "pseudo":
            prefix = _text(row.entry, "service")
            console.notice(
                f"{row.instance} — no instances found for prefix '{prefix}', "
                "nothing to verify"
            )
            continue
        if row.row_class == "configured":
            any_inactive = True
            inactive += 1
            console.warn(
                f"{row.instance} — configured but not loaded, run 'nucleus apply', "
                "or start it with the service manager"
            )
            continue
        if not _include(row, domain_filter):
            continue
        if _unqueryable(row, elevated, sudo_available):
            console.error_line(
                f"{row.instance} — system-domain operations require sudo, "
                "run as root or with sudo"
            )
            any_inactive = True
            inactive += 1
            continue
        status = supervisor.status(row.instance, row.entry, sudo_prefix)
        exit_code = status.get("exitCode")
        # WHY: a timer between runs, a socket-activated job between connections,
        # and an on-demand job report no exit yet or exit 0 after a clean run,
        # and all three are their steady state, never a verify failure.
        idle = status.get("status") != "unknown" and (
            exit_code is None or exit_code == 0
        )
        if status.get("running") is True or (_idles_between_runs(row) and idle):
            active += 1
            continue
        any_inactive = True
        inactive += 1
        if document is None:
            document = context.services_document()
        console.warn(
            f"{row.instance} — inactive, "
            f"{supervisor.diagnostic(row.entry, sudo_prefix)}, "
            f"{_follow_up(document, row, sudo_prefix)}"
        )
    console.say(f"verify summary: {inactive} inactive, {active} active")
    if any_inactive:
        return 1
    console.say("all services active")
    return 0


def _follow_up(
    document: Mapping[str, jsonio.JSON],
    row: registry_module.Row,
    sudo_prefix: Sequence[str],
) -> str:
    """Return the command that explains why ``row`` is inactive.

    WHY both checks: a service that captures nothing, or whose store holds no
    logs yet, has nothing for ``nucleus svc logs`` to print, so the supervisor
    state that ``nucleus svc status`` reports is the next fact to read.
    """
    if logview.capture(document, row.key) != "none" and logview.has_logs(
        document, row, sudo_prefix=sudo_prefix
    ):
        return f"check 'nucleus svc logs {row.instance}'"
    return f"check 'nucleus svc status {row.instance}'"


def _render_json(
    registry: registry_module.Registry,
    rows: Sequence[registry_module.Row],
    domain_filter: str,
    elevated: bool,
    sudo_available: bool,
    sudo_prefix: Sequence[str],
) -> int:
    """Print the one-line ``{version, services}`` document."""
    has_error = False
    services: dict[str, jsonio.JSON] = {}
    for row in rows:
        if row.is_error:
            has_error = True
            continue
        if not _include(row, domain_filter):
            continue
        _refuse_unqueryable(row, domain_filter, elevated, sudo_available)
        if row.row_class == "live":
            services[row.instance] = status_json(registry, row, sudo_prefix=sudo_prefix)
        else:
            services[row.instance] = placeholder(row.row_class)
    document: dict[str, jsonio.JSON] = {"version": 1, "services": services}
    sys.stdout.write(
        json.dumps(document, ensure_ascii=False, separators=(",", ":")) + "\n"
    )
    return 1 if has_error else 0


def _include(row: registry_module.Row, domain_filter: str) -> bool:
    """Return whether the domain filter shows ``row``."""
    domain = registry_module.scope_of_entry(row.entry)
    if domain_filter == "user":
        return domain == "user"
    if domain_filter == "system":
        return domain == "system"
    return True


def _unqueryable(
    row: registry_module.Row, elevated: bool, sudo_available: bool
) -> bool:
    """Return whether ``row`` needs a privilege this process does not have."""
    return (
        registry_module.scope_of_entry(row.entry) == "system"
        and not elevated
        and not sudo_available
    )


def _refuse_unqueryable(
    row: registry_module.Row,
    domain_filter: str,
    elevated: bool,
    sudo_available: bool,
) -> None:
    """Abandon a listing that must report a system row it cannot probe."""
    if domain_filter == "all" and _unqueryable(row, elevated, sudo_available):
        console.error("system-domain operations require sudo, run as root or with sudo")


def _live_line(row: registry_module.Row, status: Mapping[str, jsonio.JSON]) -> str:
    """Return one live row's seven fixed-width columns."""
    return _row_line(
        row.instance,
        row.display,
        _cell(status.get("status"), "unknown"),
        _cell(status.get("running"), "false"),
        _pid_cell(status),
        _cell(status.get("crashLoop"), "unknown"),
        _cell(status.get("liveness"), "-"),
    )


def _row_line(
    instance: str,
    display: str,
    status: str,
    running: str,
    pid: str,
    crash_loop: str,
    liveness: str,
) -> str:
    """Return one formatted table row."""
    return (
        f"{instance:<20} {display:<24} {status:<10} {running:<8} "
        f"{pid:<10} {crash_loop:<10} {liveness}"
    )


def _pid_cell(status: Mapping[str, jsonio.JSON]) -> str:
    """Return the PID cell, which carries the exit status when the service is stopped."""
    exit_code = status.get("exitCode")
    if exit_code is not None:
        return f"exit {exit_code}"
    pid = status.get("pid")
    return "-" if pid is None else str(pid)


def _print_blocked_note(status: Mapping[str, jsonio.JSON]) -> None:
    """Print the blocked class and remedy under its row, where the columns do not fit."""
    blocked = status.get("blocked")
    if not bool(blocked):
        return
    remedy = status.get("blockedRemedy")
    print(f"{'':<20} blocked, {blocked}: {'' if remedy is None else remedy}")


def _cell(value: jsonio.JSON, fallback: str) -> str:
    """Return one status value as the table spells it."""
    if value is None:
        return fallback
    if value is True:
        return "true"
    if value is False:
        return "false"
    return str(value)


def _text(entry: Mapping[str, jsonio.JSON], key: str, default: str = "") -> str:
    """Return ``entry[key]`` when it is a string, else ``default``."""
    value = entry.get(key)
    return value if isinstance(value, str) else default
