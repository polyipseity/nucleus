<#
.SYNOPSIS
  Load and validate the user registry from src/users/ domain JSON files.

.DESCRIPTION
  Assembles per-user configuration by deep-merging src/users/default/ with
  src/users/<username>/ domain files, then resolving host-keyed fields for
  Windows. The assembly is nucleus.core.users, so this module only runs it and
  reads back the document it prints.

.PARAMETER RepoRoot
  Absolute path to the nucleus repository root.

.OUTPUTS
  Returns a hashtable with keys: 'users' (array of user objects) and
  'primaryUser' (the user with isPrimary=true, or $null if none).

.NOTES
  Environment variables: (none)
  Exit codes: 0 on success; 1 on failure
#>
[CmdletBinding()]
param(
  [Parameter(Mandatory)]
  [string]$RepoRoot
)

$ErrorActionPreference = 'Stop'

# WHY this module's own checkout, not -RepoRoot: the root names the tree whose
# src/users is assembled, and only a checkout carrying this module also carries
# the code that assembles it.
$srcDir = (Resolve-Path -Path (Join-Path -Path $PSScriptRoot -ChildPath '..\..\..')).Path
$handoverPath = Join-Path -Path (Join-Path -Path $srcDir -ChildPath 'scripts\lib') -ChildPath 'python-handover.ps1'
if (-not (Test-Path -LiteralPath $handoverPath -PathType Leaf)) {
  throw "Load-UserRegistry: error: interpreter helper not found at $handoverPath"
}
. $handoverPath

# WHY not Invoke-NucleusPythonHandover: it exits the process, and this module is
# dot-sourced into a running apply that still has every later step to run.
$python = Find-NucleusPythonInterpreter
if ($null -eq $python) {
  throw 'Load-UserRegistry: error: needs Python 3.14 or newer on PATH'
}

$code = @(
  'import sys'
  'sys.path.insert(0, sys.argv[1])'
  'from nucleus_windows.user_registry import main'
  'raise SystemExit(main(tuple(sys.argv[2:])))'
) -join "`n"

$printed = & $python -c $code $srcDir --repo-root $RepoRoot
if ($LASTEXITCODE -ne 0) {
  # WHY not the message again: the module already reported it on stderr, and a
  # second copy under a different label would read as two failures.
  throw "Load-UserRegistry: error: user registry assembly failed (exit $LASTEXITCODE)"
}

return ($printed -join "`n") | ConvertFrom-Json -AsHashtable
