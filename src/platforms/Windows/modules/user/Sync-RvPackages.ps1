. (Join-Path -Path $PSScriptRoot -ChildPath '..\ManagedPaths.ps1')

# File name is fixed by the provisioning contract; the exported function uses
# the singular noun required by PSScriptAnalyzer.
function Sync-RvPackage {
  <#
  .SYNOPSIS
    Syncs rv packages from a committed lockfile on Windows.

  .DESCRIPTION
    Windows twin of provision-rv-packages.sh. Absent manifest is a no-op.
    Present manifest without rv is a hard error. Missing lockfile generates it
    and reports that it must be committed. Present lockfile is synced with
    --locked so drift is a hard error.

  .PARAMETER Enabled
    Whether rv package provisioning is managed in this apply.

  .PARAMETER RepoRoot
    Absolute path to the nucleus repository checkout.

  .PARAMETER RvExe
    rv executable path. When empty, resolves rv on PATH.
  #>
  [CmdletBinding()]
  param(
    [Parameter(Mandatory = $true)]
    [bool]$Enabled,

    [Parameter(Mandatory = $true)]
    [string]$RepoRoot,

    [Parameter(Mandatory = $false)]
    [AllowEmptyString()]
    [string]$RvExe = ''
  )

  $label = 'rv-packages'
  if (-not $Enabled) {
    Write-NucleusNotice -CommandName $label 'disabled - skipping rv package provisioning'
    return
  }

  $projectDir = Join-Path -Path $RepoRoot -ChildPath 'src\lockfiles\rv'
  $manifest = Join-Path -Path $projectDir -ChildPath 'rproject.toml'
  if (-not (Test-Path -LiteralPath $manifest -PathType Leaf)) {
    Write-NucleusInfo -CommandName $label "no rv manifest at $manifest; skipping"
    return
  }

  $effectiveRv = $RvExe
  if ([string]::IsNullOrWhiteSpace($effectiveRv)) {
    # check-suppress:suppression_doc: rv is an optional gap-fallback tool; absence is handled by the hard error below.
    $cmd = Get-Command -Name 'rv' -ErrorAction SilentlyContinue
    if ($null -ne $cmd) { $effectiveRv = [string]$cmd.Source }
  }
  if ([string]::IsNullOrWhiteSpace($effectiveRv) -or -not (Test-Path -LiteralPath $effectiveRv -PathType Leaf)) {
    Write-NucleusError -CommandName $label "rv binary not found: $effectiveRv"
    throw "rv binary not found: $effectiveRv"
  }

  $lockfile = Join-Path -Path $projectDir -ChildPath 'rv.lock'
  $userRoot = [string](Get-NucleusUserRoot)
  if ([string]::IsNullOrWhiteSpace($env:RV_LIBRARY_DIR)) {
    $env:RV_LIBRARY_DIR = Join-Path -Path $userRoot -ChildPath 'rv\library'
  }
  New-Item -ItemType Directory -Path $env:RV_LIBRARY_DIR -Force > $null

  Push-Location -LiteralPath $projectDir
  try {
    $global:LASTEXITCODE = 0
    if (-not (Test-Path -LiteralPath $lockfile -PathType Leaf)) {
      & $effectiveRv sync
      if ($LASTEXITCODE -ne 0) {
        Write-NucleusError -CommandName $label "rv sync exited $LASTEXITCODE"
        throw "rv sync exited $LASTEXITCODE"
      }
      Write-NucleusNotice -CommandName $label "generated $lockfile; commit it"
    }
    else {
      & $effectiveRv sync --locked
      if ($LASTEXITCODE -ne 0) {
        Write-NucleusError -CommandName $label "rv sync --locked exited $LASTEXITCODE"
        throw "rv sync --locked exited $LASTEXITCODE"
      }
    }
  }
  finally {
    Pop-Location
  }

  if (-not (Test-Path -LiteralPath $lockfile -PathType Leaf)) {
    Write-NucleusError -CommandName $label "rv sync completed but rv.lock is still missing: $lockfile"
    throw "rv sync completed but rv.lock is still missing: $lockfile"
  }
  if ((Get-Item -LiteralPath $lockfile).Length -eq 0) {
    Write-NucleusError -CommandName $label "rv.lock is empty: $lockfile"
    throw "rv.lock is empty: $lockfile"
  }
  Write-NucleusInfo -CommandName $label "synced rv packages for $projectDir"
}
