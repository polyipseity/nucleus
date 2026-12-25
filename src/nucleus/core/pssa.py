"""PSScriptAnalyzer over the tracked PowerShell files, run by ``pwsh``.

Selection, the process fan-out, the parse, the ordering, and the verdict live
here; the analyzer itself stays PowerShell, because ``PSScriptAnalyzer``, its
``.psd1`` settings, and ``Invoke-ScriptAnalyzer`` are PowerShell's own formats.
The engine text is :data:`_ENGINE_SCRIPT`, which each run writes into its own
temporary directory: one worker process runs it over one slice of files, so the
tree holds no PowerShell copy of the analyzer.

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
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, stream
from nucleus.core.jsonio import JSON
from nucleus.core.steps.child import ChildContext
from nucleus.core.tree import Tree, TreeError

"""Public API of this module."""
__all__ = (
    "POWERSHELL_PATHSPECS",
    "POWERSHELL_SUFFIXES",
    "Diagnostic",
    "PssaError",
    "analyse",
    "format_diagnostic",
    "resolve_paths",
    "tracked_paths",
)

"""The suffixes that mark PowerShell source.

A ``.ps1.in`` shell template is substituted text, and it is still PowerShell: a
bare ``.ps1`` pattern would drop it from every PowerShell gate while each run
stayed green, so the one definition lives here and every selector reads it.
"""
POWERSHELL_SUFFIXES = (".ps1", ".ps1.in")

"""The ``git ls-files`` and directory-walk patterns matching those suffixes."""
POWERSHELL_PATHSPECS = ("*.ps1", "*.ps1.in")

"""The file name the engine takes in the run's temporary directory."""
_ENGINE_NAME = "pssa.ps1"

"""The analyzer engine, carried as text so the tree holds no PowerShell copy.

The driver owns selection, the process fan-out, the ordering, and the report.
This engine loads the settings file, narrows the rule set to the enabled
severities, and runs ``Invoke-ScriptAnalyzer`` over one slice of paths in its own
process. One process per slice is what keeps each worker's per-rule
``Get-Command`` resolution from sharing static rule state with another slice.

WHY embedded rather than shipped beside this module: the repository holds no
analyzer script, and a wheel carries no ``scripts`` tree, so the run materialises
this text instead of depending on a path only one of the two layouts has.

stdout is the JSON protocol: one array of
``{ScriptPath, Line, Column, Severity, Message}`` objects and nothing else. Exit
codes: 0 when the analysis ran, 1 when it could not run.
"""
_ENGINE_SCRIPT = """<#
.SYNOPSIS
  Analyzes the given PowerShell files with PSScriptAnalyzer and prints one JSON
  array of diagnostics.

.DESCRIPTION
  The Python driver owns file selection, the process fan-out, the ordering, and
  the report. This script is the analyzer itself: it loads the settings file,
  narrows the rule set to the enabled severities, and runs
  Invoke-ScriptAnalyzer over one slice of paths in its own process. One process
  per slice is what keeps each worker's per-rule Get-Command resolution from
  sharing static rule state with another slice; the driver decides the split.
  The driver writes this text into a temporary directory for the run, so the
  repository holds no copy of it.

.PARAMETER Settings
  PSScriptAnalyzerSettings .psd1 controlling enabled rules and severities.

.PARAMETER Paths
  Paths to analyze. The driver resolves and checks them before calling.

.EXAMPLE
  # The driver writes this engine to a temporary directory and runs:
  pwsh -NoLogo -NoProfile -NonInteractive -File <temp>/pssa.ps1 -Settings <settings.psd1> <file.ps1...>

.NOTES
  stdout is the JSON protocol: one array of
  {ScriptPath, Line, Column, Severity, Message} objects and nothing else.
  Exit codes: 0 when the analysis ran, 1 when it could not run.
#>

[CmdletBinding()]
param(
  [Parameter(Mandatory = $true)]
  [string]$Settings,
  # WHY ValueFromRemainingArguments: the driver passes one slice as several
  # paths after -Settings, and a plain [string[]] at position 0 would bind the
  # first path and reject the rest.
  [Parameter(Position = 0, ValueFromRemainingArguments = $true)]
  [string[]]$Paths = @()
)

# WHY NUCLEUS_REPO_ROOT: the driver writes this script into a temporary
# directory, so there is no src tree beside it to walk, and the checkout named
# by the run's environment is the one place the guard still lives. An unset
# variable is an error rather than a guessed path.
if (-not $env:NUCLEUS_REPO_ROOT) {
  [Console]::Error.WriteLine('pssa: error: NUCLEUS_REPO_ROOT is required to find src/nucleus_utils/shell/pwsh-guard.ps1')
  exit 1
}
. (Join-Path $env:NUCLEUS_REPO_ROOT 'src/nucleus_utils/shell/pwsh-guard.ps1')
Assert-NucleusPowerShell -Minimum '7.0'

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Write-PssaFailure {
  param([Parameter(Mandatory)][string]$Message)
  # stdout belongs to the JSON protocol, so every failure goes to stderr.
  [Console]::Error.WriteLine("pssa: error: $Message")
}

if (-not (Get-Module -ListAvailable -Name PSScriptAnalyzer)) {
  Write-PssaFailure 'PSScriptAnalyzer module is required for lint phase. Install with: Install-Module PSScriptAnalyzer -Scope CurrentUser'
  exit 1
}

try {
  Import-Module PSScriptAnalyzer -ErrorAction Stop
}
catch {
  Write-PssaFailure "cannot import PSScriptAnalyzer: $($_.Exception.Message)"
  exit 1
}

# Pre-import PSReadLine to cut the implicit Get-Command overhead PSSA pays per rule.
Import-Module PSReadLine -ErrorAction SilentlyContinue  # check-suppress:suppression_doc: PSReadLine may be absent in CI/non-interactive shells; this import is a performance optimization, not required

try {
  $settingsTable = Import-PowerShellDataFile $Settings
}
catch {
  Write-PssaFailure "Failed to load PSSA settings from ${Settings}: $($_.Exception.Message)"
  exit 1
}

$enabledSeverities = [System.Collections.Generic.HashSet[string]]@($settingsTable.Severity)
$excludedRules = [System.Collections.Generic.HashSet[string]]@($settingsTable.ExcludeRules)
$allRules = @(Get-ScriptAnalyzerRule)
if ($allRules.Count -eq 0) {
  Write-PssaFailure 'Get-ScriptAnalyzerRule returned no rules: PSScriptAnalyzer may not be installed correctly.'
  exit 1
}
$enabledRuleNames = @($allRules | Where-Object {
    $_.RuleName -notin $excludedRules -and $_.Severity -in $enabledSeverities
  } | ForEach-Object RuleName)
if ($enabledRuleNames.Count -eq 0) {
  Write-PssaFailure "No PSSA rules enabled after filtering (severities: $($enabledSeverities -join ', '); excluded: $($excludedRules -join ', '))."
  exit 1
}

if ($Paths.Count -eq 0) {
  Write-Output '[]'
  exit 0
}

try {
  $diags = @($Paths | Invoke-ScriptAnalyzer -Settings @{
      IncludeRules = [string[]]$enabledRuleNames
      Rules        = @{}
    })
}
catch {
  Write-PssaFailure "Invoke-ScriptAnalyzer failed: $($_.Exception.Message)"
  exit 1
}

$payload = @($diags | ForEach-Object {
    [pscustomobject]@{
      ScriptPath = $_.ScriptPath
      Line       = $_.Line
      Column     = $_.Column
      Severity   = $_.Severity.ToString()
      Message    = $_.Message
    }
  })

# WHY no -AsArray: it wraps an array a second time. Passing the array as
# -InputObject is what keeps an empty list as [] and one finding as [{...}], the
# one-array shape the driver parses.
Write-Output (ConvertTo-Json -InputObject $payload -Compress)
exit 0
"""

"""The most analyzer processes one run starts, which is the measured wall-clock minimum."""
_MAX_WORKERS = 4

"""The suffix of a shell template, which the analyzer cannot read as a script."""
_TEMPLATE_SUFFIX = ".in"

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


@dataclass(frozen=True, slots=True)
class _Target:
    """One file to analyze: what the analyzer reads and what the report names."""

    analyzed: Path
    reported: Path


class PssaError(Exception):
    """The analyzer could not run, or returned a payload outside the contract."""


def tracked_paths(context: ChildContext) -> tuple[str, ...]:
    """Return every tracked PowerShell file, relative to the checkout.

    ``git ls-files`` lists tracked files only, so an ignored path is already
    absent and no exclusion repeats ``.gitignore``. A submodule's files are not
    listed either, which is why the vendored trees need no exclusion here.

    ``*.ps1.in`` is a template whose tokens are substituted before anything runs
    it, and it is still PowerShell source, so :data:`POWERSHELL_PATHSPECS` covers
    both. The syntax step selects through this function rather than its own
    pattern, so the analyzer and the parser cannot disagree about the file set.
    """
    try:
        return Tree.of(context).tracked(*POWERSHELL_PATHSPECS)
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
    # WHY a scratch directory per run: the engine is generated text, so it lives
    # only as long as this call, and the workers still name one real file each.
    with tempfile.TemporaryDirectory(prefix="nucleus-pssa-") as scratch:
        engine = _engine(Path(scratch))
        targets = _stage(Path(scratch), files)
        slices = tuple(targets[index::workers] for index in range(workers))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [
                pool.submit(_run_slice, context, settings, chunk, engine)
                for chunk in slices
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


def _engine(directory: Path) -> Path:
    """Write the engine into ``directory`` and return the script's path.

    An unwritable directory is an analyzer that cannot run, which is the failure
    the callers already report rather than a traceback they do not catch.
    """
    script = directory / _ENGINE_NAME
    try:
        script.write_text(_ENGINE_SCRIPT, encoding="utf-8")
    except OSError as error:
        raise PssaError(
            f"cannot write the analyzer engine to {script}: {error}"
        ) from error
    return script


def _stage(scratch: Path, files: Sequence[Path]) -> tuple[_Target, ...]:
    """Return one target per file, staging a template under a ``.ps1`` name.

    WHY the copy: ``Invoke-ScriptAnalyzer`` reads scripts by extension and
    answers an empty result for a ``.ps1.in`` path, so analyzing the template
    where it sits reports it clean without running a single rule. The copy holds
    the same bytes, so line and column still point at the template, and the
    report names the template rather than the copy.
    """
    targets: list[_Target] = []
    for position, path in enumerate(files):
        if not path.name.endswith(_TEMPLATE_SUFFIX):
            targets.append(_Target(analyzed=path, reported=path))
            continue
        staged = scratch / f"{position:03d}" / path.name.removesuffix(".in")
        try:
            staged.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, staged)
        except OSError as error:
            raise PssaError(f"cannot stage {path} for analysis: {error}") from error
        targets.append(_Target(analyzed=staged, reported=path))
    return tuple(targets)


def _run_slice(
    context: ChildContext, settings: Path, targets: Sequence[_Target], engine: Path
) -> tuple[Diagnostic, ...]:
    """Analyze one slice in its own ``pwsh`` process and parse its JSON array.

    ``NUCLEUS_REPO_ROOT`` reaches the engine through the run's environment,
    which is how a generated script still finds the checkout it analyzes. A
    failed worker keeps its own words: dropping its stderr would report an
    analyzer that never ran as a clean slice.
    """
    completed = stream.run(
        (
            "pwsh",
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-File",
            str(engine),
            "-Settings",
            str(settings),
            *(str(target.analyzed) for target in targets),
        ),
        display=stream.Display.LIVE,
        label="pssa",
        cwd=context.repo_root,
        env=context.environment(),
        timeout=context.remaining(),
        check=False,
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
    return _attribute(targets, _parse(completed.stdout))


def _attribute(
    targets: Sequence[_Target], findings: Sequence[Diagnostic]
) -> tuple[Diagnostic, ...]:
    """Return ``findings`` naming the file the report is about.

    A staged copy answers with its own path, so it is rewritten to the template
    it was copied from. A finding for a path the slice was not given is an
    error: attributing it to nothing would print a report a reader cannot find,
    and dropping it would lose a finding.
    """
    reported = {str(target.analyzed): str(target.reported) for target in targets}
    attributed: list[Diagnostic] = []
    for diagnostic in findings:
        path = reported.get(diagnostic.script_path)
        if path is None:
            raise PssaError(
                f"{_ENGINE_NAME} reported a finding for a path it was not "
                f"given: {diagnostic.script_path}"
            )
        attributed.append(replace(diagnostic, script_path=path))
    return tuple(attributed)


def _parse(payload: str) -> tuple[Diagnostic, ...]:
    """Return the diagnostics the engine reported, in the order it reported them.

    The engine prints one JSON array. An entry outside the documented shape is an
    error naming the payload: dropping it would report a file that does not
    analyze as clean.
    """
    document = jsonio.loads(payload, source=_ENGINE_NAME)
    if not isinstance(document, list):
        raise PssaError(f"{_ENGINE_NAME} returned no JSON array of diagnostics")
    found: list[Diagnostic] = []
    for entry in document:
        if not isinstance(entry, Mapping):
            raise PssaError(
                f"{_ENGINE_NAME} returned a diagnostic that is not an object: {entry!r}"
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
                f"{_ENGINE_NAME} returned a malformed diagnostic: {record!r}"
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
