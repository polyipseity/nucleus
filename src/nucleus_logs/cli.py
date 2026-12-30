"""The ``nucleus logs`` entry point: dispatch, the grammar, and the exit code."""

import os
import sys
from pathlib import Path

from nucleus import Invocation
from nucleus.core import cli as core_cli
from nucleus.core import logs_settings
from nucleus.core.cli import CommandSpec, Option, Parsed, Positional, Subcommand
from nucleus_logs import console, context, events, options, rotation, store, tree
from nucleus_logs.options import Options

"""Public API of this module."""
__all__ = ("COMMAND_SPEC", "main", "run")

"""The ``--help`` option: Show help."""
_HELP_OPTION = Option(
    long="--help",
    short="-h",
    dest="help",
    takes_value=False,
    help="Show help.",
)

"""The ``--json`` option: Emit one JSON document instead of text."""
_JSON = Option(
    long="--json",
    short=None,
    dest="json",
    takes_value=False,
    help="Emit one JSON document instead of text.",
)

"""The ``--dry-run`` option: Report what would change without writing."""
_DRY_RUN = Option(
    long="--dry-run",
    short=None,
    dest="dry_run",
    takes_value=False,
    help="Report what would change without writing.",
)

"""The ``--scope`` option: Log root to operate on."""
_SCOPE = Option(
    long="--scope",
    short=None,
    dest="scope",
    takes_value=True,
    choices=("user", "system"),
    help="Log root to operate on.",
    metavar="SCOPE",
    value_type="enum",
)

"""The ``--compress`` option: Compress rotated archives."""
_COMPRESS = Option(
    long="--compress",
    short=None,
    dest="compress",
    takes_value=True,
    choices=("true", "false"),
    help="Compress rotated archives.",
    metavar="true|false",
    value_type="enum",
)

"""The ``--expiry`` option: Archive retention, such as 7d."""
_EXPIRY = Option(
    long="--expiry",
    short=None,
    dest="expiry",
    takes_value=True,
    help="Archive retention, such as 7d.",
    metavar="DURATION",
)

"""The ``--max-files`` option: Rotated archives to keep."""
_MAX_FILES = Option(
    long="--max-files",
    short=None,
    dest="max_files",
    takes_value=True,
    help="Rotated archives to keep.",
    metavar="COUNT",
    value_type="count",
)

"""The ``--max-size`` option: Rotation threshold in bytes."""
_MAX_SIZE = Option(
    long="--max-size",
    short=None,
    dest="max_size",
    takes_value=True,
    help="Rotation threshold in bytes.",
    metavar="BYTES",
    value_type="bytes",
)

"""The ``--lines`` option: Number of events to print."""
_LINES = Option(
    long="--lines",
    short=None,
    dest="lines",
    takes_value=True,
    help="Number of events to print.",
    metavar="COUNT",
    value_type="count",
)

"""The ``--since`` option: Keep events at or after an ISO-8601 timestamp."""
_SINCE = Option(
    long="--since",
    short=None,
    dest="since",
    takes_value=True,
    help="Keep events at or after an ISO-8601 timestamp.",
    metavar="TIMESTAMP",
)

"""The ``--kind`` option: Keep events whose kind matches."""
_KIND = Option(
    long="--kind",
    short=None,
    dest="kind",
    takes_value=True,
    help="Keep events whose kind matches.",
    metavar="KIND",
)

"""The ``--harness`` option: Keep events whose harness matches."""
_HARNESS = Option(
    long="--harness",
    short=None,
    dest="harness",
    takes_value=True,
    choices=("claude", "codex", "cursor", "opencode", "pi", "vscode"),
    help="Keep events whose harness matches.",
    metavar="NAME",
    value_type="enum",
)

"""The ``--log`` option: Log name."""
_LOG_NAME = Option(
    long="--log",
    short=None,
    dest="name",
    takes_value=True,
    help="Log name.",
    metavar="NAME",
    value_source="log-names",
)

"""The ``--log`` option: Log name to label."""
_LABEL_LOG = Option(
    long="--log",
    short=None,
    dest="label_log",
    takes_value=True,
    help="Log name to label.",
    metavar="NAME",
    value_source="log-names",
)

"""The ``--note`` option: Free-text justification stored as the note."""
_NOTE = Option(
    long="--note",
    short=None,
    dest="note",
    takes_value=True,
    help="Free-text justification stored as the note.",
    metavar="TEXT",
)

"""The ``--list-logs`` option: Print known log names, one per line."""
_LIST_LOGS = Option(
    long="--list-logs",
    short=None,
    dest="list_logs",
    takes_value=False,
    help="Print known log names, one per line.",
)

"""The ``log-name`` positional argument."""
_LOG_POSITIONAL = Positional(
    name="log-name",
    required=True,
    value_source="log-names",
)

"""The declarative grammar of ``nucleus logs``."""
COMMAND_SPEC = CommandSpec(
    name="logs",
    summary="Append, rotate, query, and label nucleus logs.",
    description="Append, inspect, rotate, and expire nucleus plain and structured event logs.",
    options=(_LIST_LOGS, _SCOPE, _HELP_OPTION),
    subcommands=(
        Subcommand(
            name="append",
            summary="Append one JSON event object read from stdin.",
            handler="append",
            options=(_SCOPE, _DRY_RUN),
            positionals=(_LOG_POSITIONAL,),
        ),
        Subcommand(
            name="expire",
            summary="Delete archives older than the expiry.",
            handler="expire",
            options=(_SCOPE, _EXPIRY, _DRY_RUN),
        ),
        Subcommand(
            name="gc",
            summary="Rotate, then expire.",
            handler="gc",
            options=(_SCOPE, _DRY_RUN, _COMPRESS, _EXPIRY, _MAX_FILES, _MAX_SIZE),
        ),
        Subcommand(
            name="label",
            summary="Append a kind=label event.",
            handler="label",
            options=(_LABEL_LOG, _NOTE, _DRY_RUN),
            positionals=(
                Positional(name="id", required=True, help="Event id."),
                Positional(
                    name="verdict",
                    required=True,
                    choices=("correct", "false-allow", "false-deny"),
                    value_source="verdicts",
                ),
            ),
        ),
        Subcommand(
            name="provision-tree",
            summary=(
                "Create the log tree an activation needs before any service starts "
                "and chown the user tree."
            ),
            handler="provision-tree",
            positionals=(
                Positional(name="system-root", required=True),
                Positional(name="system-subdirs", required=True),
                Positional(name="user-subdirs", required=True),
                Positional(name="chown-subdirs", required=True),
                Positional(name="user-root", required=False),
                Positional(name="user-home", required=False),
                Positional(name="owner", required=False),
            ),
        ),
        Subcommand(
            name="rotate",
            summary="Rotate logs larger than the size limit.",
            handler="rotate",
            options=(_SCOPE, _DRY_RUN, _COMPRESS, _MAX_FILES, _MAX_SIZE),
        ),
        Subcommand(
            name="show",
            summary="Print matching events, oldest first.",
            handler="show",
            options=(_SCOPE, _HARNESS, _JSON, _KIND, _SINCE),
            positionals=(_LOG_POSITIONAL,),
        ),
        Subcommand(
            name="stats",
            summary="Count events, bytes, and archives per log.",
            handler="stats",
            options=(_SCOPE, _JSON, _LOG_NAME),
        ),
        Subcommand(
            name="tail",
            summary="Print the last events (default: 10).",
            handler="tail",
            options=(_SCOPE, _LINES),
            positionals=(_LOG_POSITIONAL,),
        ),
    ),
)

"""The retention ``nucleus logs`` and ``nucleus gc`` fall back to.

WHY its own variable: log retention must not follow ``NUCLEUS_GC_EXPIRY``, a
Nix GC knob, or raising GC retention silently raises log retention too. One
concern, one variable.
"""
_DEFAULT_EXPIRY = "7d"

"""The rotation size default when the schema names none, from the rotation owner."""
_DEFAULT_MAX_SIZE = str(logs_settings.ROTATION_MAX_SIZE)

"""The archive count default when the schema names none."""
_DEFAULT_MAX_FILES = "4"

"""Whether rotation compresses by default when the schema names no value."""
_DEFAULT_COMPRESS = "true"


def main(invocation: Invocation) -> int:
    """Run ``nucleus logs`` and return its exit code, never raising for a caller mistake."""
    try:
        try:
            parsed = core_cli.parse_invocation(COMMAND_SPEC, invocation)
            if parsed.help:
                return core_cli.write_help(COMMAND_SPEC, parsed.command)
            return _dispatch(parsed)
        except core_cli.UsageError as error:
            return core_cli.fail_usage(COMMAND_SPEC, error)
    except console.LogsError as error:
        if not error.reported:
            console.error_line(str(error))
        return error.code
    except KeyboardInterrupt:
        # WHY: a reader interrupted at the terminal stops the command and
        # reports the conventional SIGINT status.
        return 130


def run(parsed: Parsed) -> int:
    """Route a parsed logs invocation from a caller holding a parsed value."""
    return _dispatch(parsed)


def _dispatch(parsed: Parsed) -> int:
    """Route the parsed subcommand, the name list, or the log tree setup."""
    scope = core_cli.value(parsed, "scope") if "scope" in parsed.values else "user"
    _require_scope(scope)
    if not parsed.command:
        if core_cli.flag(parsed, "list_logs"):
            for name in store.list_names(context.scope_dir(scope)):
                sys.stdout.write(name + "\n")
            return 0
        raise core_cli.UsageError(
            "missing action (append, expire, gc, label, provision-tree, rotate, show, stats, tail)",
            core_cli.render_usage(COMMAND_SPEC, command=parsed.command),
        )
    action = parsed.command[0]
    if action == "provision-tree":
        tree.provision(_tree(parsed))
        return 0
    return _run(action, options.from_parsed(parsed, scope=scope))


def _tree(parsed: Parsed) -> tree.Tree:
    """Return the log tree the host activation declared on the line."""
    system_root = core_cli.value(parsed, "system-root")
    system_subdirs = core_cli.value(parsed, "system-subdirs")
    user_subdirs = core_cli.value(parsed, "user-subdirs")
    chown_subdirs = core_cli.value(parsed, "chown-subdirs")
    user_root = (
        core_cli.value(parsed, "user-root") if "user-root" in parsed.values else ""
    )
    user_home = (
        core_cli.value(parsed, "user-home") if "user-home" in parsed.values else ""
    )
    owner = core_cli.value(parsed, "owner") if "owner" in parsed.values else ""
    return tree.Tree(
        system_root=Path(system_root) if system_root else None,
        system_subdirs=tuple(system_subdirs.split()),
        user_subdirs=tuple(user_subdirs.split()),
        chown_subdirs=tuple(chown_subdirs.split()),
        user_root=user_root,
        user_home=user_home,
        owner=owner,
    )


def _require_scope(scope: str) -> None:
    """Refuse a scope the log roots do not carry, before any arm reads it."""
    if scope not in context.SCOPES:
        raise console.LogsError(f"unknown scope '{scope}' (expected user or system)")


def _run(action: str, parsed: Options) -> int:
    """Run one subcommand and return its exit status."""
    match action:
        case "append":
            events.append(
                context.scope_dir(parsed.scope),
                parsed.name,
                stdin=sys.stdin,
                dry_run=parsed.dry_run,
            )
        case "label":
            events.label(
                parsed.label_id,
                parsed.label_verdict,
                note=parsed.note,
                log_name=parsed.label_log,
                dry_run=parsed.dry_run,
            )
        case "show":
            store.validate_name(parsed.name)
            if not parsed.name.endswith(".events") and (parsed.kind or parsed.harness):
                raise core_cli.UsageError(
                    "--kind and --harness apply only to .events logs",
                    core_cli.render_usage(COMMAND_SPEC, command=("show",)),
                )
            events.show(
                context.scope_dir(parsed.scope),
                parsed.name,
                since=parsed.since,
                kind=parsed.kind,
                harness=parsed.harness,
                as_json=parsed.as_json,
            )
        case "tail":
            store.validate_name(parsed.name)
            events.tail(
                context.scope_dir(parsed.scope), parsed.name, count=parsed.lines
            )
        case "stats":
            if parsed.name:
                store.validate_name(parsed.name)
            events.stats(
                context.scope_dir(parsed.scope),
                name=parsed.name,
                as_json=parsed.as_json,
            )
        case "rotate" | "expire" | "gc":
            _retention(action, parsed)
    return 0


def _retention(action: str, parsed: Options) -> None:
    """Rotate and expire one scope, in the order ``gc`` has always used."""
    directory = context.scope_dir(parsed.scope)
    expiry = parsed.expiry or os.environ.get("NUCLEUS_LOG_EXPIRY") or _DEFAULT_EXPIRY
    if action != "expire":
        rotation.rotate(
            directory,
            max_size=parsed.max_size
            or context.rotation_default("maxSize", _DEFAULT_MAX_SIZE),
            max_files=parsed.max_files
            or context.rotation_default("maxFiles", _DEFAULT_MAX_FILES),
            compress=parsed.compress
            or context.rotation_default("compress", _DEFAULT_COMPRESS),
            dry_run=parsed.dry_run,
        )
    if action != "rotate":
        rotation.expire(directory, expiry=expiry, dry_run=parsed.dry_run)
