<#
.SYNOPSIS
    Converge the qmd GGUF models and the managed qmd directory roots.
.DESCRIPTION
    Windows has no Nix activation, so this module reads the revision-pinned
    entries in the lockfile's `qmd` section, downloads each GGUF to a temp file,
    checks it against the pinned SRI hash, and only then moves it into
    models\qmd. It also creates config\qmd and state\qmd so the QMD_CONFIG_DIR
    and INDEX_PATH values in env.dsc.yml resolve before the first qmd run.

    A model whose deployed bytes are empty or no longer match the pin is
    re-fetched. A download that is empty, missing, or hash-mismatched is a hard
    error; no partial or unverified file is ever moved into place.
.PARAMETER RepoRoot
    Repository root. apply.ps1 resolves it from $PSScriptRoot and passes it
    explicitly.
.PARAMETER Enabled
    Converge the model when true; remove the managed model copies when false.
    The config and state roots are left alone because they hold durable qmd
    collections and the index.
.OUTPUTS
    None.
.EXAMPLE
    Sync-QmdModel -RepoRoot $repoRoot -Enabled:$True

    Downloads any pinned model that is missing or does not match its hash, and
    leaves an already-correct model untouched.
.EXAMPLE
    Sync-QmdModel -RepoRoot $repoRoot -Enabled:$False

    Removes the managed model files and leaves the qmd directory itself and the
    config and state roots alone.
.NOTES
    Environment variables: %LOCALAPPDATA% supplies the nucleus USER root.
    Exit codes: 0 on success; non-zero on failure.
#>
function Sync-QmdModel {
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)]
    [string]$RepoRoot,

    [Parameter(Mandatory)]
    [bool]$Enabled
  )

  . (Join-Path -Path $PSScriptRoot -ChildPath '..\ManagedPaths.ps1')
  . (Join-Path -Path $PSScriptRoot -ChildPath '..\lib\PsGalleryPin.ps1')

  $lockfilePath = Join-Path -Path $RepoRoot -ChildPath 'src\lockfiles\lockfile.json'
  if (-not (Test-Path -LiteralPath $lockfilePath -PathType Leaf)) {
    Write-NucleusError -CommandName 'qmd' "Sync-QmdModel: lockfile not found at $lockfilePath"
    throw
  }
  $lockfile = Get-Content -LiteralPath $lockfilePath -Raw | ConvertFrom-Json -AsHashtable
  if (-not $lockfile.ContainsKey('qmd') -or @($lockfile.qmd.Keys).Count -eq 0) {
    Write-NucleusError -CommandName 'qmd' 'Sync-QmdModel: lockfile declares no qmd pins, so there is nothing to deploy'
    throw
  }

  $userRoot = Get-NucleusUserRoot
  $modelDir = Join-Path -Path $userRoot -ChildPath 'models\qmd'
  $configDir = Join-Path -Path $userRoot -ChildPath 'config\qmd'
  $stateDir = Join-Path -Path $userRoot -ChildPath 'state\qmd'

  if (-not $Enabled) {
    foreach ($modelName in @($lockfile.qmd.Keys)) {
      $modelPath = Join-Path -Path $modelDir -ChildPath $modelName
      if (Test-Path -LiteralPath $modelPath -PathType Leaf) {
        Remove-Item -LiteralPath $modelPath -Force
        Write-NucleusInfo -CommandName 'qmd' "removed $modelName"
      }
    }
    return
  }

  foreach ($dir in @($modelDir, $configDir, $stateDir)) {
    if (-not (Test-Path -LiteralPath $dir -PathType Container)) {
      New-Item -ItemType Directory -Path $dir -Force > $null
    }
  }

  foreach ($modelName in @($lockfile.qmd.Keys)) {
    $pin = $lockfile.qmd[$modelName]
    $expectedSri = $pin['hash']
    $revision = $pin['revision']
    $url = $pin['url']
    if ([string]::IsNullOrWhiteSpace($expectedSri) -or
        [string]::IsNullOrWhiteSpace($revision) -or
        [string]::IsNullOrWhiteSpace($url)) {
      Write-NucleusError -CommandName 'qmd' "Sync-QmdModel: lockfile entry '$modelName' must declare hash, revision and url"
      throw
    }

    $modelPath = Join-Path -Path $modelDir -ChildPath $modelName
    if (Test-Path -LiteralPath $modelPath -PathType Leaf) {
      $deployedSri = Get-NucleusSriHash -Path $modelPath
      if ((Get-Item -LiteralPath $modelPath).Length -gt 0 -and $deployedSri -eq $expectedSri) {
        Write-NucleusInfo -CommandName 'qmd' "$modelName already matches the pin; skipping download"
        continue
      }
      Write-NucleusInfo -CommandName 'qmd' "$modelName does not match the pin (expected $expectedSri, found $deployedSri); re-downloading"
    }

    $tempPath = Join-Path -Path ([System.IO.Path]::GetTempPath()) -ChildPath "nucleus-qmd-$modelName"
    try {
      Write-NucleusInfo -CommandName 'qmd' "downloading $modelName"
      Invoke-WebRequest -Uri $url -OutFile $tempPath
      if (-not (Test-Path -LiteralPath $tempPath -PathType Leaf)) {
        Write-NucleusError -CommandName 'qmd' "Sync-QmdModel: $modelName download produced no file"
        throw
      }
      if ((Get-Item -LiteralPath $tempPath).Length -le 0) {
        Write-NucleusError -CommandName 'qmd' "Sync-QmdModel: $modelName downloaded empty; refusing to deploy an empty model"
        throw
      }
      $downloadedSri = Get-NucleusSriHash -Path $tempPath
      if ($downloadedSri -ne $expectedSri) {
        Write-NucleusError -CommandName 'qmd' "Sync-QmdModel: $modelName downloaded to $downloadedSri but the lockfile pins $expectedSri"
        throw
      }
      Move-Item -LiteralPath $tempPath -Destination $modelPath -Force
      if ((Get-Item -LiteralPath $modelPath).Length -le 0) {
        Write-NucleusError -CommandName 'qmd' "Sync-QmdModel: deployed model empty at $modelPath; refusing to finish with an empty artifact"
        throw
      }
      Write-NucleusInfo -CommandName 'qmd' "$modelName deployed at $modelPath"
    }
    finally {
      if (Test-Path -LiteralPath $tempPath) {
        # check-suppress:suppression_doc: cleanup -- a leftover temp file must not fail a successful deployment, and a real failure is already reported by the caller's own error
        Remove-Item -LiteralPath $tempPath -Force -ErrorAction SilentlyContinue
      }
    }
  }
}
