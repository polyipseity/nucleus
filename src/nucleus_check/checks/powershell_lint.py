"""Step 02: PowerShell syntax validation, then the analyzer's lint pass.

Selection, path resolution, the syntax report, and the exit code live here. The
parser stays ``pwsh``, because parsing PowerShell is PowerShell's job, but the
parser script is text this module writes into the run's temporary directory, so
the tree holds no PowerShell copy. The lint pass runs through
:mod:`nucleus.core.pssa`, which starts one ``pwsh`` process per file slice for
PSScriptAnalyzer; the split, the JSON parse, and the ordering are Python's. The
step reports each finding either phase returns.
"""

import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, process, pssa
from nucleus.core.jsonio import JSON
from nucleus_check import report
from nucleus_check.registration import StepContext

"""Public API of this module."""
__all__ = ("run",)

"""The file name the parser takes in the run's temporary directory."""
_PARSER_NAME = "parser.ps1"

"""The parser, carried as text so the tree holds no PowerShell copy.

The driver owns the file selection and the report; this parser parses each path
with the PowerShell parser and prints its errors as one JSON array. It is
written into a temporary directory for the run, so the repository holds no copy
and a wheel still carries the parser.

WHY embedded rather than shipped beside this module: a wheel carries no
``scripts`` tree, so the run materialises this text instead of depending on a
path only one of the two layouts has.

stdout is the JSON protocol: one array of ``{file, line, column, message}``
objects and nothing else. Exit codes: 0 when the parse ran, whether or not it
found errors, and 1 when it could not run.
"""
_PARSER_SCRIPT = """<#
.SYNOPSIS
  Reports the parse errors of the given PowerShell files as one JSON array.

.DESCRIPTION
  Parses each path with the PowerShell parser and prints every error it found,
  without running any of the code. The Python driver owns file selection and
  the report; this script is only the parser, because parsing PowerShell is
  PowerShell's job. One entry per error, each carrying the file, the line, the
  column, and the parser's message.

.PARAMETER Paths
  Absolute paths to parse. The driver resolves and checks them before calling.

.NOTES
  stdout is the JSON protocol, so nothing else may write there. Exit codes: 0
  when the parse ran, whether or not it found errors; 1 when it could not run.
#>

[CmdletBinding()]
param(
  [Parameter(Position = 0, ValueFromRemainingArguments = $true)]
  [string[]]$Paths = @()
)

# WHY NUCLEUS_REPO_ROOT: the driver writes this script into a temporary
# directory, so there is no src tree beside it to walk, and the checkout named
# by the run's environment is the one place the guard still lives. An unset
# variable is an error rather than a guessed path.
if (-not $env:NUCLEUS_REPO_ROOT) {
  [Console]::Error.WriteLine('powershell-syntax: error: NUCLEUS_REPO_ROOT is required to find src/nucleus_utils/shell/pwsh-guard.ps1')
  exit 1
}
. (Join-Path $env:NUCLEUS_REPO_ROOT 'src/nucleus_utils/shell/pwsh-guard.ps1')
Assert-NucleusPowerShell -Minimum '7.0'

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$diagnostics = @(
  foreach ($path in $Paths) {
    $tokens = $null
    $parseErrors = $null
    [void][System.Management.Automation.Language.Parser]::ParseFile($path, [ref]$tokens, [ref]$parseErrors)  # check-suppress:suppression_doc: ParseFile returns the AST, discarded; only the token and error refs are read
    if ($parseErrors) {
      foreach ($parseError in $parseErrors) {
        # WHY the asked-for path when the extent carries none: Extent.File is null
        # when the parser could not read the file at all, and the step has to name
        # the file it asked about either way. The message still says it was unreadable.
        $file = $parseError.Extent.File
        if (-not $file) { $file = $path }
        [pscustomobject]@{
          file    = $file
          line    = $parseError.Extent.StartLineNumber
          column  = $parseError.Extent.StartColumnNumber
          message = $parseError.Message
        }
      }
    }
  }
)

Write-Output (ConvertTo-Json -InputObject @($diagnostics) -Compress -Depth 3)
exit 0
"""

"""The analyzer settings the check reads, relative to the checkout."""
_SETTINGS = Path("scripts") / "check-PSScriptAnalyzerSettings.psd1"


@dataclass(frozen=True, slots=True)
class _Diagnostic:
    """One parse error, located in the file that carries it."""

    file: str
    line: int
    column: int
    message: str


def run(context: StepContext, paths: tuple[str, ...]) -> int:
    """Validate the PowerShell files in scope and return the check's exit code.

    A scoped run with no ``.ps1`` in scope checks nothing, which is what keeps
    the analyzer from falling back to the whole repository. ``paths`` arrives
    for symmetry with step 01; this step checks only the ``.ps1`` slice the
    context already split out of it.
    """
    if context.has_args and not context.powershell_paths:
        report.print_step_message(
            context, "0 PowerShell files in scope — syntax check not run."
        )
        return 0
    try:
        targets = (
            context.powershell_paths
            if context.has_args
            else pssa.tracked_paths(context)
        )
        resolved = pssa.resolve_paths(context, targets)
    except pssa.PssaError as error:
        report.print_step_error(context, str(error))
        return 1
    if not resolved:
        report.print_step_message(context, "No PowerShell files to check.")
        return 0
    ordered = _ordered(resolved)
    code = _check_syntax(context, ordered)
    if code != 0:
        return code
    return _lint(context, ordered)


def _ordered(resolved: tuple[Path, ...]) -> tuple[Path, ...]:
    """Return ``resolved`` sorted and deduplicated, which both children receive.

    :func:`nucleus.core.pssa.analyse` sorts and uniques its own list too, so this
    equality is belt-and-braces rather than load-bearing; keeping the two phases
    on one rule is what stops them drifting apart.
    """
    return tuple(sorted(set(resolved)))


def _check_syntax(context: StepContext, resolved: tuple[Path, ...]) -> int:
    """Parse ``resolved`` with ``pwsh``, report what it found, and return the verdict.

    The caller hands the paths over already sorted, which is what made the
    engine's report deterministic; each file's diagnostics then keep the order
    the parser reported them in. The parser script exists only for this run, in
    a temporary directory the call removes when it returns.
    """
    with tempfile.TemporaryDirectory(prefix="nucleus-syntax-") as scratch:
        parser = Path(scratch) / _PARSER_NAME
        try:
            parser.write_text(_PARSER_SCRIPT, encoding="utf-8")
        except OSError as error:
            report.print_step_error(
                context, f"cannot write the PowerShell parser to {parser}: {error}"
            )
            return 1
        completed = process.run(
            (
                "pwsh",
                "-NoLogo",
                "-NoProfile",
                "-NonInteractive",
                "-File",
                str(parser),
                *(str(path) for path in resolved),
            ),
            cwd=context.repo_root,
            env=context.environment(),
            timeout=context.remaining(),
            check=False,
            # WHY: the parser leads its own process group, so the deadline takes a
            # pwsh grandchild with it instead of waiting on the pipes it holds.
            new_session=True,
        )
    if not completed.ok:
        report.print_step_output(context, completed)
        report.print_step_error(
            context,
            "PowerShell syntax check could not run: pwsh exited with status "
            f"{completed.returncode}",
        )
        return 1
    try:
        diagnostics = _parse(completed.stdout)
    except (TypeError, ValueError) as error:
        report.print_step_error(context, str(error))
        return 1
    if diagnostics:
        for diagnostic in diagnostics:
            report.print_step_error(
                context,
                f"{diagnostic.file}:{diagnostic.line}:{diagnostic.column}: "
                f"{diagnostic.message}",
            )
        report.print_step_error(context, "PowerShell syntax check failed.")
        return 1
    report.print_step_message(
        context, f"PowerShell syntax check passed for {len(resolved)} files."
    )
    return 0


def _lint(context: StepContext, resolved: tuple[Path, ...]) -> int:
    """Run the analyzer over ``resolved`` and report every finding it returns."""
    try:
        diagnostics = pssa.analyse(
            context, resolved, settings=context.repo_root / _SETTINGS
        )
    except pssa.PssaError as error:
        report.print_step_error(context, str(error))
        return 1
    for diagnostic in diagnostics:
        report.print_step_error(context, pssa.format_diagnostic(diagnostic))
    if diagnostics:
        report.print_step_error(context, "PowerShell lint check failed.")
        return 1
    report.print_step_message(
        context, f"PowerShell analyzer pass passed for {len(resolved)} files."
    )
    return 0


def _parse(payload: str) -> tuple[_Diagnostic, ...]:
    """Return the parse errors ``pwsh`` reported, in the order it reported them.

    The parser prints one JSON array. An entry outside the documented shape is an
    error naming the payload: dropping it would report a file that does not parse
    as valid.
    """
    document = jsonio.loads(payload, source=_PARSER_NAME)
    if not isinstance(document, list):
        raise TypeError(f"{_PARSER_NAME} returned no JSON array of diagnostics")
    found: list[_Diagnostic] = []
    for entry in document:
        if not isinstance(entry, Mapping):
            raise TypeError(
                f"{_PARSER_NAME} returned a diagnostic that is not an object: {entry!r}"
            )
        # WHY the cast: narrowing the recursive ``JSON`` alias's ``Mapping``
        # member leaves its key type unresolved, so name the shape that the
        # ``isinstance`` above just proved.
        record = cast("Mapping[str, JSON]", entry)
        file = record.get("file")
        line = record.get("line")
        column = record.get("column")
        message = record.get("message")
        if (
            not isinstance(file, str)
            or not isinstance(line, int)
            or not isinstance(column, int)
            or not isinstance(message, str)
        ):
            raise TypeError(
                f"{_PARSER_NAME} returned a malformed diagnostic: {record!r}"
            )
        found.append(_Diagnostic(file=file, line=line, column=column, message=message))
    return tuple(found)
