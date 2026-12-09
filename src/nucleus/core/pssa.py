"""PSScriptAnalyzer over the tracked PowerShell files, run by ``pwsh``.

Selection, the process fan-out, the parse, the ordering, and the verdict live
here; the analyzer itself stays PowerShell, because ``PSScriptAnalyzer``, its
``.psd1`` settings, and ``Invoke-ScriptAnalyzer`` are PowerShell's own formats.
``src/nucleus/core/scripts/pssa.ps1`` is the engine one slice of files per
process.

WHY child processes rather than threads: the phase's cost is PSScriptAnalyzer
resolving each distinct command name through ``Get-Command`` once per process
(907 names, 109 s measured on the positional-parameter rule alone), and threads
inside one process share its unlocked static rule state while reaching only
1.8x on that workload. WHY four workers at most: the resolution is syscall-bound,
so on the full 240-file list the wall bottoms out at four workers (79 s, against
91 s at six and ten, 119 s with no fan-out), because each extra worker
re-resolves the shared command names against the same module paths. The 8-file
step keeps small scoped runs on the single-process path they already use.
"""

import math
import os
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, process
from nucleus.core.jsonio import JSON
from nucleus.core.steps.child import ChildContext
from nucleus.core.tree import Tree, TreeError

"""Public API of this module."""
__all__ = (
    "Diagnostic",
    "PssaError",
    "analyse",
    "format_diagnostic",
    "resolve_paths",
    "tracked_paths",
)

"""The analyzer engine, beside this module so a wheel and the store ship it."""
_ENGINE = Path(__file__).resolve().parent / "scripts" / "pssa.ps1"

"""The most analyzer processes one run starts, which is the measured wall-clock minimum."""
_MAX_WORKERS = 4

"""The file count one worker takes before the run splits into another process."""
_FILES_PER_WORKER = 8


@dataclass(frozen=True, slots=True)
class Diagnostic:
    """One analyzer finding, located in the file that carries it."""

    script_path: str
    line: int
    column: int
    severity: str
    message: str


class PssaError(Exception):
    """The analyzer could not run, or returned a payload outside the contract."""


def tracked_paths(context: ChildContext) -> tuple[str, ...]:
    """Return every tracked PowerShell file, relative to the checkout.

    ``git ls-files`` lists tracked files only, so an ignored path is already
    absent and no exclusion repeats ``.gitignore``. A submodule's files are not
    listed either, which is why the vendored trees need no exclusion here.
    """
    try:
        return Tree.of(context).tracked("*.ps1")
    except TreeError as error:
        raise PssaError(str(error)) from error


def resolve_paths(context: ChildContext, targets: Sequence[str]) -> tuple[Path, ...]:
    """Return ``targets`` as absolute paths, or raise naming the missing ones.

    A caller may pass checkout-relative or absolute paths. The step runner starts
    the step from an unrelated working directory, so a relative path resolves
    against the checkout, not against this process's own directory.
    """
    resolved = tuple(
        Path(target) if Path(target).is_absolute() else context.repo_root / target
        for target in targets
    )
    missing = tuple(path for path in resolved if not path.exists())
    if missing:
        names = ", ".join(str(path) for path in missing)
        raise PssaError(f"path not found: {names}")
    return resolved


def analyse(
    context: ChildContext, paths: Sequence[Path], *, settings: Path
) -> tuple[Diagnostic, ...]:
    """Analyze ``paths`` and return every finding in one stable order.

    The files are sorted and deduplicated before the split, so two runs over the
    same set hand each worker the same slice. Findings merge back in path, line,
    column, severity, and message order, which is what makes the report
    deterministic whatever order the processes finish in.
    """
    files = tuple(sorted(set(paths)))
    if not files:
        return ()
    workers = _worker_count(len(files))
    slices = tuple(files[index::workers] for index in range(workers))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [
            pool.submit(_run_slice, context, settings, chunk) for chunk in slices
        ]
        results = tuple(future.result() for future in futures)
    findings = [diagnostic for result in results for diagnostic in result]
    return tuple(
        sorted(
            findings,
            key=lambda diagnostic: (
                diagnostic.script_path,
                diagnostic.line,
                diagnostic.column,
                diagnostic.severity,
                diagnostic.message,
            ),
        )
    )


def format_diagnostic(diagnostic: Diagnostic) -> str:
    """Return one finding as ``path:line:column: [Severity] Message``."""
    return (
        f"{diagnostic.script_path}:{diagnostic.line}:{diagnostic.column}: "
        f"[{diagnostic.severity}] {diagnostic.message}"
    )


def _worker_count(total: int) -> int:
    """Return how many analyzer processes ``total`` files are split across.

    The caller only reaches this with a non-empty file list, so the ceiling is
    at least one. A host that cannot report its processor count fails here
    rather than guessing a split the measured wall clock does not support.
    """
    processors = os.process_cpu_count()
    if processors is None:
        raise PssaError("cannot determine the processor count for the analyzer split")
    return min(
        processors,
        _MAX_WORKERS,
        math.ceil(total / _FILES_PER_WORKER),
    )


def _run_slice(
    context: ChildContext, settings: Path, paths: Sequence[Path]
) -> tuple[Diagnostic, ...]:
    """Analyze one slice in its own ``pwsh`` process and parse its JSON array.

    ``NUCLEUS_REPO_ROOT`` reaches the engine through the run's environment,
    which is how a store snapshot still finds the checkout it analyzes. A failed
    worker keeps its own words: dropping its stderr would report an analyzer that
    never ran as a clean slice.
    """
    completed = process.run(
        (
            "pwsh",
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-File",
            str(_ENGINE),
            "-Settings",
            str(settings),
            *(str(path) for path in paths),
        ),
        cwd=context.repo_root,
        env=context.environment(),
        timeout=context.remaining(),
        check=False,
        new_session=True,
    )
    if not completed.ok:
        detail = completed.stderr.strip()
        suffix = f" {detail}" if detail else ""
        raise PssaError(
            "PowerShell lint worker process failed with exit code "
            f"{completed.returncode}.{suffix}"
        )
    if not completed.stdout.strip():
        raise PssaError("PowerShell lint worker returned no diagnostics payload.")
    return _parse(completed.stdout)


def _parse(payload: str) -> tuple[Diagnostic, ...]:
    """Return the diagnostics ``pssa.ps1`` reported, in the order it reported them.

    The engine prints one JSON array. An entry outside the documented shape is an
    error naming the payload: dropping it would report a file that does not
    analyze as clean.
    """
    document = jsonio.loads(payload, source=_ENGINE.name)
    if not isinstance(document, list):
        raise PssaError(f"{_ENGINE.name} returned no JSON array of diagnostics")
    found: list[Diagnostic] = []
    for entry in document:
        if not isinstance(entry, Mapping):
            raise PssaError(
                f"{_ENGINE.name} returned a diagnostic that is not an object: {entry!r}"
            )
        # WHY the cast: narrowing the recursive ``JSON`` alias's ``Mapping``
        # member leaves its key type unresolved, so name the shape that the
        # ``isinstance`` above just proved.
        record = cast("Mapping[str, JSON]", entry)
        script_path = record.get("ScriptPath")
        line = record.get("Line")
        column = record.get("Column")
        severity = record.get("Severity")
        message = record.get("Message")
        if (
            not isinstance(script_path, str)
            or not isinstance(line, int)
            or not isinstance(column, int)
            or not isinstance(severity, str)
            or not isinstance(message, str)
        ):
            raise PssaError(
                f"{_ENGINE.name} returned a malformed diagnostic: {record!r}"
            )
        found.append(
            Diagnostic(
                script_path=script_path,
                line=line,
                column=column,
                severity=severity,
                message=message,
            )
        )
    return tuple(found)
