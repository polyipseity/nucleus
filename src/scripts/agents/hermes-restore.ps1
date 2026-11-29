<#
.SYNOPSIS
  Restores the newest Hermes full archive unless live state is newer.

.DESCRIPTION
  The guard reads state.db in HERMES_HOME, or ~/.hermes when that variable is
  absent. --Force overrides the guard. Import always receives --force so an
  existing profile does not block the newer archive.

.EXAMPLE
  ./hermes-restore.ps1

.EXAMPLE
  ./hermes-restore.ps1 -Force
#>
[CmdletBinding()]
param(
  [switch]$Force
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$backupDir = Join-Path -Path (Join-Path -Path (Join-Path -Path $HOME -ChildPath 'data') -ChildPath 'hermes-agent') -ChildPath 'backups'
$archive = Get-ChildItem -LiteralPath $backupDir -Filter 'hermes-backup-full-*.zip' -File |
  Sort-Object -Property LastWriteTime -Descending |
  Select-Object -First 1
if ($null -eq $archive) {
  throw "hermes-restore: no full archive in $backupDir"
}

$hermesHome = if ($env:HERMES_HOME) { $env:HERMES_HOME } else { Join-Path -Path $HOME -ChildPath '.hermes' }
$stateDb = Join-Path -Path $hermesHome -ChildPath 'state.db'
if (-not $Force -and (Test-Path -LiteralPath $stateDb -PathType Leaf)) {
  $stateItem = Get-Item -LiteralPath $stateDb
  if ($stateItem.LastWriteTime -gt $archive.LastWriteTime) {
    throw "hermes-restore: refusing to import $($archive.FullName) because live state.db is newer than the archive; rerun with -Force"
  }
}

$hermes = Get-Command -Name hermes -CommandType Application | Select-Object -First 1
if ($null -eq $hermes) {
  throw 'hermes-restore: hermes is not on PATH'
}

& $hermes.Source import $archive.FullName --force
if ($LASTEXITCODE -ne 0) {
  throw "hermes-restore: import failed with exit $LASTEXITCODE"
}
