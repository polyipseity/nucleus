<#
.SYNOPSIS
  Ensure the daily replica sync scheduled task is converged.

.DESCRIPTION
  Task registration is delegated to DSC (system/scheduler-user.dsc.yml), whose
  action hands `cloud sync` to the checkout's Python package through
  src/scripts/lib/python-handover.ps1. This module verifies that handover exists
  and provides cleanup when disabled.

.PARAMETER RepoRoot
  Absolute repository root path used to resolve the Python handover.

.PARAMETER Enabled
  Whether the scheduled task should exist. When false, the managed task is
  removed if present.

.EXAMPLE
  Sync-ReplicaSyncScheduledTask -RepoRoot 'C:\Users\admin\nucleus' -Enabled:$true

.EXAMPLE
  Sync-ReplicaSyncScheduledTask -RepoRoot 'C:\Users\admin\nucleus' -Enabled:$false

.NOTES
  Environment variables:
    (none)    No environment variables used.

  Exit codes:
    0 on success; 1 on error.
#>
function Sync-ReplicaSyncScheduledTask {
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)]
    [string]$RepoRoot,
    [Parameter(Mandatory)]
    [bool]$Enabled
  )

  $ErrorActionPreference = "Stop"
  $taskName = "NucleusReplicaSyncDaily"

  if (-not $Enabled) {
    # DSC handles task removal via scheduler-user.dsc.yml. The PowerShell
    # module only removes the task when the feature is explicitly disabled.
    # check-suppress:suppression_doc: probe -- task may not exist; $null check handles missing task.
    $existingTask = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    if ($null -ne $existingTask) {
      Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
      Write-NucleusInfo -CommandName 'replica-sync' "removed scheduled task '$taskName' (disabled)"
    }
    return
  }

  # Task registration is handled by DSC (system/scheduler-user.dsc.yml).
  # This module verifies the entry point exists and warns if not provisioned.
  $resolvedRepoRoot = (Resolve-Path -Path $RepoRoot).Path
  $handoverPath = Join-Path -Path (Join-Path -Path $resolvedRepoRoot -ChildPath 'src') -ChildPath 'scripts\lib\python-handover.ps1'
  if (-not (Test-Path -Path $handoverPath -PathType Leaf)) {
    Write-NucleusWarning -CommandName 'replica-sync' "cloud sync handover not found at '$handoverPath'."
    return
  }

  Write-NucleusInfo -CommandName 'replica-sync' "task registration delegated to DSC (scheduler-user.dsc.yml)"
}
