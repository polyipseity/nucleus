<#
.SYNOPSIS
  Parse-validates and lints repository PowerShell files.

.DESCRIPTION
  Validates .ps1 syntax with the built-in parser and lints with
  PSScriptAnalyzer. Neither phase executes the scripts.

.PARAMETER Settings
  PSScriptAnalyzerSettings .psd1 controlling enabled rules and severities.
  Defaults to check-PSScriptAnalyzerSettings.psd1, which excludes the slow
  aliases, cmdlet-correctness and ShouldProcess rules plus the auto-fixable
  PSUseBOMForUnicodeEncodedFile. Pass test settings for full coverage:
  -Settings scripts/test-PSScriptAnalyzerSettings.psd1

.PARAMETER OnlyStep
  Run only the named step, `PSSA` (lint; test step 2 leans on it for the
  full-rule pass) or `Syntax` (parser validation). Omit to run both.
  An unknown name is an error.

.PARAMETER Scoped
  With no paths given, skip Git discovery and report nothing to check. Used by
  check.sh/check.ps1 in scoped mode to skip whole-repo discovery.

.PARAMETER PssaWorker
  Internal: run only the lint phase over the given paths and print the
  diagnostics as one JSON array on stdout. The parent process fans the lint
  out over child processes of itself, one slice of files each; not meant to
  be invoked by hand.

.PARAMETER Paths
  Paths to check. Omitted, every tracked *.ps1 file is checked.

.EXAMPLE
  nix run ./src#check-pwsh

.EXAMPLE
  nix run ./src#check-pwsh -- -OnlyStep Syntax

.EXAMPLE
  nix run ./src#check-pwsh -- -OnlyStep PSSA -Settings scripts/test-PSScriptAnalyzerSettings.psd1

.EXAMPLE
  nix run ./src#check-pwsh -- -Settings scripts/check-PSScriptAnalyzerSettings.psd1 src/hosts/Windows/apply.ps1

.NOTES
  Environment variables: NUCLEUS_CHECK_PATHS.
  Exit codes: 0 on success; non-zero on failure.
#>

[CmdletBinding()]
param(
  [string]$Settings = '',
  [string[]]$OnlyStep = @(),
  [switch]$Scoped,
  # Internal fan-out worker: the parent spawns children of this script with
  # this switch so the lint phase runs one file slice per process.
  [switch]$PssaWorker,
  # ValueFromRemainingArguments is required: without it a [string[]] at
  # Position 0 binds the first path and rejects the second, so
  # `check.ps1 pwsh a.ps1 b.ps1` fails on b.ps1. Callers pass whole sets.
  [Parameter(Position = 0, ValueFromRemainingArguments = $true)]
  [string[]]$Paths = @($env:NUCLEUS_CHECK_PATHS -split ';' | Where-Object { $_ })
)

. (Join-Path $PSScriptRoot '..\lib\pwsh-guard.ps1')
Assert-NucleusPowerShell -Minimum '7.0'

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$RepoRoot = if ($env:NUCLEUS_REPO_ROOT) { $env:NUCLEUS_REPO_ROOT } else { (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path }

if (-not $Settings) { $Settings = Join-Path $RepoRoot 'scripts\check-PSScriptAnalyzerSettings.psd1' }

$modulePath = Join-Path $RepoRoot 'src\platforms\Windows\modules\Format-NucleusOutput.psm1'
Import-Module $modulePath -Force

if (-not $Paths -or $Paths.Count -eq 0) {
  if ($Scoped) {
    Write-NucleusInfo -CommandName check-pwsh 'No PowerShell files to check (scoped mode).'
    exit 0
  }
  $Paths = @(git -C $RepoRoot ls-files '*.ps1' ':(exclude)vendor/')
}

if (-not $Paths -or $Paths.Count -eq 0) {
  Write-NucleusInfo -CommandName check-pwsh 'No PowerShell files to check.'
  exit 0
}

# A caller may pass repo-relative or absolute paths. The check runner starts the
# step from an unrelated working directory, so resolving against the caller's
# working directory silently missed every repo-relative path.
$resolvedPaths = @($Paths | ForEach-Object {
  if ([System.IO.Path]::IsPathRooted($_)) { $_ } else { Join-Path $RepoRoot $_ }
})
$missingPaths = @($resolvedPaths | Where-Object { -not (Test-Path -LiteralPath $_) })
if ($missingPaths.Count -gt 0) {
  Write-NucleusError -CommandName check-pwsh ("path not found: {0}" -f ($missingPaths -join ', '))
  exit 1
}

$knownStepNames = [System.Collections.Generic.HashSet[string]]::new(
  [System.StringComparer]::OrdinalIgnoreCase
)
$null = $knownStepNames.Add('PSSA')  # check-suppress:suppression_doc: Add returns collection count, discarded
$null = $knownStepNames.Add('Syntax')  # check-suppress:suppression_doc: Add returns collection count, discarded
$unknownNames = @($OnlyStep | Where-Object { $_ -notin $knownStepNames })
if ($unknownNames.Count -gt 0) {
  throw "Unknown -OnlyStep value(s): $($unknownNames -join ', '). Valid values: $($knownStepNames -join ', ')"
}

$onlyStepSet = [System.Collections.Generic.HashSet[string]]::new(
  [System.StringComparer]::OrdinalIgnoreCase
)
foreach ($t in $OnlyStep) {
    $null = $onlyStepSet.Add($t) }  # check-suppress:suppression_doc: Add returns bool, discarded

$profileEnabled = $env:NUCLEUS_CHECK_PWSH_PROFILE -eq '1'

function Write-CheckPwshProfile {
  param([Parameter(Mandatory)][string]$Message)
  # Profile lines go to stderr so worker stdout remains the JSON protocol.
  [Console]::Error.WriteLine("check-pwsh: profile: $Message")
}

# Syntax validation.
$runSyntax = $onlyStepSet.Count -eq 0 -or $onlyStepSet.Contains('Syntax')
if ($runSyntax) {
  $syntaxSw = $null
  if ($profileEnabled) { $syntaxSw = [System.Diagnostics.Stopwatch]::StartNew() }
  $parseErrors = @($resolvedPaths | Sort-Object -Unique | ForEach-Object -Parallel {
    $path = $_
    $tokens = $null
    $errors = $null
    [void][System.Management.Automation.Language.Parser]::ParseFile($path, [ref]$tokens, [ref]$errors)  # check-suppress:suppression_doc: ParseFile returns AST, discarded; only token/error refs needed

    if ($errors) {
      $errors
    }
  } -ThrottleLimit ([System.Environment]::ProcessorCount) | Where-Object { $_ -ne $null })

  if ($profileEnabled) {
    Write-CheckPwshProfile ("phase=syntax files={0} errors={1} total_ms={2}" -f $resolvedPaths.Count, $parseErrors.Count, $syntaxSw.ElapsedMilliseconds)
  }

  if ($parseErrors.Count -gt 0) {
    # WHY: Write-NucleusError → Write-Error is terminating under the script-wide
    # $ErrorActionPreference = 'Stop'; scope Continue so every diagnostic renders
    # before the exit-1 summary (the problems matcher consumes all of them).
    $ErrorActionPreference = 'Continue'
    foreach ($parseError in $parseErrors) {
      Write-NucleusError -CommandName check-pwsh ('{0}:{1}:{2}: {3}' -f $parseError.Extent.File, $parseError.Extent.StartLineNumber, $parseError.Extent.StartColumnNumber, $parseError.Message)
    }
    $ErrorActionPreference = 'Stop'
    Write-NucleusError -CommandName check-pwsh 'PowerShell syntax check failed.'
    exit 1
  }

  Write-NucleusInfo -CommandName check-pwsh ("PowerShell syntax check passed for {0} files." -f $resolvedPaths.Count)
}

# PSScriptAnalyzer lint.
$runPssa = $onlyStepSet.Count -eq 0 -or $onlyStepSet.Contains('PSSA')
if ($runPssa) {
  if (-not (Get-Module -ListAvailable -Name PSScriptAnalyzer)) {
    throw 'PSScriptAnalyzer module is required for lint phase. Install with: Install-Module PSScriptAnalyzer -Scope CurrentUser'
  }

  $pssaSw = $null
  if ($profileEnabled) { $pssaSw = [System.Diagnostics.Stopwatch]::StartNew() }

  # $env:PSModulePath stays as the running pwsh provides it, which already
  # carries every module directory the enabled rules need.

    Import-Module PSScriptAnalyzer
    # Pre-import PSReadLine to cut the implicit Get-Command overhead PSSA pays per rule.
    Import-Module PSReadLine -ErrorAction SilentlyContinue  # check-suppress:suppression_doc: PSReadLine may be absent in CI/non-interactive shells; this import is a performance optimization, not required

    $settingsFile = $Settings

    $files = @($resolvedPaths | Sort-Object -Unique)

    $settingsTable = try { Import-PowerShellDataFile $settingsFile } catch {
      throw "Failed to load PSSA settings from ${settingsFile}: $($_.Exception.Message)"
    }
    $enabledSeverities = [System.Collections.Generic.HashSet[string]]@($settingsTable.Severity)
    $excludedRules = [System.Collections.Generic.HashSet[string]]@($settingsTable.ExcludeRules)
    $allRules = @(Get-ScriptAnalyzerRule)
    if ($allRules.Count -eq 0) {
      throw 'Get-ScriptAnalyzerRule returned no rules: PSScriptAnalyzer may not be installed correctly.'
    }
    $enabledRuleNames = @($allRules | Where-Object {
        $_.RuleName -notin $excludedRules -and $_.Severity -in $enabledSeverities
    } | ForEach-Object RuleName)
    if ($enabledRuleNames.Count -eq 0) {
      throw "No PSSA rules enabled after filtering (severities: $($enabledSeverities -join ', '); excluded: $($excludedRules -join ', '))."
    }

    $setupMs = if ($profileEnabled) { $pssaSw.ElapsedMilliseconds } else { 0 }

    # WHY child processes rather than threads: the phase's cost is
    # PSScriptAnalyzer resolving each distinct command name through
    # Get-Command once per process (907 names, 109 s measured here on the
    # positional-parameter rule alone), and threads inside one process share
    # its unlocked static rule state while reaching only 1.8x on that
    # workload. WHY four workers at most: the resolution is syscall-bound,
    # so on the full 240-file list the wall bottoms out at four workers
    # (79 s, against 91 s at six and ten, 119 s with no fan-out), because
    # each extra worker re-resolves the shared command names against the same
    # module paths. The 8-file floor keeps small scoped runs on the
    # single-process path they already use.
    $maxWorkers = [int][Math]::Min(
      [Math]::Min([System.Environment]::ProcessorCount, 4),
      [Math]::Ceiling($files.Count / 8.0)
    )

    if ($PssaWorker -or $maxWorkers -le 1) {
      $analysisSw = $null
      if ($profileEnabled) { $analysisSw = [System.Diagnostics.Stopwatch]::StartNew() }
      $diags = $files | Invoke-ScriptAnalyzer -Settings @{
        IncludeRules = [string[]]$enabledRuleNames
        Rules = @{}
      }
      $analysisMs = if ($profileEnabled) { $analysisSw.ElapsedMilliseconds } else { 0 }
      if ($profileEnabled) {
        $mode = if ($PssaWorker) { 'worker' } else { 'single' }
        Write-CheckPwshProfile ("phase=pssa mode={0} files={1} rules={2} setup_ms={3} analysis_ms={4} total_ms={5}" -f $mode, $files.Count, $enabledRuleNames.Count, $setupMs, $analysisMs, $pssaSw.ElapsedMilliseconds)
      }
    } else {
      $fanoutSw = $null
      if ($profileEnabled) { $fanoutSw = [System.Diagnostics.Stopwatch]::StartNew() }
      # Round-robin slices of the sorted file list to balance analysis cost across
      # workers while keeping the same findings/rules/settings/pass-fail. Diagnostics
      # are merged and sorted for deterministic output.
      $sliceLists = [System.Collections.Generic.List[System.Collections.Generic.List[string]]]::new()
      $workerCount = [int][Math]::Min($maxWorkers, $files.Count)
      for ($w = 0; $w -lt $workerCount; $w++) {
        $sliceLists.Add([System.Collections.Generic.List[string]]::new())
      }
      for ($i = 0; $i -lt $files.Count; $i++) {
        $sliceLists[$i % $workerCount].Add($files[$i])
      }
      $slices = [System.Collections.Generic.List[string[]]]::new()
      foreach ($list in $sliceLists) {
        $slices.Add([string[]]@($list))
      }
      $sliceSize = [int][Math]::Ceiling($files.Count / [Math]::Max($workerCount, 1))

      $childPwsh = Join-Path -Path $PSHOME -ChildPath $(if ($IsWindows) { 'pwsh.exe' } else { 'pwsh' })
      $scriptPath = (Resolve-Path -Path $PSCommandPath).Path
      $settingsPath = (Resolve-Path -Path $settingsFile).Path

      # WHY a parameterized scriptblock instead of a function: Start-ThreadJob
      # runs this body in a fresh runspace that does not inherit the script
      # scope, so every value it needs arrives as an argument.
      $invokePssaWorker = {
        param(
          [Parameter(Mandatory)][string]$PwshPath,
          [Parameter(Mandatory)][string]$ScriptPathValue,
          [Parameter(Mandatory)][string]$SettingsPathValue,
          [Parameter(Mandatory)][string[]]$SlicePaths
        )

        $psi = [System.Diagnostics.ProcessStartInfo]::new()
        $psi.FileName = $PwshPath
        $psi.UseShellExecute = $false
        # Both streams redirect together: capturing one while dropping the
        # other is prohibited (log capture pair policy), and the parent
        # forwards the captured stderr verbatim so a failing worker's own
        # message is never buffered away.
        $psi.RedirectStandardOutput = $true
        $psi.RedirectStandardError = $true
        foreach ($argument in @('-NoLogo', '-NoProfile', '-NonInteractive', '-File', $ScriptPathValue, '-OnlyStep', 'PSSA', '-Settings', $SettingsPathValue, '-PssaWorker')) {
          $psi.ArgumentList.Add($argument)
        }
        foreach ($path in $SlicePaths) {
          $psi.ArgumentList.Add($path)
        }

        $process = [System.Diagnostics.Process]::Start($psi)
        # WHY async: the pipes have bounded buffers, so waiting for exit
        # before draining them would deadlock a child that fills a pipe.
        $stdout = $process.StandardOutput.ReadToEndAsync()
        $stderr = $process.StandardError.ReadToEndAsync()
        $process.WaitForExit()

        return [pscustomobject]@{
          ExitCode = $process.ExitCode
          Output   = $stdout.Result
          Errors   = $stderr.Result
        }
      }

      $jobs = @(
        foreach ($slice in $slices) {
          Start-ThreadJob -ScriptBlock $invokePssaWorker -ArgumentList $childPwsh, $scriptPath, $settingsPath, $slice -ThrottleLimit $maxWorkers
        }
      )

      # Collect diagnostics from all workers, then sort for deterministic output.
      $workerDiags = [System.Collections.Generic.List[object]]::new()
      foreach ($job in $jobs) {
        $outcome = $job | Wait-Job | Receive-Job
        if (-not $outcome) {
          throw 'PowerShell lint worker produced no result.'
        }
        if (-not [string]::IsNullOrEmpty($outcome.Errors)) {
          # Passthrough: the worker's own text, unformatted and unfiltered.
          [Console]::Error.Write($outcome.Errors)
        }
        if ($outcome.ExitCode -ne 0) {
          throw "PowerShell lint worker process failed with exit code $($outcome.ExitCode)."
        }
        if ([string]::IsNullOrWhiteSpace($outcome.Output)) {
          throw 'PowerShell lint worker returned no diagnostics payload.'
        }
        $parsed = ConvertFrom-Json -InputObject $outcome.Output
        if ($null -ne $parsed) {
          foreach ($entry in @($parsed)) {
            $workerDiags.Add($entry)
          }
        }
      }
      $diags = @($workerDiags | Sort-Object ScriptPath, @{Expression = { [int]$_.Line } }, @{Expression = { [int]$_.Column } }, Severity, Message)
      $fanoutMs = if ($profileEnabled) { $fanoutSw.ElapsedMilliseconds } else { 0 }
      if ($profileEnabled) {
        Write-CheckPwshProfile ("phase=pssa mode=fanout files={0} rules={1} workers={2} slice_size={3} setup_ms={4} fanout_ms={5} total_ms={6}" -f $files.Count, $enabledRuleNames.Count, $slices.Count, $sliceSize, $setupMs, $fanoutMs, $pssaSw.ElapsedMilliseconds)
      }
    }

    if ($PssaWorker) {
      # stdout is the protocol channel back to the parent: one JSON array of
      # diagnostics and nothing else.
      $payload = if ($diags) {
        @($diags | ForEach-Object {
            [pscustomobject]@{
              ScriptPath = $_.ScriptPath
              Line       = $_.Line
              Column     = $_.Column
              Severity   = $_.Severity.ToString()
              Message    = $_.Message
            }
          })
      } else {
        @()
      }
      Write-Output (ConvertTo-Json -InputObject $payload -Compress)
      exit 0
    }

    if ($diags) {
      $ErrorActionPreference = 'Continue'
      $diags | ForEach-Object {
        Write-NucleusError -CommandName check-pwsh ('{0}:{1}:{2}: [{3}] {4}' -f $_.ScriptPath, $_.Line, $_.Column, $_.Severity, $_.Message)
      }
      $ErrorActionPreference = 'Stop'
      Write-NucleusError -CommandName check-pwsh 'PowerShell lint check failed.'
      exit 1
    }

    Write-NucleusInfo -CommandName check-pwsh ("PowerShell lint check passed for {0} files." -f $resolvedPaths.Count)
}

# The success path must exit explicitly: check.ps1 reads $LASTEXITCODE straight
# after this call, and under Set-StrictMode an unset variable is a terminating
# error, so falling off the end reports a passing run as a failure. The early
# exits above follow the same contract.
exit 0
