"""``output``: the F1 printers a shell script calls, one process per line.

``src/scripts/lib/lib.sh`` binds ``say``, ``error``, ``warn``, ``notice``,
``dry_run``, ``nuc_done``, and ``die`` to the calling script's label, to its two
streams, and to its colour state. :mod:`nucleus.core.output` already owns that
grammar in Python, and a shell function cannot reach it, so this verb is the
process boundary between the two: one invocation prints one line through
:func:`nucleus.core.output.emit`.

WHY a process per printed line: the alternative is a second implementation of
the grammar in shell, which is the duplication the port exists to remove. The
subprocess cost is the accepted price of one implementation, so no shell shim
prints through this verb and no second grammar was added beside it.

The label is the one piece of state a subprocess cannot inherit from the
calling script. ``--label`` overrides it for one line, and with no override the
label comes from ``NUCLEUS_OUTPUT_LABEL``, which is the variable a script sets
once from its own name, exactly as ``lib.sh`` derived ``_nuc_prefix`` from
``$0``. With neither, the call is refused rather than printed under the wrong
name.

The label is resolved before the message is built, so a message word that begins
with ``-l`` stays a word rather than becoming a second label pair. That is why
this verb calls :func:`nucleus.core.output.emit` directly: the printer methods
wrap the same function and would re-read the leading pair.
"""

import os
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType

from nucleus.core import output
from nucleus.core.output import Level
from nucleus_utils import usage
from nucleus_utils.console import error

"""Public API of this module."""
__all__ = ("run",)

"""The long option that names the label of a single line."""
_LABEL_FLAG = "--label"

"""The variable a shell script sets once to supply its own label."""
_LABEL_VARIABLE = "NUCLEUS_OUTPUT_LABEL"


@dataclass(frozen=True, slots=True)
class _Verb:
    """One shell helper this verb reproduces."""

    level: Level | None
    status: int
    done: bool = False


"""Each caller-facing verb token and the ``lib.sh`` helper it stands for.

The tokens are kebab-case because every command-surface verb is, so ``dry_run``
is written ``dry-run`` and ``nuc_done`` is written ``done``. ``error`` and
``die`` both report at the error level and both exit 1, which is the status
``error`` returned and the status ``die`` exited with; they stay separate tokens
because the caller's ``|| exit 1``, not the token, is what keeps a ``die`` site
from continuing.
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


def run(args: tuple[str, ...]) -> int:
    """Dispatch one ``nucleus utils output`` call and return its exit code.

    A bare invocation and ``-h``/``--help`` print the verb usage and exit 0. An
    unknown verb, a call with no resolvable label, a message verb with no words,
    or a ``done`` carrying a message is refused with status 1 rather than printed
    under a guess.
    """
    if not args or args[0] in ("-h", "--help"):
        sys.stdout.write(usage.OUTPUT)
        return 0
    verb = _VERBS.get(args[0])
    if verb is None:
        error(f"unknown verb: {args[0]}")
        sys.stderr.write(usage.OUTPUT)
        return 1
    call = _call(args[1:], args[0], verb)
    if call is None:
        return 1
    label, message = call
    if verb.done:
        sys.stdout.write(output.format_done(label, paint=output.palette()) + "\n")
    else:
        output.emit(
            label,
            message,
            level=verb.level,
            palette=output.palette(),
            stdout=sys.stdout,
            stderr=sys.stderr,
        )
    return verb.status


def _call(args: Sequence[str], token: str, verb: _Verb) -> tuple[str, str] | None:
    """Return the label and the single-line message, or report why the call cannot print.

    ``--label`` followed by a value is read only at the start of the arguments,
    because ``lib.sh`` read its ``-l`` pair before it joined the remaining
    arguments, so a later ``--label`` is a word of the message. The words are
    joined with single spaces for the same reason: ``"$*"`` made one line, never
    one line per argument.
    """
    words = tuple(args)
    label: str | None = None
    if words[:1] == (_LABEL_FLAG,):
        if len(words) < 2:
            error(f"{_LABEL_FLAG} needs a value")
            sys.stderr.write(usage.OUTPUT)
            return None
        label = words[1]
        words = words[2:]
    if label is None:
        label = os.environ.get(_LABEL_VARIABLE)
    if label is None:
        error(f"no label: give {_LABEL_FLAG} <label> or set {_LABEL_VARIABLE}")
        sys.stderr.write(usage.OUTPUT)
        return None
    if verb.done:
        if words:
            error("done carries no message")
            sys.stderr.write(usage.OUTPUT)
            return None
        return label, ""
    if not words:
        error(f"{token} needs a message")
        sys.stderr.write(usage.OUTPUT)
        return None
    return label, " ".join(words)
