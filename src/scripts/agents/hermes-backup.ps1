<#
.SYNOPSIS
  Runs a full or quick Hermes backup.

.DESCRIPTION
  Full archives go under data/hermes-agent/backups with a generated name and
  upstream retention of three. Quick backups stay in HERMES_HOME/state-snapshots
  with upstream retention and receive no output path or retention flag.

.EXAMPLE
  ./hermes-backup.ps1 -Mode full
#>
[CmdletBinding()]
param(
  [Parameter(Mandatory)]
  [ValidateSet('full', 'quick')]
  [string]$Mode
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$hermes = Get-Command -Name hermes -CommandType Application | Select-Object -First 1
if ($null -eq $hermes) {
  throw 'hermes-backup: hermes is not on PATH'
}

if ($Mode -eq 'quick') {
  & $hermes.Source backup --quick
  if ($LASTEXITCODE -ne 0) {
    throw "hermes-backup: quick backup failed with exit $LASTEXITCODE"
  }
  return
}

$backupDir = Join-Path -Path (Join-Path -Path (Join-Path -Path $HOME -ChildPath 'data') -ChildPath 'hermes-agent') -ChildPath 'backups'
if (-not (Test-Path -LiteralPath $backupDir -PathType Container)) {
  New-Item -ItemType Directory -Path $backupDir -Force > $null
}
$archive = Join-Path -Path $backupDir -ChildPath ("hermes-backup-full-{0}.zip" -f (Get-Date -Format 'yyyyMMdd-HHmmss'))

& $hermes.Source backup -o $archive -k 3
if ($LASTEXITCODE -ne 0) {
  throw "hermes-backup: full backup failed with exit $LASTEXITCODE"
}
