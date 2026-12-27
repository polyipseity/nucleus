"""The ``nucleus config`` entry point: dispatch, the usage text, and the exit code.

The document model lives in :mod:`nucleus_config.store`; this entry point keeps
the subcommand surface, the flag grammar, and the statuses that callers
observe.
"""

import sys

from nucleus import Invocation
from nucleus.core import cli as core_cli
from nucleus.core.cli import CommandSpec, Option, Parsed, Positional, Subcommand
from nucleus_config import console, store

"""Public API of this module."""
__all__ = ("COMMAND_SPEC", "main")

"""The command name for ``nucleus config``."""
_COMMAND = "config"

"""The declarative grammar of ``nucleus config``."""
COMMAND_SPEC = CommandSpec(
    name="config",
    summary="Read and write nucleus runtime configuration.",
    description="Manage runtime configuration for nucleus services.",
    options=(
        Option(
            long="--help",
            short="-h",
            dest="help",
            takes_value=False,
            help="Show help.",
        ),
    ),
    subcommands=(
        Subcommand(
            name="get",
            summary="Print config value(s). Omit key to dump all.",
            handler="get",
            positionals=(
                Positional(
                    name="key",
                    help="section.key",
                    value_source="config-keys",
                ),
            ),
        ),
        Subcommand(
            name="set",
            summary="Set a config key (value is JSON-typed).",
            handler="set",
            positionals=(
                Positional(
                    name="key",
                    help="section.key",
                    required=True,
                    value_source="config-keys",
                ),
                Positional(
                    name="value",
                    help="JSON-typed value",
                    required=True,
                    variadic=True,
                ),
            ),
        ),
        Subcommand(
            name="list",
            summary="Print all config as flat key=value pairs.",
            handler="list",
            options=(
                Option(
                    long="--json",
                    short=None,
                    dest="json",
                    takes_value=False,
                    help="Print config as a dotted-key JSON object",
                ),
            ),
        ),
    ),
)


def main(invocation: Invocation) -> int:
    """Run ``nucleus config`` and return its exit code, never raising for a caller mistake."""
    try:
        try:
            parsed = core_cli.parse_invocation(COMMAND_SPEC, invocation)
        except core_cli.UsageError as error:
            return core_cli.fail_usage(COMMAND_SPEC, error)
        if parsed.help:
            return core_cli.write_help(COMMAND_SPEC, parsed.command)
        return _dispatch(parsed)
    except console.ConfigError as error:
        if not error.reported:
            console.error_line(str(error))
        return error.code
    except KeyboardInterrupt:
        # WHY: an interrupted run stops the command and reports the conventional
        # SIGINT status.
        return 130


def _dispatch(parsed: Parsed) -> int:
    """Route the parsed subcommand to its handler."""
    match parsed.command:
        case ("get",):
            return _get(parsed)
        case ("set",):
            return _set(parsed)
        case ("list",):
            return _list(parsed)
        case _:
            error = core_cli.UsageError(
                f"unknown command {' '.join(parsed.command)}",
                core_cli.render_usage(COMMAND_SPEC, command=parsed.command),
            )
            return core_cli.fail_usage(COMMAND_SPEC, error)


def _get(parsed: Parsed) -> int:
    """Print the whole document, one section, or one value."""
    key = parsed.values.get("key")
    if key is None:
        sys.stdout.write(store.merged_text())
        return 0
    if not isinstance(key, str):
        raise TypeError("config key must be a scalar string")
    try:
        value = store.value_at(store.merged(), key)
    except KeyError:
        # WHY silent: an unknown key returns one non-zero status and no output,
        # which is distinct from a malformed document.
        return 1
    sys.stdout.write(store.render(value) + "\n")
    return 0


def _set(parsed: Parsed) -> int:
    """Store one JSON-typed value, joining every remaining word."""
    key = core_cli.value(parsed, "key")
    words = core_cli.values(parsed, "value")
    store.set_value(key, " ".join(words))
    return 0


def _list(parsed: Parsed) -> int:
    """Print the flat document, as ``key=value`` lines or as one JSON object."""
    sys.stdout.write(store.listed(as_json=core_cli.flag(parsed, "json")))
    return 0
