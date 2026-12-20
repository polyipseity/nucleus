"""Run a validated DSC v3 document through the ``dsc`` engine.

The wrapper locates the ``dsc`` binary on PATH, builds the exact argv for the
``get``, ``test``, and ``set`` verbs, runs it through
:mod:`nucleus.core.process`, reports each invocation through the shared
console helper, and raises :class:`DscEngineError` carrying the captured output
when the engine exits non-zero.

Four Windows-host proofs stay owed rather than assumptions encoded in this
module's typing:

1. which resource type names ``dsc resource list`` publishes for the WinGet
   package resource (the documented candidate is ``Microsoft.WinGet/Package``);
2. what exit codes ``dsc config set`` and ``dsc config test`` return for
   success, partial failure, and a schema error, so every non-zero exit is one
   failure here and its status stays uninterpreted;
3. whether ``winget install Microsoft.DSC`` installs the engine and puts
   ``dsc`` on PATH, so the missing-binary error names the engine without
   claiming an unverified install command;
4. whether ``dsc resource list`` on a fresh host (or the first apply) resolves
   the resources the shipped documents use: ``Microsoft.WinGet/Package``,
   ``Microsoft.Windows/Registry``, ``Microsoft.Windows/Environment/Variable``,
   ``Microsoft.Windows.Settings/*``, ``OpenDsc.Windows/OptionalFeature``, and
   ``PSDscResources/Script`` under ``Microsoft.Windows/WindowsPowerShell``
   adapters. PowerShell-adapter modules have no documented auto-install and
   DSC v3 bootstraps none, so fresh-host resolution remains an owed
   Windows-host proof.
"""

import shutil
import sys
from enum import StrEnum
from pathlib import Path

from nucleus.core import output, process
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = ("DscEngineError", "Verb", "run_config")

"""The command name the engine reports under."""
_COMMAND = "dsc"

"""The engine installation the missing-binary error names."""
_INSTALL_HINT = "install the DSC v3 engine (Microsoft.DSC)"


class Verb(StrEnum):
    """The three ``dsc config`` verbs this wrapper runs."""

    GET = "get"
    SET = "set"
    TEST = "test"


class DscEngineError(RuntimeError):
    """The DSC v3 engine is missing or a ``dsc config`` invocation failed."""


def run_config(verb: Verb, document: Path) -> process.Completed:
    """Run ``dsc config <verb> --file <document>`` and return its result.

    Raises:
        DscEngineError: When the ``dsc`` binary is not on PATH, or when the
            engine exits non-zero; the message carries the captured output.
    """
    _require_engine()
    _report(_COMMAND, f"Running DSC config {verb.value}: {document}")
    argv = (_COMMAND, "config", verb.value, "--file", str(document))
    completed = process.run(argv, check=False)
    if not completed.ok:
        raise DscEngineError(_failure_message(verb, document, completed))
    return completed


def _require_engine() -> None:
    """Raise when the ``dsc`` binary is not on PATH."""
    name = process.executable(_COMMAND)
    if shutil.which(name) is None:
        raise DscEngineError(
            f"'{name}' was not found on PATH; {_INSTALL_HINT} before running "
            "DSC documents."
        )


def _failure_message(verb: Verb, document: Path, completed: process.Completed) -> str:
    """Return the error message for a non-zero exit, carrying the captured output."""
    lines = [
        (
            f"{_COMMAND} config {verb.value} failed for '{document}' with exit code "
            f"{completed.returncode}."
        )
    ]
    if completed.stdout:
        lines.append(f"stdout:\n{completed.stdout.rstrip()}")
    if completed.stderr:
        lines.append(f"stderr:\n{completed.stderr.rstrip()}")
    return "\n".join(lines)


def _report(command: str, message: str, level: Level | None = None) -> None:
    """Write one console line for ``message`` at ``level``."""
    output.emit(
        command,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
