#!/usr/bin/env pwsh
# Live-checkout entry point for nucleus config. Hands every argument to the
# checkout's own Python package, so a git pull takes effect before the packaged
# nucleus-config is rebuilt.
$ErrorActionPreference = "Stop"

. (Join-Path $PSScriptRoot '..\src\scripts\lib\pwsh-guard.ps1')
Assert-NucleusPowerShell -Minimum '7.0'
. (Join-Path $PSScriptRoot '..\src\scripts\lib\python-handover.ps1')

Invoke-NucleusPythonHandover -Command 'config' -Module 'nucleus_config' -RepoRoot (Split-Path -Parent $PSScriptRoot) -Arguments @($args)
