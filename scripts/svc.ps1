#!/usr/bin/env pwsh
# Windows entry point for nucleus svc.
#
# The command is Python's: nucleus_svc reads and moves every service type,
# including the three Windows carriers (windows-native, windows-schtask,
# windows-user-autostart) through nucleus_windows.host_services. This file stays
# only so `pwsh -File scripts/svc.ps1` works in a checkout, and every parameter
# below exists so the declared flag surface binds; the body forwards the bound
# values and never acts on them itself.
#
# Elevation is Python's to detect (nucleus_svc reads the real uid), so no flag
# carries it.
<#
.SYNOPSIS
  Unified service management and log inspection for Windows (windows-native, windows-schtask, windows-user-autostart).

.DESCRIPTION
  Services come from src/modules/services.json, addressed by registry key. Entries flagged
  prefixMatch stand in for one runtime service per instance: list and status print each
  instance id, and every action takes either the key (all live instances) or an exact
  instance id. An instance the user registry declares but Windows does not run reports
  not-loaded: acting on that exact id fails with a remedy, acting on the key warns and
  keeps the exit status of the instances that did run. Nothing is loaded automatically.

.PARAMETER Action
  The operation to perform: list, status, start, stop, restart, enable, disable, unblock,
  endpoint, logs, log-paths, log-config.

.PARAMETER ServiceName
  Service names to target. For endpoint, first is the service name and the optional second
  is the endpoint name.

.PARAMETER Disable
  With stop: disable auto-start after stopping, so the task does not fire again.

.PARAMETER Enable
  With start: enable auto-start before starting, so the service also starts at the next
  boot.

.PARAMETER Unblock
  With start or restart: clear blocked/restart health state before the action.

.NOTES
  Environment variables: NUCLEUS_REPO_ROOT.
  Exit codes: 0 on success; non-zero on failure.
#>

[CmdletBinding(PositionalBinding = $false)]
param(
  [string]$Action,

  [Parameter(ValueFromRemainingArguments = $true)]
  [string[]]$ServiceName = @(),

  [switch]$Json,
  [Alias('n')]
  [int]$Lines = 10,
  [string]$Since,
  [switch]$Raw,
  [switch]$Disable,
  [switch]$Enable,
  [switch]$Unblock,

  [Alias('list-services')]
  [switch]$ListServices,
  [Alias('list-endpoints')]
  [switch]$ListEndpoints,

  [switch]$User,
  [switch]$System,

  [Alias('verbose')]
  [switch]$VerboseOutput,

  [Alias("h")]
  [switch]$Help,

  # Internal: the elevation re-exec passes its arguments in a document rather
  # than on a command line that has to survive re-quoting.
  [string]$ParamsJson
)

$ErrorActionPreference = "Stop"

. (Join-Path $PSScriptRoot '..\src\scripts\lib\pwsh-guard.ps1')
Assert-NucleusPowerShell -Minimum '7.0'
. (Join-Path $PSScriptRoot '..\src\scripts\lib\python-handover.ps1')

$repoRoot = Split-Path -Parent $PSScriptRoot
$forward = [System.Collections.Generic.List[string]]::new()

if (-not [string]::IsNullOrWhiteSpace($ParamsJson)) {
  if (-not (Test-Path -LiteralPath $ParamsJson -PathType Leaf)) {
    Write-Error "svc: elevation parameter document not found at $ParamsJson"
    exit 1
  }
  # WHY read the document rather than reuse the bound parameters: the elevated
  # child is launched by this same file, and a document survives the switch away
  # from the original command line without re-quoting every argument.
  $document = Get-Content -LiteralPath $ParamsJson -Raw | ConvertFrom-Json
  if ($document.Action) { $forward.Add([string]$document.Action) }
  foreach ($name in @($document.ServiceName)) {
    if (-not [string]::IsNullOrWhiteSpace([string]$name)) { $forward.Add([string]$name) }
  }
  if ($document.Json) { $forward.Add('--json') }
  if ($document.Disable) { $forward.Add('--disable') }
  if ($document.Enable) { $forward.Add('--enable') }
  if ($document.Unblock) { $forward.Add('--unblock') }
  if ($document.Raw) { $forward.Add('--raw') }
  if ($document.ListServices) { $forward.Add('--list-services') }
  if ($document.ListEndpoints) { $forward.Add('--list-endpoints') }
  if ($document.User) { $forward.Add('--user') }
  if ($document.System) { $forward.Add('--system') }
  if ($document.Lines) { $forward.Add('--lines'); $forward.Add([string]$document.Lines) }
  if ($document.Since) { $forward.Add('--since'); $forward.Add([string]$document.Since) }
} else {
  # WHY positional words first: PositionalBinding is off, so `--flag` reaches
  # this file's own parameters and everything left is the action and names.
  if (-not [string]::IsNullOrWhiteSpace($Action)) { $forward.Add($Action) }
  foreach ($name in @($ServiceName)) {
    if (-not [string]::IsNullOrWhiteSpace([string]$name)) { $forward.Add([string]$name) }
  }
  if ($Json) { $forward.Add('--json') }
  if ($Disable) { $forward.Add('--disable') }
  if ($Enable) { $forward.Add('--enable') }
  if ($Unblock) { $forward.Add('--unblock') }
  if ($Raw) { $forward.Add('--raw') }
  if ($ListServices) { $forward.Add('--list-services') }
  if ($ListEndpoints) { $forward.Add('--list-endpoints') }
  if ($User) { $forward.Add('--user') }
  if ($System) { $forward.Add('--system') }
  if ($VerboseOutput) { $forward.Add('--verbose') }
  if ($Lines -ne 10) { $forward.Add('--lines'); $forward.Add([string]$Lines) }
  if (-not [string]::IsNullOrWhiteSpace($Since)) { $forward.Add('--since'); $forward.Add($Since) }
}

if ($Help) { $forward.Add('--help') }

Invoke-NucleusPythonHandover -Command 'svc' -Module 'nucleus_svc' -RepoRoot $repoRoot -Arguments @($forward)
