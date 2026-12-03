# Test: 01-code-formatting Windows yamllint path.
#
# Covers two defects: absolute/backslash paths bypass .yamllint.yml ignore, and
# a yamllint failure inside Invoke-ScopedTool used to be swallowed because
# $stepFailed was assigned in a child scope.
#
# WHY direct step invocation: the full runner loads all steps and requires the
# full toolchain; this test targets only the yamllint behavior in step 01.

#Requires -Version 7.4

[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$script:passCount = 0
$script:failCount = 0

function Assert-Pass {
  param([string]$Name)
  Write-Output "PASS $Name"
  $script:passCount++
}

function Assert-Fail {
  param([string]$Name, [string]$Reason)
  Write-Output "FAIL $Name : $Reason"
  $script:failCount++
}

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '../../..')).Path
$CheckDir = Join-Path $repoRoot 'src/scripts/checks'
$FrameworkDir = Join-Path $repoRoot 'src/scripts/lib'
$RepoRoot = $repoRoot
. (Join-Path $CheckDir 'check-lib.ps1')
. (Join-Path $FrameworkDir 'deny-list.ps1')

$script:CapturedStepAction = $null
function Register-Step {
  param($Id, $Name, $Platform, $Mode, $Requires, [scriptblock]$Action)
  $null = $Id, $Name, $Platform, $Mode, $Requires
  $script:CapturedStepAction = $Action
}
function Register-StepToolManifest {
  param($Id, $Tool)
  $null = $Id, $Tool
}
. (Join-Path $CheckDir 'check-steps/01-code-formatting.ps1')
if ($null -eq $script:CapturedStepAction) {
  throw 'step 01 action was not captured'
}

function Invoke-CodeFormatting {
  param(
    [Parameter(Mandatory)][string]$WorkingRepo,
    [Parameter(Mandatory)][string[]]$Paths
  )
  $prevEap = $ErrorActionPreference
  $prevLocation = (Get-Location).Path
  $hadNucleusRoot = Test-Path Env:NUCLEUS_REPO_ROOT
  $prevNucleusRoot = if ($hadNucleusRoot) { $env:NUCLEUS_REPO_ROOT } else { $null }
  try {
    $ErrorActionPreference = 'Continue'
    $env:NUCLEUS_REPO_ROOT = $WorkingRepo
    Set-Location -LiteralPath $WorkingRepo
    $Context = [pscustomobject]@{
      HasArgs         = $true
      RepoRoot        = $WorkingRepo
      PositionalArgs  = @($Paths)
      CachedYamlFiles = @()
      PKR_FILES       = @()
      PSScriptFiles   = @()
      ScriptFiles     = @()
    }
    $out = @(& $script:CapturedStepAction $Context *>&1) | ForEach-Object { $_.ToString() }
    return @{ Output = ($out -join "`n") }
  } finally {
    Set-Location -LiteralPath $prevLocation
    if ($hadNucleusRoot) { $env:NUCLEUS_REPO_ROOT = $prevNucleusRoot } else { Remove-Item -Path Env:NUCLEUS_REPO_ROOT -ErrorAction Ignore }
    $ErrorActionPreference = $prevEap
  }
}

$tmpRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("nucleus-yamllint-step-" + [guid]::NewGuid().ToString('N'))
$null = New-Item -ItemType Directory -Path $tmpRoot -Force # check-suppress:suppression_doc: discard New-Item output

try {
  # Case 1: absolute path to an ignored bad YAML file must not trigger yamllint.
  # Regression for ignore bypass: yamllint matched ignores against the path as
  # given, so absolute paths bypassed repo-relative ignore patterns.
  $ignoredFixtureRepo = Join-Path $tmpRoot 'ignored-repo'
  $null = New-Item -ItemType Directory -Path (Join-Path $ignoredFixtureRepo 'src/users/default/hermes') -Force # check-suppress:suppression_doc: discard New-Item output
  Copy-Item (Join-Path $repoRoot '.yamllint.yml') (Join-Path $ignoredFixtureRepo '.yamllint.yml')
  $ignoredBad = Join-Path $ignoredFixtureRepo 'src/users/default/hermes/config.yml'
  # Known indentation error under .yamllint.yml extends: default.
  Set-Content -LiteralPath $ignoredBad -Value @('root:', '  child:', '   bad: 1') -NoNewline:$false
  $ignoredBadAbs = (Resolve-Path -LiteralPath $ignoredBad).Path
  $ignoredBadArg = if ($IsWindows) { $ignoredBadAbs -replace '/', '\' } else { $ignoredBadAbs }
  $r1 = Invoke-CodeFormatting -WorkingRepo $ignoredFixtureRepo -Paths @($ignoredBadArg)
  if ($r1.Output -match 'yamllint found issues|Code formatting and linting failed') {
    Assert-Fail 'ignored absolute path does not trigger yamllint failure' $r1.Output.Trim()
  } else {
    Assert-Pass 'ignored absolute path does not trigger yamllint failure'
  }

  # Case 2: a failing yamllint run must fail the step (no silent pass).
  $fixtureRepo = Join-Path $tmpRoot 'repo'
  $null = New-Item -ItemType Directory -Path (Join-Path $fixtureRepo 'src') -Force # check-suppress:suppression_doc: discard New-Item output
  Copy-Item (Join-Path $repoRoot '.yamllint.yml') (Join-Path $fixtureRepo '.yamllint.yml')
  $bad = Join-Path $fixtureRepo 'src/bad.yml'
  # Known indentation error under .yamllint.yml extends: default.
  Set-Content -LiteralPath $bad -Value @('root:', '  child:', '   bad: 1') -NoNewline:$false
  $badAbs = (Resolve-Path -LiteralPath $bad).Path
  $r2 = Invoke-CodeFormatting -WorkingRepo $fixtureRepo -Paths @($badAbs)
  if ($r2.Output -match 'Code formatting and linting failed' -and $r2.Output -match 'yamllint found issues') {
    Assert-Pass 'yamllint failure fails step (no silent pass)'
  } else {
    Assert-Fail 'yamllint failure fails step (no silent pass)' $r2.Output.Trim()
  }

  # Case 3: clean fixture passes.
  $good = Join-Path $fixtureRepo 'src/good.yml'
  Set-Content -LiteralPath $good -Value @('---', 'root:', '  child: 1') -NoNewline:$false
  $r3 = Invoke-CodeFormatting -WorkingRepo $fixtureRepo -Paths @((Resolve-Path -LiteralPath $good).Path)
  if ($r3.Output -match 'step failed') {
    Assert-Fail 'clean yaml passes step 01 yamllint path' $r3.Output.Trim()
  } else {
    Assert-Pass 'clean yaml passes step 01 yamllint path'
  }
} finally {
  Remove-Item -LiteralPath $tmpRoot -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Output "# nucleus-tally passed=$script:passCount failed=$script:failCount"
if ($script:failCount -gt 0) { exit 1 }
