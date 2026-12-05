#!/usr/bin/env pwsh
# Live-checkout entry point for nucleus test. Hands every argument to the
# checkout's own Python package, so a git pull takes effect before the packaged
# nucleus-test is rebuilt.
$ErrorActionPreference = "Stop"

. (Join-Path $PSScriptRoot '..\src\scripts\lib\pwsh-guard.ps1')
Assert-NucleusPowerShell -Minimum '7.0'
. (Join-Path $PSScriptRoot '..\src\scripts\lib\python-handover.ps1')

Invoke-NucleusPythonHandover -Command 'test' -Module 'nucleus_test' -RepoRoot (Split-Path -Parent $PSScriptRoot) -Arguments @($args)
