"""Talking to the Ollama client: readiness, the installed list, and one command.

Every call passes the resolved endpoint as ``OLLAMA_HOST`` and keeps the rest of
the environment. ``list`` streams live to stderr while its stdout is parsed
separately; ``show`` is a hidden protocol read because its output is parsed;
``pull`` and ``rm`` stream live because their progress belongs on the terminal
while the command runs.
"""

import os
import shutil
import sys
from collections.abc import Mapping, Sequence
from typing import cast

from nucleus.core import jsonio, process

# WHY the alias: this module exports its own ``stream`` command wrapper.
from nucleus.core import stream as core_stream
from nucleus.core.jsonio import JSON
from nucleus_ai import console, context

"""Public API of this module."""
__all__ = (
    "available",
    "capture",
    "installed",
    "responding",
    "show_digest",
    "stream",
)

"""The label every AI command line carries."""
_LABEL = "ai"


def available() -> bool:
    """Return whether the ``ollama`` client is on PATH."""
    return shutil.which("ollama") is not None


def responding(environment: context.Environment) -> bool:
    """Return whether the server answered ``ollama list``."""
    return _list_probe(environment).ok


def installed(environment: context.Environment) -> tuple[str, ...]:
    """Return every installed model name, in the order ``ollama list`` prints them.

    Raises:
        nucleus_ai.console.AiError: ``ollama list`` exited non-zero.
    """
    completed = _list_probe(environment)
    if not completed.ok:
        raise console.AiError(
            f"ollama list exited with status {completed.returncode}",
            code=completed.returncode,
        )
    names: list[str] = []
    for line in completed.stdout.splitlines()[1:]:
        fields = line.split()
        if fields:
            names.append(fields[0])
    return tuple(names)


def show_digest(model: str, environment: context.Environment) -> str | None:
    """Return the digest ``ollama show`` reports for ``model``, or ``None``.

    WHY the failure is silent: the probe backs an advisory check against the
    lockfile, and a client without ``--format json`` reports nothing here.
    """
    completed = capture(("ollama", "show", "--format", "json", model), environment)
    if not completed.ok:
        return None
    try:
        document: JSON = jsonio.loads(completed.stdout, source="ollama show")
    except ValueError:
        return None
    if not isinstance(document, Mapping):
        return None
    # WHY: narrowing the recursive `JSON` alias drops the type arguments of its
    # `Mapping` member, so restore what `isinstance` just proved.
    mapping = cast("Mapping[str, JSON]", document)
    digest = mapping.get("digest")
    return digest if isinstance(digest, str) else None


def _list_probe(environment: context.Environment) -> process.Completed:
    """Run ``ollama list`` live to stderr while returning its stdout for parsing."""
    return core_stream.run(
        ("ollama", "list"),
        display=core_stream.Display.LIVE,
        label=_LABEL,
        env=_child_environment(environment),
        check=False,
        out=sys.stderr,
        err=sys.stderr,
    )


def capture(argv: Sequence[str], environment: context.Environment) -> process.Completed:
    """Run ``argv`` and return both captured streams without raising."""
    return core_stream.run(
        argv,
        display=core_stream.Display.HIDDEN,
        label=_LABEL,
        reason=core_stream.HiddenReason.PROTOCOL,
        env=_child_environment(environment),
        check=False,
    )


def stream(argv: Sequence[str], environment: context.Environment) -> int:
    """Run ``argv`` with both streams inherited and return its exit status."""
    # WHY inherited streams: `ollama pull` reports progress while it runs, and a
    # captured pipe would hold that output until the transfer finished.
    return core_stream.run(
        tuple(argv),
        display=core_stream.Display.LIVE,
        label=_LABEL,
        env=_child_environment(environment),
        check=False,
        stdio=core_stream.Stdio.INHERIT,
    ).returncode


def _child_environment(environment: context.Environment) -> dict[str, str]:
    """Return this process's environment with the resolved endpoint added."""
    return {**os.environ, "OLLAMA_HOST": environment.ollama_host}
