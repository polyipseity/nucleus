"""The ``pwsh`` boundary: enumerating the analyzer's rules, then timing one rule.

PSScriptAnalyzer is a PowerShell module, so the engine text below is the part of
the benchmark that cannot be Python. Everything around its two calls is Python:
the filter the bundled settings imply, the tracked file list, the per-task
deadline, the failure rows, the aggregation, and the report. The boundary cannot
move further out because ``Invoke-ScriptAnalyzer`` has no Python equivalent, and
it cannot move further in because one measurement needs a fresh process running
one rule, which is exactly what the engine does.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, process, stream
from nucleus.core.jsonio import JSON
from pssa_rule_benchmark.aggregate import Measured

"""Public API of this module."""
__all__ = (
    "Catalog",
    "EngineError",
    "RuleInfo",
    "install",
    "measure_rule",
    "read_catalog",
)

"""The file name the engine takes in the run's scratch directory."""
_ENGINE_NAME = "pssa-benchmark.ps1"

"""The label the hidden engine child carries when it must be logged."""
_LABEL = "pssa-rule-benchmark"

"""The engine, carried as text so the skill ships no PowerShell script of its own.

The driver owns rule selection, the task matrix, the deadline, the failure rows,
and the report. This engine only enumerates the rules the installed analyzer
module ships, and times one ``Invoke-ScriptAnalyzer`` pass over one rule in this
process. ``list`` prints the versions, the settings, and every rule; ``measure``
prints one timing. stdout carries JSON and nothing else, and a failure exits 1
with its message on stderr, so the driver reads one channel per outcome.
"""
_ENGINE_TEXT = """<#
.SYNOPSIS
  Lists the installed analyzer's rules, or measures one rule over the given files.

.DESCRIPTION
  The Python driver owns rule selection, the task matrix, the deadline, the
  aggregation, and the report. This engine is only what needs the analyzer
  module itself: enumerating the rules it ships, and timing one
  Invoke-ScriptAnalyzer pass over one rule in this process.

.PARAMETER Mode
  list prints the versions, the settings, and every rule as one JSON object.
  measure times one rule over Paths and prints its result as one JSON object.

.PARAMETER Settings
  The bundled PSScriptAnalyzerSettings.psd1. list reports what it selects, and
  measure passes its Severity to the analyzer.

.PARAMETER Guard
  The shared PowerShell version guard the driver resolves from the checkout.

.PARAMETER RuleName
  The one rule measure runs. Required in measure mode only.

.PARAMETER Paths
  Files measure analyses. The driver resolves and checks them.

.NOTES
  Exit codes: 0 when the call ran, 1 when it could not.
#>

[CmdletBinding()]
param(
  [Parameter(Mandatory = $true)]
  [ValidateSet('list', 'measure')]
  [string]$Mode,

  [Parameter(Mandatory = $true)]
  [string]$Settings,

  [Parameter(Mandatory = $true)]
  [string]$Guard,

  [string]$RuleName = '',

  [Parameter(Position = 0, ValueFromRemainingArguments = $true)]
  [string[]]$Paths = @()
)

. $Guard
Assert-NucleusPowerShell -Minimum '7.0'

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Write-EngineFailure {
  param([Parameter(Mandatory)][string]$Message)
  # stdout belongs to the JSON protocol, so every failure goes to stderr.
  [Console]::Error.WriteLine("pssa-rule-benchmark: $Message")
}

try {
  Import-Module PSScriptAnalyzer -ErrorAction Stop
}
catch {
  Write-EngineFailure "cannot import PSScriptAnalyzer: $($_.Exception.Message)"
  exit 1
}

try {
  $settingsTable = Import-PowerShellDataFile -Path $Settings
}
catch {
  Write-EngineFailure "cannot read the settings at ${Settings}: $($_.Exception.Message)"
  exit 1
}

$severity = @()
if ($settingsTable.ContainsKey('Severity')) { $severity = @($settingsTable.Severity) }
$excludeRules = @()
if ($settingsTable.ContainsKey('ExcludeRules')) { $excludeRules = @($settingsTable.ExcludeRules) }

if ($Mode -eq 'list') {
  $module = Get-Module PSScriptAnalyzer
  $rules = @(Get-ScriptAnalyzerRule | ForEach-Object {
      [pscustomobject]@{ RuleName = $_.RuleName; Severity = $_.Severity.ToString() }
    })
  $catalog = [pscustomobject]@{
    PowerShellVersion = $PSVersionTable.PSVersion.ToString()
    AnalyzerVersion   = if ($module) { $module.Version.ToString() } else { 'unknown' }
    Severity          = $severity
    ExcludeRules      = $excludeRules
    Rules             = $rules
  }
  Write-Output (ConvertTo-Json -InputObject $catalog -Compress -Depth 4)
  exit 0
}

if (-not $RuleName) {
  Write-EngineFailure 'measure mode needs -RuleName'
  exit 1
}
if ($Paths.Count -eq 0) {
  Write-EngineFailure 'measure mode needs at least one path'
  exit 1
}

$analysisSettings = @{
  IncludeRules = [string[]]@($RuleName)
  Rules        = @{}
}
if ($severity.Count -gt 0) { $analysisSettings.Severity = $severity }

# WHY the stopwatch wraps the analyzer call alone: the benchmark reports what the
# rule costs, and module load and settings parsing are the same for every rule.
$stopwatch = [System.Diagnostics.Stopwatch]::StartNew()
$diagnostics = @($Paths | Invoke-ScriptAnalyzer -Settings $analysisSettings)
$stopwatch.Stop()

$result = [pscustomobject]@{
  RuleName  = $RuleName
  ElapsedMs = [math]::Round($stopwatch.Elapsed.TotalMilliseconds, 1)
  # WHY @(...).Count: one finding arrives as a scalar, whose bare .Count reports
  # nothing, so a single diagnostic used to be recorded as zero.
  DiagCount = $diagnostics.Count
  FileCount = $Paths.Count
  Timestamp = [DateTime]::UtcNow.ToString('o')
}
Write-Output (ConvertTo-Json -InputObject $result -Compress -Depth 3)
exit 0
"""


class EngineError(Exception):
    """The analyzer could not be asked, or answered outside the JSON contract."""


@dataclass(frozen=True, slots=True)
class RuleInfo:
    """One rule the analyzer module ships, with the severity it reports."""

    name: str
    severity: str


@dataclass(frozen=True, slots=True)
class Catalog:
    """The versions, the bundled settings, and every rule one listing returned."""

    powershell_version: str
    analyzer_version: str
    severities: tuple[str, ...]
    excluded_rules: tuple[str, ...]
    rules: tuple[RuleInfo, ...]

    def enabled(self) -> tuple[RuleInfo, ...]:
        """Return the rules the bundled settings select, sorted by rule name."""
        return tuple(
            sorted(
                (
                    rule
                    for rule in self.rules
                    if rule.name not in self.excluded_rules
                    and rule.severity in self.severities
                ),
                key=lambda rule: rule.name,
            )
        )


def install(directory: Path) -> Path:
    """Write the engine into ``directory`` and return the script's path.

    Raises:
        EngineError: When the directory is unwritable, which is a benchmark that
            cannot start rather than one that measures nothing.
    """
    script = directory / _ENGINE_NAME
    try:
        script.write_text(_ENGINE_TEXT, encoding="utf-8")
    except OSError as error:
        raise EngineError(f"cannot write the engine to {script}: {error}") from error
    return script


def read_catalog(
    script: Path, *, settings: Path, guard: Path, root: Path, timeout: float
) -> Catalog:
    """Ask the analyzer module which rules it ships and what the settings select.

    Raises:
        EngineError: When ``pwsh`` cannot run the engine, or its answer is
            outside the documented contract.
    """
    payload = _run(
        script,
        ("-Mode", "list", "-Settings", str(settings), "-Guard", str(guard)),
        root=root,
        timeout=timeout,
    )
    record = _object(payload, source=_ENGINE_NAME)
    return Catalog(
        powershell_version=_text(record, "PowerShellVersion", source=_ENGINE_NAME),
        analyzer_version=_text(record, "AnalyzerVersion", source=_ENGINE_NAME),
        severities=_texts(record, "Severity", source=_ENGINE_NAME),
        excluded_rules=_texts(record, "ExcludeRules", source=_ENGINE_NAME),
        rules=_rules(record),
    )


def measure_rule(
    script: Path,
    rule: RuleInfo,
    *,
    paths: Sequence[Path],
    settings: Path,
    guard: Path,
    root: Path,
    run: int,
    timeout: float,
) -> Measured:
    """Time one rule over ``paths`` in its own ``pwsh`` process.

    Raises:
        EngineError: When the process exits non-zero, outlives ``timeout``, or
            prints a payload outside the documented contract. Each of those is an
            unmeasured rule, which the caller records as such.
    """
    payload = _run(
        script,
        (
            "-Mode",
            "measure",
            "-Settings",
            str(settings),
            "-Guard",
            str(guard),
            "-RuleName",
            rule.name,
            *(str(path) for path in paths),
        ),
        root=root,
        timeout=timeout,
    )
    record = _object(payload, source=_ENGINE_NAME)
    reported = _text(record, "RuleName", source=_ENGINE_NAME)
    if reported != rule.name:
        raise EngineError(
            f"{_ENGINE_NAME} measured '{reported}' while '{rule.name}' was asked for"
        )
    return Measured(
        rule_name=rule.name,
        severity=rule.severity,
        file_count=_integer(record, "FileCount", source=_ENGINE_NAME),
        run=run,
        elapsed_ms=_number(record, "ElapsedMs", source=_ENGINE_NAME),
        diag_count=_integer(record, "DiagCount", source=_ENGINE_NAME),
        timestamp=_text(record, "Timestamp", source=_ENGINE_NAME),
    )


def _run(script: Path, arguments: Sequence[str], *, root: Path, timeout: float) -> str:
    """Run the engine with ``arguments`` and return its stdout.

    WHY the POSIX process group: ``stream.run`` starts a POSIX child in its own
    group when a timeout is set, so a deadline ends its whole tree; a Windows
    child cannot lead one, so only the direct child is ended, matching the
    PowerShell original's ``Process.Kill``.

    Raises:
        EngineError: When the child cannot start, outlives ``timeout``, exits
            non-zero, or prints nothing. A deadline or an exit status is what
            separates an unmeasured rule from a fast one, so neither becomes a
            payload the caller could read as a timing.
    """
    argv = (
        process.executable("pwsh"),
        "-NoLogo",
        "-NoProfile",
        "-NonInteractive",
        "-File",
        str(script),
        *arguments,
    )
    try:
        completed = stream.run(
            argv,
            display=stream.Display.HIDDEN,
            label=_LABEL,
            reason=stream.HiddenReason.PROTOCOL,
            cwd=root,
            timeout=timeout,
            check=False,
        )
    except TimeoutError as error:
        raise EngineError(f"timed out after {timeout:g}s") from error
    if not completed.ok:
        detail = completed.stderr.strip()
        if detail:
            raise EngineError(
                f"pwsh exited with status {completed.returncode}: {detail}"
            )
        raise EngineError(
            f"pwsh exited with status {completed.returncode} without a message"
        )
    if not completed.stdout.strip():
        raise EngineError("the engine printed no JSON payload")
    return completed.stdout


def _object(payload: str, *, source: str) -> Mapping[str, JSON]:
    """Parse ``payload`` as a JSON object, or raise naming ``source``."""
    document = jsonio.loads(payload, source=source)
    if not isinstance(document, Mapping):
        raise EngineError(f"{source} printed no JSON object")
    # WHY the cast: narrowing the recursive ``JSON`` alias's ``Mapping`` member
    # leaves its key type unresolved, so name the shape ``isinstance`` proved.
    return cast("Mapping[str, JSON]", document)


def _text(record: Mapping[str, JSON], key: str, *, source: str) -> str:
    """Return ``record[key]`` as a string, or raise naming ``source`` and ``key``."""
    value = record.get(key)
    if not isinstance(value, str):
        raise EngineError(f"{source} printed '{key}' as {value!r}, not a string")
    return value


def _integer(record: Mapping[str, JSON], key: str, *, source: str) -> int:
    """Return ``record[key]`` as an integer, or raise naming ``source``."""
    value = record.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        raise EngineError(f"{source} printed '{key}' as {value!r}, not an integer")
    return value


def _number(record: Mapping[str, JSON], key: str, *, source: str) -> float:
    """Return ``record[key]`` as a number, or raise naming ``source``."""
    value = record.get(key)
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise EngineError(f"{source} printed '{key}' as {value!r}, not a number")
    return float(value)


def _texts(record: Mapping[str, JSON], key: str, *, source: str) -> tuple[str, ...]:
    """Return ``record[key]`` as a tuple of strings, or raise naming ``source``."""
    value = record.get(key)
    if not isinstance(value, list):
        raise EngineError(f"{source} printed '{key}' as {value!r}, not an array")
    defaults = cast("Sequence[JSON]", value)
    entries: list[str] = []
    for entry in defaults:
        if not isinstance(entry, str):
            raise EngineError(
                f"{source} printed an entry of '{key}' as {entry!r}, not a string"
            )
        entries.append(entry)
    return tuple(entries)


def _rules(record: Mapping[str, JSON]) -> tuple[RuleInfo, ...]:
    """Return the ``Rules`` array as rule records, or raise naming the engine."""
    value = record.get("Rules")
    if not isinstance(value, list):
        raise EngineError(f"{_ENGINE_NAME} printed 'Rules' as {value!r}, not an array")
    rules: list[RuleInfo] = []
    for entry in cast("Sequence[JSON]", value):
        if not isinstance(entry, Mapping):
            raise EngineError(
                f"{_ENGINE_NAME} printed a rule as {entry!r}, not an object"
            )
        rule = cast("Mapping[str, JSON]", entry)
        rules.append(
            RuleInfo(
                name=_text(rule, "RuleName", source=_ENGINE_NAME),
                severity=_text(rule, "Severity", source=_ENGINE_NAME),
            )
        )
    return tuple(rules)
