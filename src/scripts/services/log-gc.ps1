# Daily log rotation for Windows scheduled tasks and manual use.
#
# The system tree is root-owned, so the scheduled task runs it elevated; the
# user tree runs as the logged-on user. The operations belong to nucleus-logs;
# this wrapper only selects scope and runs the app in the system or user domain.

[CmdletBinding()]
param (
  [Parameter(Mandatory)]
  [ValidateSet('user', 'system')]
  [string]$Scope
)

. (Join-Path $PSScriptRoot '..\lib\pwsh-guard.ps1')
Assert-NucleusPowerShell -Minimum '7.0'

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$modulePath = Join-Path $PSScriptRoot '..\..\..\src\platforms\Windows\modules\Format-NucleusOutput.psm1'
Import-Module $modulePath -Force

# WHY the checkout's own app: nucleus-logs is Python on every host now, so this
# wrapper resolves an interpreter instead of a script path.
$repoRoot = Join-Path -Path $PSScriptRoot -ChildPath '..\..\..'
. (Join-Path -Path $repoRoot -ChildPath 'src\scripts\lib\python-handover.ps1')
Invoke-NucleusPythonHandover -Command 'logs' -Module 'nucleus_logs' -RepoRoot $repoRoot -Arguments @('gc', '--scope', $Scope)
