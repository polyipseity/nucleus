"""The ``nucleus logs`` entry point: dispatch, the usage text, and the exit code.

The shell entry point owned all of this. The append half now lives in
:mod:`nucleus_logs.events`, rotation and expiry in :mod:`nucleus_logs.rotation`,
and this module keeps the subcommand surface, the flag groups, and the exit
status that ``scripts/logs.sh``, ``log-gc.sh``, and ``nucleus gc`` observe.
"""

import os
import sys
from pathlib import Path

from nucleus import Invocation
from nucleus_logs import console, context, events, options, rotation, store, tree
from nucleus_logs.options import Options

"""Public API of this module."""
__all__ = ("main",)

"""The usage text, byte-identical to the text the shell entry point printed."""
_USAGE = """usage: nucleus logs <subcommand> [options] | --list-logs [--scope <user|system>]
  Append, inspect, rotate, and expire nucleus JSONL event logs.
  append <log-name>                      Append one JSON event object read from stdin.
  expire [--scope <user|system>]         Delete archives older than the expiry.
  gc [--scope <user|system>]             Rotate, then expire.
  label <id> <verdict> [options]         Append a kind=label event (verdict: correct, false-allow, false-deny).
  provision-tree <system-root> <system-subdirs> <user-subdirs> <chown-subdirs>
                 [<user-root> [<user-home> [<owner>]]]
                                         Create the log tree an activation needs before
                                         any service starts, and chown the user tree.
  rotate [--scope <user|system>]         Rotate logs larger than the size limit.
  show <log-name> [options]              Print matching events, oldest first.
  stats [--scope <user|system>]          Count events, bytes, and archives per log.
  tail <log-name> [--scope <user|system>]  Print the last events (default: 10).

  --list-logs              Print known log names, one per line.
  --compress <true|false>  Compress rotated archives (default: services schema).
  --expiry <duration>      Archive retention, e.g. 7d (default: NUCLEUS_LOG_EXPIRY or 7d).
  --harness <name>         show: keep events whose harness matches.
  --json                   Emit one JSON document instead of text.
  --kind <kind>            show: keep events whose kind matches.
  --lines <count>          tail: number of events to print (default: 10).
  --log <name>             label/stats: log name (label default: harness).
  --max-files <count>      Rotated archives to keep (default: services schema).
  --max-size <bytes>       Rotation threshold in bytes (default: services schema).
  --scope <user|system>    Log root to operate on (default: user).
  --since <iso>            show: keep events at or after an ISO-8601 timestamp.
  --note <text>            label: free-text justification stored as the note.
  --dry-run                Report what would change without writing.
  -h|--help                Show usage.
"""

"""The subcommand words the shell dispatched before parsing any flag."""
_SUBCOMMANDS = frozenset(
    {
        "append",
        "expire",
        "gc",
        "label",
        "provision-tree",
        "rotate",
        "show",
        "stats",
        "tail",
    }
)

"""The subcommand summary the missing-word and unknown-word errors carry."""
_SUBCOMMAND_LIST = (
    "append, expire, gc, label, provision-tree, rotate, show, stats, tail"
)

"""The retention ``nucleus logs`` and ``nucleus gc`` fall back to.

WHY its own variable: retention used to read ``NUCLEUS_GC_EXPIRY``, a Nix GC
knob, so raising GC retention silently raised log retention too. One concern,
one variable.
"""
_DEFAULT_EXPIRY = "7d"

"""The rotation defaults the shell's ``logs_schema_default`` fell back to."""
_DEFAULT_MAX_SIZE = "10000000"

"""The archive count the shell fell back to when the schema names none."""
_DEFAULT_MAX_FILES = "4"

"""Whether rotation compresses by default when the schema names no value."""
_DEFAULT_COMPRESS = "true"


def main(invocation: Invocation) -> int:
    """Run ``nucleus logs`` and return its exit code, never raising for a caller mistake."""
    try:
        return _dispatch(invocation)
    except console.LogsError as error:
        if not error.reported:
            console.error_line(str(error))
        return error.code
    except KeyboardInterrupt:
        # WHY: a reader interrupted at the terminal stops the command like the
        # shell's own SIGINT would, and reports the conventional status.
        return 130


def _dispatch(invocation: Invocation) -> int:
    """Route the leading subcommand word, the usage request, or the name list."""
    scope = invocation.values.get("scope", "user")
    arguments = invocation.args
    action = arguments[0] if arguments else ""
    if action in ("-h", "--help", "help"):
        sys.stdout.write(_USAGE)
        return 0
    if action == "--list-logs":
        _list_logs(arguments[1:], scope)
        return 0
    if not action:
        if "list-logs" in invocation.flags:
            _list_logs((), scope)
            return 0
        _usage_error(f"missing subcommand ({_SUBCOMMAND_LIST})")
    if action not in _SUBCOMMANDS:
        _usage_error(f"unknown subcommand '{action}' ({_SUBCOMMAND_LIST})")
    # WHY here as well as after the parse: a scope that came before the
    # subcommand must fail even for a group that never reads it.
    _require_scope(scope)
    if action == "provision-tree":
        tree.provision(_tree(arguments[1:]))
        return 0
    return _run(action, _parse(action, arguments[1:], scope))


def _tree(arguments: tuple[str, ...]) -> tree.Tree:
    """Return the log tree the host activation declared on the line.

    Four arguments are always present and the last three are optional, which is
    the shape both host activation scripts write: macOS names no owner because
    the console session supplies it, and NixOS names both because its activation
    runs as root with no console user to infer from.

    Raises:
        LogsError: When the line does not carry four to seven arguments.
    """
    if not 4 <= len(arguments) <= 7:
        _usage_error(
            "provision-tree needs <system-root> <system-subdirs> <user-subdirs> "
            "<chown-subdirs> [<user-root> [<user-home> [<owner>]]]"
        )
    padded = (*arguments, "", "", "")
    system_root, system_subdirs, user_subdirs, chown_subdirs = padded[:4]
    user_root, user_home, owner = padded[4:7]
    return tree.Tree(
        system_root=Path(system_root) if system_root else None,
        system_subdirs=tuple(system_subdirs.split()),
        user_subdirs=tuple(user_subdirs.split()),
        chown_subdirs=tuple(chown_subdirs.split()),
        user_root=user_root,
        user_home=user_home,
        owner=owner,
    )


def _parse(action: str, arguments: tuple[str, ...], scope: str) -> Options:
    """Return the options ``action`` carries, printing the usage where the shell did."""
    match action:
        case "label":
            parsed = options.label(arguments)
            _require_scope(parsed.scope)
            return parsed
        case "append" | "show" | "tail":
            parsed = options.named(action, arguments, scope=scope)
        case _:
            parsed = options.control(action, arguments, scope=scope)
    _require_scope(parsed.scope)
    return parsed


def _require_scope(scope: str) -> None:
    """Refuse a scope the log roots do not carry, before any arm reads it."""
    if scope not in context.SCOPES:
        raise console.LogsError(f"unknown scope '{scope}' (expected user or system)")


def _list_logs(arguments: tuple[str, ...], scope: str) -> None:
    """Print the live log names under the resolved root, one per line."""
    selected = options.scope_only(arguments, scope=scope)
    _require_scope(selected)
    for name in store.list_names(context.scope_dir(selected)):
        sys.stdout.write(name + "\n")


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


def _usage_error(message: str) -> None:
    """Write one error line, then the usage to stderr, then abandon the run.

    Raises:
        LogsError: Always, already reported, so the caller only returns the code.
    """
    console.error_line(message)
    sys.stderr.write(_USAGE)
    raise console.LogsError(message, 1, reported=True)
