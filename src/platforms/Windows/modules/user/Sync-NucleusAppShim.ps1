<#
.SYNOPSIS
  Deploys nucleus-* command shims to the managed PATH.

.DESCRIPTION
  Reads src/modules/completions/nucleus-apps.json and writes
  %USERPROFILE%\.local\bin\nucleus-<name>.cmd for every command that has an
  implementation in the repository. Each shim dispatches with the repo root
  resolved from %NUCLEUS_REPO_ROOT% at runtime.

  A command is owned when it has an implementation, and there are two kinds:

  - scripts\<name>.ps1 exists: the shim runs that twin with pwsh -File.
  - src\nucleus_<name>\__init__.py exists: the shim runs the managed harness
    interpreter with the same dispatch body as the Nix wrapper (src/flake.nix,
    the `utils` entry's text =). A ported command deletes its PowerShell twin,
    so its Python package is the only implementation left to detect.

  Commands with neither are skipped by file presence, not by a hand-kept list.

.PARAMETER Enabled
  Whether nucleus app shim deployment should be enforced. When false, removes
  only shims this function owns.

.PARAMETER RepoRoot
  Absolute path to the live repository root.

.NOTES
  Required preload: ManagedPaths.ps1 (Get-NucleusManagedBinDir,
  Get-NucleusHarnessPythonExe) and Format-NucleusOutput.psm1 (Write-Nucleus*),
  both dot-sourced by apply.ps1.

  Exit codes: this function does not emit exit codes; failures are reported as
  warnings.
#>

function Sync-NucleusAppShim {
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)]
    [bool]$Enabled,

    [Parameter(Mandatory)]
    [string]$RepoRoot
  )

  $label = 'nucleus-apps'
  $shimDir = Get-NucleusManagedBinDir 'local'
  $manifestPath = Join-Path -Path $RepoRoot -ChildPath 'src\modules\completions\nucleus-apps.json'
  $ownedPrefix = 'nucleus-'

  try {
    if (-not (Test-Path -LiteralPath $shimDir)) {
      New-Item -ItemType Directory -Path $shimDir -Force > $null
    }

    # Command name -> implementation kind ('script' or 'python').
    $owned = @{}
    if (Test-Path -LiteralPath $manifestPath) {
      $manifest = Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json
      foreach ($name in @($manifest.commands)) {
        if (Test-Path -LiteralPath (Join-Path -Path $RepoRoot -ChildPath "scripts\$name.ps1")) {
          $owned[$name] = 'script'
        } else {
          # WHY the underscore: a Python package name cannot carry a hyphen,
          # so a hyphenated command name maps to an underscored package dir.
          $package = 'nucleus_' + ($name -replace '-', '_')
          if (Test-Path -LiteralPath (Join-Path -Path $RepoRoot -ChildPath "src\$package\__init__.py")) {
            $owned[$name] = 'python'
          }
        }
      }
    } else {
      Write-NucleusWarning -Message "[$label] manifest not found: $manifestPath"
    }

    if (-not $Enabled) {
      foreach ($name in $owned.Keys) {
        $shimPath = Join-Path -Path $shimDir -ChildPath "$ownedPrefix$name.cmd"
        if (Test-Path -LiteralPath $shimPath) {
          Remove-Item -LiteralPath $shimPath -Force
          Write-NucleusNotice -Message "[$label] removed $shimPath"
        }
      }
      return
    }

    foreach ($name in $owned.Keys) {
      if ($owned[$name] -eq 'python') {
        $package = 'nucleus_' + ($name -replace '-', '_')
        # Same dispatch body as the Nix wrapper in src/flake.nix: the checkout's
        # src goes on sys.path because the checkout carries no
        # installed-distribution metadata for the entry-point lookup.
        $dispatch = "import sys; sys.path.insert(0, sys.argv[1]); from nucleus import Invocation; from $package import main; raise SystemExit(main(Invocation('$name', tuple(sys.argv[2:]), frozenset(), {})))"
        $pythonExe = Get-NucleusHarnessPythonExe
        $command = "`"$pythonExe`" -c `"$dispatch`" `"%NUCLEUS_REPO_ROOT%\src`" %*"
      } else {
        $command = "pwsh -NoProfile -File `"%NUCLEUS_REPO_ROOT%\scripts\$name.ps1`" %*"
      }
      $shimPath = Join-Path -Path $shimDir -ChildPath "$ownedPrefix$name.cmd"
      $content = "@echo off`r`n$command`r`n"
      $current = $null
      if (Test-Path -LiteralPath $shimPath) {
        $current = Get-Content -LiteralPath $shimPath -Raw
      }
      if ($current -ne $content) {
        Set-Content -LiteralPath $shimPath -Value $content -NoNewline -Force
        Write-NucleusNotice -Message "[$label] wrote $shimPath"
      }
    }

    # Remove stale shims this function owns for commands no longer present.
    Get-ChildItem -LiteralPath $shimDir -Filter "$ownedPrefix*.cmd" -File -ErrorAction SilentlyContinue | # check-suppress:suppression_doc: missing or unreadable shim entries must not abort stale-shim cleanup
      Where-Object {
        $_.Name -match '^nucleus-(.+)\.cmd$' -and -not ($owned.ContainsKey($Matches[1]))
      } | ForEach-Object {
        Remove-Item -LiteralPath $_.FullName -Force
        Write-NucleusNotice -Message "[$label] removed stale $($_.FullName)"
      }
  } catch {
    Write-NucleusWarning -Message "[$label] failed: $($_.Exception.Message)"
  }
}
