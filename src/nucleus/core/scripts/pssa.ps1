<#
.SYNOPSIS
  Analyzes the given PowerShell files with PSScriptAnalyzer and prints one JSON
  array of diagnostics.

.DESCRIPTION
  The Python driver owns file selection, the process fan-out, the ordering, and
  the report. This script is the analyzer itself: it loads the settings file,
  narrows the rule set to the enabled severities, and runs
  Invoke-ScriptAnalyzer over one slice of paths in its own process. One process
  per slice is what keeps each worker's per-rule Get-Command resolution from
  sharing static rule state with another slice; the driver decides the split.

.PARAMETER Settings
  PSScriptAnalyzerSettings .psd1 controlling enabled rules and severities.

.PARAMETER Paths
  Paths to analyze. The driver resolves and checks them before calling.

.EXAMPLE
  pwsh -File pssa.ps1 -Settings scripts/check-PSScriptAnalyzerSettings.psd1 src/hosts/Windows/apply.ps1

.NOTES
  stdout is the JSON protocol: one array of
  {ScriptPath, Line, Column, Severity, Message} objects and nothing else.
  Exit codes: 0 when the analysis ran, 1 when it could not run.
#>

[CmdletBinding()]
param(
  [Parameter(Mandatory = $true)]
  [string]$Settings,
  # WHY ValueFromRemainingArguments: the driver passes one slice as several
  # paths after -Settings, and a plain [string[]] at position 0 would bind the
  # first path and reject the rest.
  [Parameter(Position = 0, ValueFromRemainingArguments = $true)]
  [string[]]$Paths = @()
)

# WHY the checkout first: this script ships beside the Python package, which
# itself ships inside the same src tree, so the relative path below holds for a
# checkout, an editable install, and the store snapshot. A wheel carries no
# scripts/lib beside the package, so the driver's NUCLEUS_REPO_ROOT is what
# still finds the guard when the installed command runs against a checkout.
$guard = if ($env:NUCLEUS_REPO_ROOT) {
  Join-Path $env:NUCLEUS_REPO_ROOT 'src/scripts/lib/pwsh-guard.ps1'
}
else {
  Join-Path $PSScriptRoot '../../../scripts/lib/pwsh-guard.ps1'
}
. $guard
Assert-NucleusPowerShell -Minimum '7.0'

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Write-PssaFailure {
  param([Parameter(Mandatory)][string]$Message)
  # stdout belongs to the JSON protocol, so every failure goes to stderr.
  [Console]::Error.WriteLine("pssa: error: $Message")
}

if (-not (Get-Module -ListAvailable -Name PSScriptAnalyzer)) {
  Write-PssaFailure 'PSScriptAnalyzer module is required for lint phase. Install with: Install-Module PSScriptAnalyzer -Scope CurrentUser'
  exit 1
}

try {
  Import-Module PSScriptAnalyzer -ErrorAction Stop
}
catch {
  Write-PssaFailure "cannot import PSScriptAnalyzer: $($_.Exception.Message)"
  exit 1
}

# Pre-import PSReadLine to cut the implicit Get-Command overhead PSSA pays per rule.
Import-Module PSReadLine -ErrorAction SilentlyContinue  # check-suppress:suppression_doc: PSReadLine may be absent in CI/non-interactive shells; this import is a performance optimization, not required

try {
  $settingsTable = Import-PowerShellDataFile $Settings
}
catch {
  Write-PssaFailure "Failed to load PSSA settings from ${Settings}: $($_.Exception.Message)"
  exit 1
}

$enabledSeverities = [System.Collections.Generic.HashSet[string]]@($settingsTable.Severity)
$excludedRules = [System.Collections.Generic.HashSet[string]]@($settingsTable.ExcludeRules)
$allRules = @(Get-ScriptAnalyzerRule)
if ($allRules.Count -eq 0) {
  Write-PssaFailure 'Get-ScriptAnalyzerRule returned no rules: PSScriptAnalyzer may not be installed correctly.'
  exit 1
}
$enabledRuleNames = @($allRules | Where-Object {
    $_.RuleName -notin $excludedRules -and $_.Severity -in $enabledSeverities
  } | ForEach-Object RuleName)
if ($enabledRuleNames.Count -eq 0) {
  Write-PssaFailure "No PSSA rules enabled after filtering (severities: $($enabledSeverities -join ', '); excluded: $($excludedRules -join ', '))."
  exit 1
}

if ($Paths.Count -eq 0) {
  Write-Output '[]'
  exit 0
}

try {
  $diags = @($Paths | Invoke-ScriptAnalyzer -Settings @{
      IncludeRules = [string[]]$enabledRuleNames
      Rules        = @{}
    })
}
catch {
  Write-PssaFailure "Invoke-ScriptAnalyzer failed: $($_.Exception.Message)"
  exit 1
}

$payload = @($diags | ForEach-Object {
    [pscustomobject]@{
      ScriptPath = $_.ScriptPath
      Line       = $_.Line
      Column     = $_.Column
      Severity   = $_.Severity.ToString()
      Message    = $_.Message
    }
  })

# WHY no -AsArray: it wraps an array a second time. Passing the array as
# -InputObject is what keeps an empty list as [] and one finding as [{...}], the
# one-array shape the driver parses.
Write-Output (ConvertTo-Json -InputObject $payload -Compress)
exit 0
