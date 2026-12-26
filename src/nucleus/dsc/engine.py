"""Run a validated DSC v3 document through the ``dsc`` engine.

The wrapper locates the ``dsc`` binary on PATH, builds the exact argv for the
``get``, ``test``, and ``set`` verbs, streams it through
:mod:`nucleus.core.stream`, and raises :class:`DscEngineError` carrying the
captured output when the engine exits non-zero.
"""

import shutil
from enum import StrEnum
from pathlib import Path

from nucleus.core import process, stream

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


def run_config(
    verb: Verb,
    document: Path,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> process.Completed:
    """Run ``dsc config <verb> --file <document>`` and return its result.

    Raises:
        DscEngineError: When the ``dsc`` binary is not on PATH, or when the
            engine exits non-zero; the message carries the captured output.
    """
    _require_engine()
    argv = (_COMMAND, "config", verb.value, "--file", str(document))
    completed = stream.run(
        argv,
        display=stream.Display.LIVE,
        label=_COMMAND,
        check=False,
        report=report,
        stage=stage,
    )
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
