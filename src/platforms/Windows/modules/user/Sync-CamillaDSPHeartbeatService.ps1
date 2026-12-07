<#
.SYNOPSIS
  Ensure CamillaDSP heartbeat scheduled task is converged on Windows.

.DESCRIPTION
  Registers or removes a logon scheduled task that runs
  src/scripts/services/camilladsp-heartbeat.ps1, a persistent-loop daemon with
  exponential backoff. The heartbeat re-applies the config when CamillaDSP
  restarts after the underlying audio device disappears and reappears, matching
  camilladsp-heartbeat on macOS and NixOS.

.PARAMETER Enabled
  True registers the scheduled task, false removes it.

.PARAMETER CamillaDSPPort
  CamillaDSP websocket API port (read from services.json by default).

.PARAMETER ConfigFile
  Path to the CamillaDSP config.yml (read from state by default).

.NOTES
  Environment variables:
    (none)
#>
function Sync-CamillaDSPHeartbeatService {
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)]
    [bool]$Enabled,

    [Parameter(Mandatory = $false)]
    [int]$CamillaDSPPort,

    [Parameter(Mandatory = $false)]
    [string]$ConfigFile
  )

  $ErrorActionPreference = "Stop"
  $taskName = "NucleusCamillaDSPHeartbeat"

  if (-not $Enabled) {
    $existingTask = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue  # check-suppress:suppression_doc: probe -- task may not be registered yet; $null check below handles absence
    if ($null -ne $existingTask) {
      Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
      Write-NucleusInfo -CommandName 'camilladsp-heartbeat' "removed scheduled task '$taskName' (disabled)"
    }
    return
  }

  # Read port from services.json if not provided.
  if (-not $PSBoundParameters.ContainsKey('CamillaDSPPort')) {
    $repoRoot = Resolve-Path "$PSScriptRoot\..\..\..\..\.."
    # check-suppress:suppression_doc: probe -- services.json may not exist yet on first provision; fallback to default port
    $svc = Get-Content -Raw (Join-Path $repoRoot 'src/modules/services.json') -ErrorAction SilentlyContinue | ConvertFrom-Json
    $CamillaDSPPort = if ($svc.camilladsp.network.websocket.port) { $svc.camilladsp.network.websocket.port } else { 1234 }
  }

  if (-not $PSBoundParameters.ContainsKey('ConfigFile')) {
    $ConfigFile = Join-Path -Path $HOME -ChildPath ".config\camilladsp\configs\config.yml"
  }

  $userId = if ([string]::IsNullOrWhiteSpace($env:USERDOMAIN)) {
    $env:USERNAME
  } else {
    "$($env:USERDOMAIN)\$($env:USERNAME)"
  }

  # Resolve path to the shared heartbeat script.
  $heartbeatScript = Join-Path $PSScriptRoot "..\..\..\..\..\src\scripts\services\camilladsp-heartbeat.ps1"

  # WHY: a user-scope heartbeat logs into the user log root under its own directory
  # name, and that directory is provisioned from services.json logging.dirs.user by
  # the ported log-dir step.
  $serviceLogDir = Join-Path -Path (Get-NucleusLogDir) -ChildPath "camilladsp-heartbeat"
  # WHY: the pair, not a single merged file. logging.capture selects which streams are
  # captured, never the destination shape (house default: stdout.log + stderr.log).
  $stdoutLogFile = Join-Path -Path $serviceLogDir -ChildPath "stdout.log"
  $stderrLogFile = Join-Path -Path $serviceLogDir -ChildPath "stderr.log"

  # WHY: a scheduled task action cannot redirect a process's streams, so the task
  # runs a generated wrapper that does. Mirrors the LiteLLM service run wrapper.
  $wrapperDir = Join-Path -Path $HOME -ChildPath ".config\camilladsp\bin"
  $null = New-Item -Path $wrapperDir -ItemType Directory -Force  # check-suppress:suppression_doc: New-Item returns DirectoryInfo, discarded
  $wrapperScript = Join-Path -Path $wrapperDir -ChildPath "heartbeat-run.ps1"
  $wrapperContent = Get-Content -Raw (Join-Path -Path $PSScriptRoot -ChildPath "..\scripts\CamillaDSP-heartbeat-run.ps1")
  $wrapperContent = $wrapperContent `
    -replace '__HEARTBEAT_SCRIPT__', $heartbeatScript `
    -replace '__PORT__', $CamillaDSPPort `
    -replace '__STDOUT_LOG__', $stdoutLogFile `
    -replace '__STDERR_LOG__', $stderrLogFile `
    -replace '__CONFIG_FILE__', $ConfigFile
  [System.IO.File]::WriteAllText($wrapperScript, $wrapperContent, [System.Text.UTF8Encoding]::new($false))

  $action = New-ScheduledTaskAction -Execute "pwsh.exe" -Argument "-WindowStyle Hidden -NoLogo -ExecutionPolicy Bypass -NoProfile -File `"$wrapperScript`""
  $trigger = New-ScheduledTaskTrigger -AtLogOn -User $userId
  $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
  $principal = New-ScheduledTaskPrincipal -UserId $userId -RunLevel Limited

  $existingTask = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue  # check-suppress:suppression_doc: probe -- task may not be registered yet; $null check below handles absence
  $wasRunning = $false
  if ($null -ne $existingTask) {
    # WHY: capture running state first. Unregister-ScheduledTask kills the live instance
    # and the new registration will not auto-start until the next logon trigger, so
    # an explicit restart closes the gap and loads the updated heartbeat script
    # (mirrors macOS bootout+bootstrap+kickstart).
    $wasRunning = $existingTask.State -eq 'Running'
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
  }

  Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force
  Write-NucleusInfo -CommandName 'camilladsp-heartbeat' "registered scheduled task '$taskName'"

  if ($wasRunning) {
    Stop-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue  # check-suppress:suppression_doc: task was just re-registered; stop is best-effort to ensure a clean restart with the updated script
    Start-ScheduledTask -TaskName $taskName
    Write-NucleusInfo -CommandName 'camilladsp-heartbeat' "restarted running scheduled task '$taskName' with updated script"
  }
}
