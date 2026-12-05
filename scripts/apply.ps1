#!/usr/bin/env pwsh
# Windows entry point for nucleus apply.
#
# `status` is read-only history, so it hands over to the Python command like
# every other entry point. The other actions are not thin handovers: `apply`
# belongs to the Windows host orchestrator (src/hosts/Windows/apply.ps1), which
# the DSC configuration drives, and `health-check` and `audit-store` are POSIX
# checks (df, curl, sops, the Nix store) that cannot run here. Those keep the
# documented "not implemented for Windows" answer instead of failing on a
# missing tool; `apply` refuses, because claiming success would report that
# state was converged when nothing ran.
$ErrorActionPreference = "Stop"

. (Join-Path $PSScriptRoot '..\src\scripts\lib\pwsh-guard.ps1')
Assert-NucleusPowerShell -Minimum '7.0'
. (Join-Path $PSScriptRoot '..\src\scripts\lib\python-handover.ps1')

$repoRoot = Split-Path -Parent $PSScriptRoot
$arguments = @($args)
$action = 'apply'
if ($arguments.Count -gt 0) {
  $first = [string]$arguments[0]
  if ($first.StartsWith('-')) {
    # WHY hand over on a leading flag: the usage text and the accepted spellings
    # are Python's, so `-h`, `--help`, or a misplaced `--json` get Python's own
    # answer instead of being read as an action name here.
    Invoke-NucleusPythonHandover -Command 'apply' -Module 'nucleus_apply' -RepoRoot $repoRoot -Arguments $arguments
  }
  $action = $first
}

switch ($action) {
  'status' {
    Invoke-NucleusPythonHandover -Command 'apply' -Module 'nucleus_apply' -RepoRoot $repoRoot -Arguments $arguments
  }
  'health-check' {
    Write-Output "health-check is not yet implemented for Windows; exiting 0"
    exit 0
  }
  'audit-store' {
    Write-Output "audit-store is not yet implemented for Windows; exiting 0"
    exit 0
  }
  'apply' {
    # WHY exit 1: the apply flow is a separate, elevated entry point, and a zero
    # status here would tell a script that the host was converged.
    Write-Error "apply: run src/hosts/Windows/apply.ps1 (the DSC-driven orchestrator); this entry point does not apply on Windows" -ErrorAction Continue
    exit 1
  }
  default {
    Write-Error "apply: unknown action '$action'" -ErrorAction Continue
    exit 1
  }
}
