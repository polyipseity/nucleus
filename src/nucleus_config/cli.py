"""The ``nucleus config`` entry point: dispatch, the usage text, and the exit code.

The shell entry point owned all of this. The document model now lives in
:mod:`nucleus_config.store` and this module keeps the subcommand surface, the
flag grammar, and the statuses that ``scripts/config.sh`` and every caller of it
observe.
"""

import sys
from collections.abc import Sequence

from nucleus import Invocation
from nucleus_config import console, store

"""Public API of this module."""
__all__ = ("main",)

"""The usage text, byte-identical to the text the shell entry point printed."""
_USAGE = """usage: nucleus config [-h|--help] get [<section.key>]|set <section.key> <value>|list [--json]
  Manage runtime configuration for nucleus services.
  get [<section.key>]       Print config value(s). Omit key to dump all.
  set <section.key> <val>   Set a config key (value is JSON-typed).
  list [--json]             Print all config as flat key=value pairs, or as a dotted-key JSON object with --json.
  -h|--help                 Show usage.
"""


def main(invocation: Invocation) -> int:
    """Run ``nucleus config`` and return its exit code, never raising for a caller mistake."""
    try:
        return _dispatch(invocation)
    except console.ConfigError as error:
        if not error.reported:
            console.error_line(str(error))
        return error.code
    except KeyboardInterrupt:
        # WHY: an interrupted run stops the command like the shell's own SIGINT
        # would, and reports the conventional status.
        return 130


def _dispatch(invocation: Invocation) -> int:
    """Route the leading subcommand word, the usage request, or the unknown word."""
    arguments = invocation.args
    action = arguments[0] if arguments else ""
    if action in ("-h", "--help"):
        sys.stdout.write(_USAGE)
        return 0
    if action == "get":
        return _get(arguments[1:])
    if action == "set":
        return _set(arguments[1:])
    if action == "list":
        return _list(arguments[1:])
    console.error_line(f"unknown command '{action}'")
    return 1


def _get(arguments: Sequence[str]) -> int:
    """Print the whole document, one section, or one value."""
    if not arguments:
        sys.stdout.write(store.merged_text())
        return 0
    if len(arguments) > 1:
        console.error_line(f"unsupported argument '{arguments[1]}'")
        return 1
    try:
        value = store.value_at(store.merged(), arguments[0])
    except KeyError:
        # WHY silent: an unknown key keeps the shell's contract, one status and
        # no output, which is distinct from a malformed document.
        return 1
    sys.stdout.write(store.render(value) + "\n")
    return 0


def _set(arguments: Sequence[str]) -> int:
    """Store one JSON-typed value, joining every remaining word as the shell did."""
    if len(arguments) < 2:
        console.error_line("set requires a key and a value")
        return 1
    store.set_value(arguments[0], " ".join(arguments[1:]))
    return 0


def _list(arguments: Sequence[str]) -> int:
    """Print the flat document, as ``key=value`` lines or as one JSON object."""
    as_json = False
    for token in arguments:
        if token == "--json":
            as_json = True
        elif token in ("-h", "--help"):
            sys.stdout.write(_USAGE)
            return 0
        else:
            console.error_line(f"unsupported argument '{token}'")
            return 1
    sys.stdout.write(store.listed(as_json=as_json))
    return 0
