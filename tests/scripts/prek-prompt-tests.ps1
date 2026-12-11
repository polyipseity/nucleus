#Requires -Version 7.4
# Unit tests for Invoke-PrekHookInstallIfNeeded in src/scripts/shell/profile.ps1.in.
# Focus: the prompt wrapper calls it on every prompt, so a directory it has
# already resolved must not cost a child process again. The directory memo, the
# once-per-repository install, and the once-per-directory probe are the three
# observable properties, and each case pins one of them.

[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$script:passCount = 0
$script:failCount = 0

function Assert-Pass([string]$Name) {
  Write-Output "PASS $Name"
  $script:passCount++
}

function Assert-Fail([string]$Name, [string]$Reason) {
  Write-Output "FAIL $Name : $Reason"
  $script:failCount++
}

function Assert-Count([string]$Name, [int]$Actual, [int]$Expected) {
  if ($Actual -eq $Expected) {
    Assert-Pass $Name
  } else {
    Assert-Fail $Name "expected $Expected, got $Actual"
  }
}

$repoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$profilePath = Join-Path $repoRoot 'src/scripts/shell/profile.ps1.in'

$tokens = $null
$errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($profilePath, [ref]$tokens, [ref]$errors)
if ($errors.Count -gt 0) {
  throw ($errors | ForEach-Object Message | Join-String -Separator '; ')
}
$fn = $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Invoke-PrekHookInstallIfNeeded' }, $true) | Select-Object -First 1
if (-not $fn) { throw 'Invoke-PrekHookInstallIfNeeded not found in profile.ps1.in' }
. ([scriptblock]::Create($fn.Extent.Text))

# Stand-ins for the two children the function spawns. Functions rather than
# files so the suite needs no executable on any host; the counter is what the
# cases read, and prek must leave LASTEXITCODE clean because the function treats
# a non-zero value as an install failure.
function global:git {
  $script:gitCalls++
  return $script:FakeRepo
}
function global:prek {
  $script:prekCalls++
  $global:LASTEXITCODE = 0
}

$scratch = Join-Path ([System.IO.Path]::GetTempPath()) ('nucleus-prek-prompt-' + [System.Guid]::NewGuid().ToString('N'))
$repoWithConfig = Join-Path $scratch 'with-config'
$repoWithoutConfig = Join-Path $scratch 'without-config'
$firstDir = Join-Path $scratch 'first'
$secondDir = Join-Path $scratch 'second'
foreach ($directory in @($repoWithConfig, $repoWithoutConfig, $firstDir, $secondDir)) {
  New-Item -ItemType Directory -Path $directory -Force > $null
}
New-Item -ItemType File -Path (Join-Path $repoWithConfig 'prek.toml') -Force > $null

# State the profile keeps at script scope, reset per case. FakeRepo answers the
# repo-membership probe as the profile's git child would.
function Initialize-PrekCase([string]$Repo) {
  $script:gitCalls = 0
  $script:prekCalls = 0
  $script:FakeRepo = $Repo
  $script:__nucleusPrekCheckedDirs = @{}
  $script:__nucleusPrekCheckedRepos = @{}
  $script:__nucleusPrekInstallInProgress = $false
}

$originalLocation = Get-Location
try {
  # 1. Two prompts in one directory: the second one spawns nothing at all. This
  #    is the regression the directory memo exists for.
  Initialize-PrekCase $repoWithConfig
  Set-Location $firstDir
  Invoke-PrekHookInstallIfNeeded
  Invoke-PrekHookInstallIfNeeded
  Assert-Count -Name 'same directory twice probes git once' -Actual $script:gitCalls -Expected 1
  Assert-Count -Name 'same directory twice installs once' -Actual $script:prekCalls -Expected 1

  # 2. A second directory of the same repository pays one probe, and the
  #    repository-scoped memo keeps `prek install` to one run.
  Invoke-PrekHookInstallIfNeeded
  Set-Location $secondDir
  Invoke-PrekHookInstallIfNeeded
  Assert-Count -Name 'a second directory probes git again' -Actual $script:gitCalls -Expected 2
  Assert-Count -Name 'a second directory does not reinstall' -Actual $script:prekCalls -Expected 1

  # 3. A repository that opted out via a missing prek.toml is probed once and
  #    never installed.
  Initialize-PrekCase $repoWithoutConfig
  Set-Location $firstDir
  Invoke-PrekHookInstallIfNeeded
  Invoke-PrekHookInstallIfNeeded
  Assert-Count -Name 'a repository without prek.toml probes git once' -Actual $script:gitCalls -Expected 1
  Assert-Count -Name 'a repository without prek.toml never installs' -Actual $script:prekCalls -Expected 0

  # 4. An absent git short-circuits before the probe, and the answer is still
  #    memoised for the directory.
  Initialize-PrekCase $repoWithConfig
  Remove-Item -Path 'function:git' -Force
  Set-Location $firstDir
  Invoke-PrekHookInstallIfNeeded
  Invoke-PrekHookInstallIfNeeded
  Assert-Count -Name 'an absent git never probes' -Actual $script:gitCalls -Expected 0
  Assert-Count -Name 'an absent git never installs' -Actual $script:prekCalls -Expected 0
}
finally {
  Set-Location $originalLocation
  Remove-Item -Path 'function:prek' -Force -ErrorAction SilentlyContinue # check-suppress:suppression_doc: the case may have removed it already
  Remove-Item -Path 'function:git' -Force -ErrorAction SilentlyContinue # check-suppress:suppression_doc: the case may have removed it already
  Remove-Item -Path $scratch -Recurse -Force -ErrorAction SilentlyContinue # check-suppress:suppression_doc: temp tree; a leftover is harmless
}

Write-Output ''
Write-Output "prek-prompt: $script:passCount passed, $script:failCount failed"
if ($script:failCount -gt 0) { exit 1 }
