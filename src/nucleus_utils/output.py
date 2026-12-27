"""``output``: the F1 printers a shell script calls, one process per line.

:mod:`nucleus.core.output` owns the grammar, the colour state, and the two
streams, and a shell script cannot reach it, so this verb is the process
boundary between the two: one invocation prints one line through
:func:`nucleus.core.output.emit`.

WHY a process per printed line: the alternative is a second implementation of
the grammar in shell. The subprocess cost is the accepted price of one
implementation, so no shell shim prints through this verb and no second grammar
exists beside it.

The label is the one piece of state a subprocess cannot inherit from the
calling script. ``--label`` overrides it for one line, and with no override the
label comes from ``NUCLEUS_OUTPUT_LABEL``, which is the variable a script sets
once from its own name. With neither, the call is refused rather than printed
under the wrong name.

The label is resolved before the message is built, so a message word that begins
with ``-l`` stays a word rather than becoming a second label pair. That is why
this verb calls :func:`nucleus.core.output.emit` directly: the printer methods
wrap the same function and would re-read the leading pair.
"""

import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from nucleus.core import cli as core_cli
from nucleus.core import output
from nucleus.core.cli import Parsed
from nucleus.core.output import Level
from nucleus_utils.console import error
from nucleus_utils.spec import require_action

"""Public API of this module."""
__all__ = ("run",)

"""The long option that names the label of a single line."""
_LABEL_FLAG = "--label"

"""The variable a shell script sets once to supply its own label."""
_LABEL_VARIABLE = "NUCLEUS_OUTPUT_LABEL"


@dataclass(frozen=True, slots=True)
class _Verb:
    """One verb token's level, exit status, and whether it prints the done line."""

    level: Level | None
    status: int
    done: bool = False


"""Each caller-facing verb token and the line it prints.

The tokens are kebab-case because every command-surface verb is. ``error`` and
``die`` both report at the error level and both exit 1; they stay separate tokens
because a command cannot end its caller, so a shell call site that must stop
writes ``|| exit 1`` after ``die`` itself.
"""
_VERBS: Mapping[str, _Verb] = MappingProxyType(
    {
        "die": _Verb(level=Level.ERROR, status=1),
        "done": _Verb(level=None, status=0, done=True),
        "dry-run": _Verb(level=Level.DRY_RUN, status=0),
        "error": _Verb(level=Level.ERROR, status=1),
        "notice": _Verb(level=Level.NOTICE, status=0),
        "say": _Verb(level=None, status=0),
        "warn": _Verb(level=Level.WARNING, status=0),
    }
)


def run(parsed: Parsed) -> int:
    """Print one F1 line from the parsed output invocation."""
    token = require_action(parsed, tuple(_VERBS))
    verb = _VERBS[token]
    label = (
        core_cli.value(parsed, "label")
        if "label" in parsed.values
        else os.environ.get(_LABEL_VARIABLE)
    )
    if label is None:
        error(f"no label: give {_LABEL_FLAG} <label> or set {_LABEL_VARIABLE}")
        return 1
    if verb.done:
        sys.stdout.write(output.format_done(label, paint=output.palette()) + "\n")
        return verb.status
    words = core_cli.values(parsed, "message") if "message" in parsed.values else ()
    if not words:
        error(f"{token} needs a message")
        return 1
    output.emit(
        label,
        " ".join(words),
        level=verb.level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
    return verb.status
