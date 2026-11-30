function Sync-RumdlConfig {
  <#
  .SYNOPSIS
    Deploys a repository-managed rumdl.toml writable symlink.
  #>
  [CmdletBinding()]
  param(
    [Parameter(Mandatory = $true)]
    [bool]$Enabled,

    [Parameter(Mandatory = $true)]
    [string]$User,

    [Parameter(Mandatory = $true)]
    [string]$RepoRoot
  )

  $destDirPath = Join-Path $env:APPDATA 'rumdl'
  $destPath = Join-Path $destDirPath 'rumdl.toml'

  if (-not $Enabled) {
    if (Test-Path -Path $destPath -PathType Leaf) {
      Remove-Item -Path $destPath -Force
      Write-NucleusInfo -CommandName 'Sync-RumdlConfig' "removed $destPath"
    }
    return
  }

  if (-not (Test-Path -Path $destDirPath -PathType Container)) {
    New-Item -Path $destDirPath -ItemType Directory -Force > $null
  }

  $result = Deploy-UserWritableSymlink -Name 'rumdl' -User $User -ConfigName 'rumdl' -RelativePath 'rumdl.toml' -RepoRoot $RepoRoot -TargetPath $destPath
  Write-NucleusInfo -CommandName 'rumdl' ($result.Message -replace '^rumdl: ', '')
}
