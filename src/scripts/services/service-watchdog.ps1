#!/usr/bin/env pwsh
# Windows entry point for the nucleus service watchdog.
#
# The rule table is Python's: nucleus_windows.watchdog applies the same rules, in
# the same order, that src/scripts/services/service-watchdog.sh applies on NixOS.
# This file stays only so the scheduled task's documented script path exists.
<#
.SYNOPSIS
  Persistent-loop service watchdog for Windows.

.DESCRIPTION
  Detects and breaks restart loops, and revives stopped nucleus-managed
  services. The rules and their order live in nucleus_windows.watchdog, which is
  the one owner; this file forwards to it and adds nothing.

.PARAMETER Oneshot
  Run one iteration and exit instead of sleeping forever.
#>

[CmdletBinding()]
param(
  [switch]$Oneshot
)

$ErrorActionPreference = "Stop"

. (Join-Path $PSScriptRoot '..\lib\pwsh-guard.ps1')
Assert-NucleusPowerShell -Minimum '7.0'
. (Join-Path $PSScriptRoot '..\lib\python-handover.ps1')

$repoRoot = if ($env:NUCLEUS_REPO_ROOT) {
  $env:NUCLEUS_REPO_ROOT
} else {
  Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $PSScriptRoot))
}

$forward = @('watchdog')
if ($Oneshot) { $forward += '--oneshot' }

Invoke-NucleusPythonHandover -Command 'system/services' -Module 'nucleus_windows.service_entries' -RepoRoot $repoRoot -Arguments $forward
