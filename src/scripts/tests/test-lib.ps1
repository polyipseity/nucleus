#Requires -Version 7.4
# Test-specific framework library (PowerShell).
# Sets test-specific defaults for the suites that source it.

Set-StrictMode -Version Latest

# WHY: derived from this file so sourcing the library does not depend on a
# runner having exported the checkout first.
$RepoRoot = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $PSScriptRoot))

$script:FAIL_FAST = $true
$script:usageAction = {
  Write-Output "Usage: test.ps1 [--fail-fast|--no-fail-fast] [--quiet] [--verbose[=<ids>]] [--no-verbose] [--scoped|--full] [--only-steps=<ids>] [--list-steps]"
  Write-Output "  Run all Windows-compatible repository test suites."
  Write-Output "  --fail-fast            Exit immediately on first failure (default)."
  Write-Output "  --no-fail-fast          Accumulate all failures."
  Write-Output "  --quiet                No-op (--quiet is POSIX-only; accepted for CLI parity)."
  Write-Output "  --verbose              Stream all step output (default: headers + summaries only)."
  Write-Output "  --verbose=<ids>        Stream only the specified comma-separated step IDs."
  Write-Output "  --no-verbose           Suppress step output streaming (default)."
  Write-Output "  --scoped|--full        Select scoped or full mode (accepted for parity)."
  Write-Output "  --only-steps=<ids>     Run only steps with the given comma-separated IDs."
  Write-Output "  --list-steps           Print registered step IDs and exit."
}

function Write-Message { Write-Output "test: $args" }
function Write-WarningMessage { Write-Output "test: warning: $args" }
function Write-ErrorMessage { Write-Output "test: error: $args" }

$modulesPath = Join-Path $RepoRoot 'src\platforms\Windows\modules'
Import-Module (Join-Path $modulesPath 'Ensure-Tool.psm1') -Force
Assert-ToolAvailable -Name 'Pester' -Type 'Module'
Assert-ToolAvailable -Name 'PSScriptAnalyzer' -Type 'Module'

# Override Read-Argument for test-specific flags
function Read-Argument {
  param([string[]]$Arguments)
  $script:FAIL_FAST = $true
  $script:HAS_ARGS = $false
  $script:positionalArgs = @()
  $script:SCOPED = $false
  $script:FULL = $false
  $script:ONLINE = $false
  $script:OnlySteps = @()
  $script:VerboseIds = @()

  $i = 0
  while ($i -lt $Arguments.Count) {
    switch -Regex ($Arguments[$i]) {
      '^-h$|^--help$' {
        & $script:usageAction
        exit 0
        break
      }
      '^--fail-fast$' {
        $script:FAIL_FAST = $true
        break
      }
      '^--no-fail-fast$' {
        $script:FAIL_FAST = $false
        break
      }
      '^--quiet$' {
        # No-op: --quiet is POSIX-only.
        break
      }
      '^--scoped$' {
        $script:SCOPED = $true
        break
      }
      '^--full$' {
        $script:FULL = $true
        break
      }
      '^--verbose$' {
        $script:VerboseIds = @('*')
        break
      }
      '^--verbose=(.*)$' {
        $script:VerboseIds = @()
        $value = $Matches[1]
        if ($value) {
          $ids = $value -split ','
          foreach ($id in $ids) {
            $id = $id.Trim()
            if ($id -and $script:VerboseIds -notcontains $id) {
              $script:VerboseIds += $id
            }
          }
        }
        break
      }
      '^--no-verbose$' {
        $script:VerboseIds = @()
        break
      }
      '^--only-steps=(.*)$' {
        $script:OnlySteps = @()
        $value = $Matches[1]
        if ($value) {
          foreach ($id in $value -split ',') {
            $id = $id.Trim()
            if ($id -and $script:OnlySteps -notcontains $id) {
              $script:OnlySteps += $id
            }
          }
        }
        break
      }
      '^-.*' {
        Write-ErrorMessage "unsupported argument '$($Arguments[$i])'"
        & $script:usageAction
        exit 1
        break
      }
      default {
        Write-ErrorMessage "unexpected argument '$($Arguments[$i])'"
        & $script:usageAction
        exit 1
        break
      }
    }
    $i++
  }

  $script:HAS_ARGS = $script:positionalArgs.Count -gt 0
  if ($script:SCOPED) { $script:HAS_ARGS = $true }
  if ($script:FULL) { $script:HAS_ARGS = $false }

  # Group positional args by extension (matching POSIX Read-Argument behavior).
  $script:SH_FILES = @()
  $script:PS1_FILES = @()
  $script:PKR_FILES = @()
  $script:NIX_FILES = @()
  if ($script:HAS_ARGS) {
    foreach ($_f in $script:positionalArgs) {
      if ($_f -like '*.sh') { $script:SH_FILES += $_f }
      elseif ($_f -like '*.ps1') { $script:PS1_FILES += $_f }
      elseif ($_f -like '*.pkr.hcl') { $script:PKR_FILES += $_f }
      elseif ($_f -like '*.nix') { $script:NIX_FILES += $_f }
    }
  }

  if (Get-Command Write-BundleFreshnessNotice -ErrorAction SilentlyContinue) { # check-suppress:suppression_doc: notice helper is optional when the freshness lib is not sourced by the caller
    Write-BundleFreshnessNotice
  }
}

# Override Test-Prerequisite for test-specific tools
function Test-Prerequisite {
  Assert-ToolAvailable -Name 'Pester' -Type 'Module'
  Assert-ToolAvailable -Name 'PSScriptAnalyzer' -Type 'Module'
}
