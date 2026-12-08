<#
.SYNOPSIS
  Apply the configuration for Windows.
.DESCRIPTION
  Loads the helper modules, materializes secrets and wallpapers, applies every
  DSC file through the winget-configuration service, provisions Scoop, cargo-binstall
  and bun, then converges user-level shell, editor, Git/SSH, remote-access and
  power state. Idempotent: a rerun re-applies and repairs drift.
.PARAMETER ConfigFiles
  Ordered DSC filenames, resolved against $ConfigDir. Per-user files declared in
  src/users/<username>/windows.json under dscConfigFiles are appended for every
  user in -Users, de-duplicated and order-preserving.
.PARAMETER ModuleDir
  Directory of one-function Windows helper modules. Mandatory, so callers know
  which modules run.
.PARAMETER Users
  Usernames to configure. Mandatory. Each user gets secrets materialized, SSH
  keys adopted and home directory state converged, so the session user must
  appear here. Run once per user to keep secret materialization isolated.
.PARAMETER NoAISync
  Skip the post-apply Ollama model sync, whose model pulls run 2-20 GB each.
.PARAMETER ReplicaSync
  Run the post-apply cloud replica sync, which apply skips by default because a
  scheduled daily sync already converges replicas.
.PARAMETER VMSetup
  Run full post-apply VM provisioning (image build and disk setup), which
  includes config sync. Off by default because disk pre-allocation is slow.
.PARAMETER NoVMSync
  Skip the lightweight VM descriptor and script refresh apply runs after every
  apply.
.PARAMETER Action
  Command surface to run: "apply" (default), "status" (read-only history
  retrieval), or "health-check" and "audit-store", which are stubs that report
  not-implemented and exit 0.
.NOTES
  Environment: NUCLEUS_REPO_ROOT, NUCLEUS_HOST (must be "Windows"), USERNAME,
  HOME, LOCALAPPDATA, ProgramData, ProgramFiles, USERPROFILE.
#>
[CmdletBinding()]
param(
  [string]$ConfigDir = $PSScriptRoot,
  [string[]]$ConfigFiles = @("system/env.dsc.yml", "system/scheduler.dsc.yml", "system/scheduler-user.dsc.yml", "system/developer-mode.dsc.yml", "system/firewall.dsc.yml", "system/taskbar.dsc.yml", "system/computer-name.dsc.yml", "system/long-paths.dsc.yml", "system/storage-sense.dsc.yml", "system/font-substitutes.dsc.yml", "system/remote-desktop.dsc.yml", "system/power-policy.dsc.yml", "system/hyperv.dsc.yml", "system/packages.dsc.yml"),
  [Alias("h")]
  [switch]$Help,
  [Parameter(Mandatory)]
  [string]$ModuleDir,
  [Parameter(Mandatory)]
  [string[]]$Users,
  [switch]$NoOptionalParity,
  [switch]$NoSecretsParity,
  [switch]$NoUserStateParity,
  [switch]$NoSystemParity,
  [int]$MinFreeDiskGB = 10,
  [switch]$NoAISync,
  [switch]$ReplicaSync,
  [switch]$NoVMSync,
  [switch]$VMSetup,
  [switch]$Elevated,
  [string]$Action = "apply",
  [string]$ParamsJson = "",
  [Parameter(ValueFromRemainingArguments = $true)]
  [string[]]$RemainingArgs = @()
)

$ErrorActionPreference = "Stop"

if ($ParamsJson -and (Test-Path $ParamsJson)) {
  $p = Get-Content $ParamsJson -Raw | ConvertFrom-Json
  $ConfigDir = $p.ConfigDir
  $ConfigFiles = [string[]]$p.ConfigFiles
  $ModuleDir = $p.ModuleDir
  $Users = [string[]]$p.Users
  $NoOptionalParity = [bool]$p.NoOptionalParity
  $NoSecretsParity = [bool]$p.NoSecretsParity
  $NoUserStateParity = [bool]$p.NoUserStateParity
  $NoSystemParity = [bool]$p.NoSystemParity
  $MinFreeDiskGB = [int]$p.MinFreeDiskGB
  $NoAISync = [bool]$p.NoAISync
  $ReplicaSync = [bool]$p.ReplicaSync
  $NoVMSync = [bool]$p.NoVMSync
  $VMSetup = [bool]$p.VMSetup
  $Elevated = $true
}

$actionRepoRoot = (Resolve-Path -Path (Join-Path -Path $PSScriptRoot -ChildPath "..\..\..")).Path
$applyScript = Join-Path -Path $actionRepoRoot -ChildPath "scripts\apply.ps1"
switch ($Action) {
  "health-check" {
    if (Test-Path -LiteralPath $applyScript) {
      & $applyScript health-check @RemainingArgs
      exit $LASTEXITCODE
    } else {
      Write-Output "scripts/apply.ps1 not found; health-check is not yet implemented for Windows; exiting 0"
      exit 0
    }
  }
  "audit-store" {
    if (Test-Path -LiteralPath $applyScript) {
      & $applyScript audit-store @RemainingArgs
      exit $LASTEXITCODE
    } else {
      Write-Output "scripts/apply.ps1 not found; audit-store is not yet implemented for Windows; exiting 0"
      exit 0
    }
  }
  "status" {
    if (Test-Path -LiteralPath $applyScript) {
      & $applyScript status @RemainingArgs
    } else {
      Write-Error "scripts/apply.ps1 not found; status is unavailable."
      exit 1
    }
    exit $LASTEXITCODE
  }
  "apply" {
  }
  default {
    Write-Error "Unknown action '$Action'. Valid actions: apply, status, health-check, audit-store."
    exit 1
  }
}
if ($Help) { Get-Help $PSCommandPath -Detailed; return }

# WHY: the privilege probe and the RunAs re-launch run before module imports
#   and parity flags, so an unelevated apply cannot change state first.
# Refuse to run as Administrator; elevation is managed internally.
$isAdmin = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if ($isAdmin -and -not $Elevated) {
  Write-Error "This script must not be run as Administrator. Run as a regular user (elevation is managed internally when needed)."
  exit 1
}

if (-not $Elevated) {
  $params = @{
    ConfigDir        = $ConfigDir
    ConfigFiles      = $ConfigFiles
    ModuleDir        = $ModuleDir
    Users            = $Users
    NoOptionalParity  = $NoOptionalParity
    NoSecretsParity   = $NoSecretsParity
    NoUserStateParity = $NoUserStateParity
    NoSystemParity    = $NoSystemParity
    MinFreeDiskGB     = $MinFreeDiskGB
    NoAISync         = $NoAISync
    ReplicaSync      = $ReplicaSync
    NoVMSync         = $NoVMSync
    VMSetup          = $VMSetup
    Elevated         = $true
  }
  $paramsJsonPath = [System.IO.Path]::GetTempFileName() + ".json"
  $params | ConvertTo-Json -Compress | Set-Content $paramsJsonPath -Encoding utf8 -NoNewline

  $psi = New-Object System.Diagnostics.ProcessStartInfo
  $psi.FileName = (Get-Process -Id $PID).Path
  $psi.Arguments = "-NoProfile -File `"$PSCommandPath`" -ParamsJson `"$paramsJsonPath`""
  $psi.Verb = "RunAs"
  $psi.UseShellExecute = $true
  $proc = [System.Diagnostics.Process]::Start($psi)
  if ($null -eq $proc) {
    Remove-Item $paramsJsonPath -Force -ErrorAction SilentlyContinue  # check-suppress:suppression_doc: cleanup of temp file; failure is harmless (OS will eventually clean %TEMP%)
    throw "User cancelled the elevation prompt (UAC). nucleus-apply requires elevation for system configuration."
  }
  $proc.WaitForExit()
  $exitCode = $proc.ExitCode
  Remove-Item $paramsJsonPath -Force -ErrorAction SilentlyContinue  # check-suppress:suppression_doc: same -- temp file in %TEMP%; child may have already cleaned up
  exit $exitCode
}

  # Load first: every module below emits Write-Nucleus* messages.
$resolvedModuleDir = (Resolve-Path -Path $ModuleDir).Path
Import-Module (Join-Path -Path $resolvedModuleDir -ChildPath "Format-NucleusOutput.psm1")

$noOptionalParity = $NoOptionalParity
$noSecretsParity = $NoSecretsParity -or $noOptionalParity
$noUserStateParity = $NoUserStateParity -or $noOptionalParity
$noSystemParity = $NoSystemParity -or $noOptionalParity

$EnableSecretsParity = -not $noSecretsParity

$EnableHostAgeKeyRegistration = -not $noSystemParity
$EnableRemoteAccessParity = -not $noSystemParity
$EnableRdpParity = -not $noSystemParity
$EnablePowerParity = -not $noSystemParity
$EnableWiFiParity = -not $noSystemParity

$EnableAgentsConfigParity = -not $noUserStateParity
$EnableAgentsSkillsParity = -not $noUserStateParity
$EnableAgentsClawHubSkillsParity = -not $noUserStateParity
$EnablePiExtensionsParity = -not $noUserStateParity
$EnableOpenCodeConfigParity = -not $noUserStateParity
$EnableSuperpowersParity = -not $noUserStateParity
$EnableDeepFilterNetModelParity = -not $noUserStateParity
$EnableQmdModelsParity = -not $noUserStateParity
$EnableWhisperModelParity = -not $noUserStateParity
$EnableNltkCorpusParity = -not $noUserStateParity
$EnableBunParity = -not $noUserStateParity
$EnableCloudDrivesParity = -not $noUserStateParity
$EnableSymlinkParity = -not $noUserStateParity
$EnableGitSshParity = -not $noUserStateParity
$EnablePicardParity = -not $noUserStateParity
$EnableObsidianParity = -not $noUserStateParity
$EnableRimSortParity = -not $noUserStateParity
$EnableQtPassParity = -not $noUserStateParity
$EnableLibreOfficeParity = -not $noUserStateParity
$EnableShellParity = -not $noUserStateParity
$EnableDevDirectoryParity = -not $noUserStateParity
$EnableDiscordMusicRPCParity = -not $noUserStateParity
$EnableCamillaDSPServiceParity = -not $noUserStateParity
$EnableCamillaDSPHeartbeatServiceParity = -not $noUserStateParity
$EnableCamillaGUIServiceParity = -not $noUserStateParity
$EnableAppAutostartParity = -not $noUserStateParity
$EnableMenuBarParity = -not $noUserStateParity
$EnableDevReposParity = if ($noUserStateParity) { $false } else { $null }
$EnableVsCodeExtensionsParity = -not $noUserStateParity
$EnableVsCodeSettingsParity = -not $noUserStateParity
$EnableVsCodeWorkspaceTrustParity = -not $noUserStateParity
$EnablePiProjectTrustParity = -not $noUserStateParity
$EnableHarnessBridgeParity = -not $noUserStateParity
$EnableHarnessModelsParity = -not $noUserStateParity
$EnableRvPackagesParity = -not $noUserStateParity



. (Join-Path -Path $PSScriptRoot -ChildPath "..\..\scripts\lib\apply-history.ps1")

$script:ApplyHistoryRecorded = $false
$script:ApplyHistoryPhase = 'preflight'
$script:ApplyHistoryRepoRoot = $actionRepoRoot
$script:ApplyHistoryHost = 'Windows'
$script:ApplyHistoryUser = [Environment]::UserName

try {

# any Sync-* module deploys a managed config.
# secrets/: decryption, SOPS age key management, and secret materialization.
# ConvertFrom-SshEd25519PublicKeyToAgePubKey must be loaded before any file that
# calls it (Register-HostAgeKey, Invoke-SecretVerification).
# system/: machine-level services and infrastructure (WinGet, SSH host, RDP, power, AI).
. (Join-Path -Path $resolvedModuleDir -ChildPath "Invoke-NucleusCommand.ps1")
# setup/: one-time or infrequent toolchain provisioning (Scoop, Bun, Cargo, prek, PowerShell modules).
# user/: per-user home convergence (git/SSH, shell, agents, dev repos, apps).
# editors/: VS Code configuration and workspace management.
# wallpapers/: wallpaper materialization and stale-file cleanup.

# Load the user registry from src/users/ domain files, which defines every user
# this host manages. Validate that all users in -Users are registered.
$resolvedConfigDir = (Resolve-Path -Path $ConfigDir).Path
$machineSshHostKeyPath = Join-Path -Path $env:ProgramData -ChildPath "ssh\ssh_host_ed25519_key"

# Resolve managed executables before running any decryption/materialization.
# check-suppress:suppression_doc: probe -- SOPS WinGet package directory may not exist; $null check handles absence.
$sopsPackageDir = Get-ChildItem -Path (Join-Path -Path $env:LOCALAPPDATA -ChildPath "Microsoft\WinGet\Packages\SecretsOPerationS.SOPS_*") -Directory -ErrorAction SilentlyContinue |
  Sort-Object -Property Name -Descending |
  Select-Object -First 1

$sopsExecutableFromWinget = $null
if ($null -ne $sopsPackageDir) {
  $sopsExecutableFromWinget = Join-Path -Path $sopsPackageDir.FullName -ChildPath "sops.exe"
}

$sopsCandidates = @(
  $sopsExecutableFromWinget,
  # check-suppress:suppression_doc: probe whether sops is on PATH; Get-Command throws when absent.
  (Get-Command -Name "sops.exe" -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source)
) | Where-Object { -not [string]::IsNullOrWhiteSpace($_) }

$gpgCandidates = @(
  (Join-Path -Path $env:ProgramFiles -ChildPath "GnuPG\bin\gpg.exe"),
  # WHY: standalone GnuPG (GnuPG.GnuPG) installs to Program Files (x86) on x64 systems.
  (Join-Path -Path "${env:ProgramFiles(x86)}" -ChildPath "GnuPG\bin\gpg.exe"),
  # check-suppress:suppression_doc: probe whether gpg is on PATH; Get-Command throws when absent.
  (Get-Command -Name "gpg.exe" -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source)
) | Where-Object { -not [string]::IsNullOrWhiteSpace($_) }

$sshKeygenCandidates = @(
  # The OpenSSH client ships in System32 on Windows 10 1809+ and Server 2019+.
  (Join-Path -Path $env:SystemRoot -ChildPath 'System32\OpenSSH\ssh-keygen.exe'),
  # Git for Windows carries its own ssh-keygen, used when the inbox client is absent.
  (Join-Path -Path $env:ProgramFiles -ChildPath 'Git\usr\bin\ssh-keygen.exe'),
  # check-suppress:suppression_doc: probe whether ssh-keygen is on PATH; Get-Command throws when absent.
  (Get-Command -Name "ssh-keygen.exe" -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source)
) | Where-Object { -not [string]::IsNullOrWhiteSpace($_) }

# check-suppress:suppression_doc: probe -- prek WinGet package directory may not exist; $null check handles absence.
$prekPackageDir = Get-ChildItem -Path (Join-Path -Path $env:LOCALAPPDATA -ChildPath "Microsoft\WinGet\Packages\j178.Prek_*") -Directory -ErrorAction SilentlyContinue |
  Sort-Object -Property Name -Descending |
  Select-Object -First 1

$prekExecutableFromWinget = $null
if ($null -ne $prekPackageDir) {
  # check-suppress:suppression_doc: probe -- prek executable may not be in expected location; $null check handles absence.
  $prekExecutableFromWinget = Get-ChildItem -Path $prekPackageDir.FullName -Filter "prek*.exe" -File -Recurse -ErrorAction SilentlyContinue |
    Sort-Object -Property FullName |
    Select-Object -First 1 -ExpandProperty FullName
}

$prekCandidates = @(
  $prekExecutableFromWinget,
  # check-suppress:suppression_doc: probe whether prek is on PATH; Get-Command throws when absent.
  (Get-Command -Name "prek.exe" -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source),
  # check-suppress:suppression_doc: fallback probe without .exe suffix.
  (Get-Command -Name "prek" -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source)
) | Where-Object { -not [string]::IsNullOrWhiteSpace($_) }

$sopsExe = Get-NucleusServiceOutput -RepoRoot $repoRoot -Service 'paths' -Arguments (@('--name', 'executable', '--candidate', 'sops') + $sopsCandidates)
$gpgExe = Get-NucleusServiceOutput -RepoRoot $repoRoot -Service 'paths' -Arguments (@('--name', 'executable', '--candidate', 'gpg') + $gpgCandidates)
$sshKeygenExe = Get-NucleusServiceOutput -RepoRoot $repoRoot -Service 'paths' -Arguments (@('--name', 'executable', '--candidate', 'ssh-keygen') + $sshKeygenCandidates)
$prekExe = if ($prekCandidates.Count -gt 0) {
  Get-NucleusServiceOutput -RepoRoot $repoRoot -Service 'paths' -Arguments (@('--name', 'executable', '--candidate', 'prek') + $prekCandidates)
} else {
  $null
}

$secretsDir = Join-Path -Path $PSScriptRoot -ChildPath "..\..\secrets"
$machineSshHostKeyPubPath = Join-Path -Path $env:ProgramData -ChildPath "ssh\ssh_host_ed25519_key.pub"
$repoRoot = (Resolve-Path -Path (Join-Path -Path $PSScriptRoot -ChildPath "..\..\..\")).Path
# WHY read here: the camilladsp task must bind the port services.json declares,
# and that document is the single source the POSIX activation also reads.
$camillaDSPPort = (Get-Content -Raw (Join-Path -Path $repoRoot -ChildPath 'src/modules/services.json') | ConvertFrom-Json).camilladsp.network.websocket.port
$script:ApplyHistoryRepoRoot = $repoRoot

$userRegistry = Get-NucleusServiceOutput -RepoRoot $repoRoot -Service 'user-registry' -Arguments @('--repo-root', $repoRoot) | ConvertFrom-Json -AsHashtable
$registeredUserNames = @($userRegistry.users.name)
$selectedUserRecords = @($userRegistry.users | Where-Object { $Users -contains $_.name })

foreach ($user in $Users) {
  if ($user -notin $registeredUserNames) {
    Write-NucleusError -CommandName apply "User '$user' not found in registry. Registered users: $($registeredUserNames -join ', ')" -ErrorAction Stop
    throw "User '$user' not found in registry."
  }
}

$effectiveConfigFiles = @($ConfigFiles)
foreach ($configuredUser in $userRegistry.users) {
  if ($configuredUser.name -notin $Users) {
    continue
  }

  foreach ($userConfigFile in @($configuredUser.dscConfigFiles)) {
    if ([string]::IsNullOrWhiteSpace($userConfigFile)) {
      continue
    }
    # Path traversal guard: entries must be plain filenames relative to user/.
    if ($userConfigFile -match '[\\/]|\.\.') {
      throw "User '$($configuredUser.name)' dscConfigFiles entry '$userConfigFile' contains path separators or '..'; entries must be plain filenames relative to the user/ directory"
    }
    $resolvedConfigFile = "user/$userConfigFile"
    if ($resolvedConfigFile -notin $effectiveConfigFiles) {
      $effectiveConfigFiles += $resolvedConfigFile
    }
  }
}

if (-not $userRegistry.primaryUser) {
  Write-NucleusError -CommandName 'apply' "No primary user marked (isPrimary=true) in user registry"
  throw "No primary user marked (isPrimary=true) in user registry."
}

$primaryUser = $userRegistry.primaryUser.name
$sessionUser = [Environment]::UserName
$script:ApplyHistoryUser = $sessionUser
if ($Users -notcontains $sessionUser) {
  Write-NucleusError -CommandName 'apply' "current user '$sessionUser' must be included in -Users ($($Users -join ', '))"
  throw "current user '$sessionUser' must be included in -Users."
}
$primarySshKeyPath = Join-Path -Path $userRegistry.primaryUser.homeDirectory -ChildPath ".ssh\ssh_personal_$primaryUser"
$sessionUserRecord = @($userRegistry.users | Where-Object { $_.name -eq $sessionUser }) | Select-Object -First 1
$sessionWallpaperOutputDir = Join-Path -Path $sessionUserRecord.homeDirectory -ChildPath "Pictures\wallpapers"
$sopsYamlPath = Join-Path -Path $repoRoot -ChildPath ".sops.yaml"

$env:NUCLEUS_REPO_ROOT = $repoRoot

$env:NUCLEUS_HOST = "Windows"

$existingRoot = [Environment]::GetEnvironmentVariable("NUCLEUS_REPO_ROOT", "Machine")
if ($existingRoot -ne $repoRoot) {
  [Environment]::SetEnvironmentVariable("NUCLEUS_REPO_ROOT", $repoRoot, "Machine")
  Write-NucleusInfo -CommandName 'apply' "set NUCLEUS_REPO_ROOT=$repoRoot (Machine scope)"
  if ($null -ne [Environment]::GetEnvironmentVariable("NUCLEUS_REPO_ROOT", "User")) {
    [Environment]::SetEnvironmentVariable("NUCLEUS_REPO_ROOT", $null, "User")
  }
}

if ($EnableHostAgeKeyRegistration) {
  Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'ssh-host-key' -Arguments @('--key-path', $machineSshHostKeyPath, '--timeout-seconds', '10')
}

if ($EnableHostAgeKeyRegistration) {
  Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'secrets' `
    -Arguments @('--repo-root', $repoRoot, '--name', 'register-host-key', `
    '--host-key-pub-path', $machineSshHostKeyPubPath, '--sops-exe', $sopsExe, `
    '--sops-yaml-path', $sopsYamlPath, '--secrets-dir', $secretsDir)
}

# The per-user ~/.nucleus hub (user -> %LOCALAPPDATA%\nucleus,
# system -> %ProgramData%\nucleus) needs the elevated context to create
# junctions under each profile.
foreach ($user in $Users) {
  $userRecord = @($userRegistry.users | Where-Object { $_.name -eq $user }) | Select-Object -First 1
  if ($null -eq $userRecord -or [string]::IsNullOrWhiteSpace($userRecord.homeDirectory)) {
    Write-NucleusWarning -CommandName 'apply' "skipping hub creation for '$user': homeDirectory not found in registry."
    continue
  }
  Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'misc' -Arguments @('--name', 'hub', '--user-home', $userRecord.homeDirectory)
}

if ($EnableSecretsParity) {
  foreach ($user in $Users) {
    $userRecord = @($userRegistry.users | Where-Object { $_.name -eq $user }) | Select-Object -First 1
    $targetSshKeyPath = Join-Path -Path $userRecord.homeDirectory -ChildPath ".ssh\ssh_personal_$user"
    if (-not (Test-Path -Path $targetSshKeyPath -PathType Leaf)) {
      $targetSshKeyPath = $primarySshKeyPath
    }
    $secretArguments = @('--repo-root', $repoRoot, '--name', 'sync-user',
      '--gpg-exe', $gpgExe, '--host-key-path', $machineSshHostKeyPath,
      '--sops-exe', $sopsExe, '--user', $user)
    if (-not [string]::IsNullOrWhiteSpace($targetSshKeyPath)) {
      $secretArguments += @('--ssh-key-fallback-path', $targetSshKeyPath)
    }
    Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'secrets' -Arguments $secretArguments
  }
}
else {
  Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'secrets' -Arguments @('--repo-root', $repoRoot, '--name', 'remove-managed', '--users', ($Users -join ','))
}


foreach ($user in $Users) {
  $userSecretFile = Join-Path -Path $secretsDir -ChildPath "users\$user.yml"
  if (-not (Test-Path -Path $userSecretFile -PathType Leaf)) {
    continue
  }
  Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'secrets' `
    -Arguments @('--repo-root', $repoRoot, '--name', 'verify', `
    '--gpg-exe', $gpgExe, '--ssh-keygen-exe', $sshKeygenExe, `
    '--host-key-path', $machineSshHostKeyPath, '--user', $user, `
    '--secrets-dir', $secretsDir)
}

$activeWallpaperPath = Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'wallpapers' -Arguments @('--repo-root', $repoRoot, '--user', $sessionUser, '--output-dir', $sessionWallpaperOutputDir, '--gpg-exe', $gpgExe, '--host-key-path', $machineSshHostKeyPath, '--sops-exe', $sopsExe, '--primary-ssh-key-path', $primarySshKeyPath)

$lockfilePath = Join-Path -Path $PSScriptRoot -ChildPath "..\..\lockfiles\lockfile.json"
$generatedDir = Join-Path -Path $resolvedConfigDir -ChildPath ".generated"
New-Item -Path $generatedDir -ItemType Directory -Force > $null
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'winget-dsc' -Arguments @('--config-path', (Join-Path -Path $resolvedConfigDir -ChildPath "system/scheduler.dsc.yml"), '--lockfile-path', $lockfilePath, '--output-path', (Join-Path -Path $generatedDir -ChildPath "system/scheduler.locked.dsc.yml"))
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'winget-dsc' -Arguments @('--config-path', (Join-Path -Path $resolvedConfigDir -ChildPath "system/scheduler-user.dsc.yml"), '--lockfile-path', $lockfilePath, '--output-path', (Join-Path -Path $generatedDir -ChildPath "system/scheduler-user.locked.dsc.yml"))
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'winget-dsc' -Arguments @('--config-path', (Join-Path -Path $resolvedConfigDir -ChildPath "system/developer-mode.dsc.yml"), '--lockfile-path', $lockfilePath, '--output-path', (Join-Path -Path $generatedDir -ChildPath "system/developer-mode.locked.dsc.yml"))
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'winget-dsc' -Arguments @('--config-path', (Join-Path -Path $resolvedConfigDir -ChildPath "system/firewall.dsc.yml"), '--lockfile-path', $lockfilePath, '--output-path', (Join-Path -Path $generatedDir -ChildPath "system/firewall.locked.dsc.yml"))
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'winget-dsc' -Arguments @('--config-path', (Join-Path -Path $resolvedConfigDir -ChildPath "system/taskbar.dsc.yml"), '--lockfile-path', $lockfilePath, '--output-path', (Join-Path -Path $generatedDir -ChildPath "system/taskbar.locked.dsc.yml"))
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'winget-dsc' -Arguments @('--config-path', (Join-Path -Path $resolvedConfigDir -ChildPath "system/computer-name.dsc.yml"), '--lockfile-path', $lockfilePath, '--output-path', (Join-Path -Path $generatedDir -ChildPath "system/computer-name.locked.dsc.yml"))
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'winget-dsc' -Arguments @('--config-path', (Join-Path -Path $resolvedConfigDir -ChildPath "system/long-paths.dsc.yml"), '--lockfile-path', $lockfilePath, '--output-path', (Join-Path -Path $generatedDir -ChildPath "system/long-paths.locked.dsc.yml"))
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'winget-dsc' -Arguments @('--config-path', (Join-Path -Path $resolvedConfigDir -ChildPath "system/storage-sense.dsc.yml"), '--lockfile-path', $lockfilePath, '--output-path', (Join-Path -Path $generatedDir -ChildPath "system/storage-sense.locked.dsc.yml"))
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'winget-dsc' -Arguments @('--config-path', (Join-Path -Path $resolvedConfigDir -ChildPath "system/font-substitutes.dsc.yml"), '--lockfile-path', $lockfilePath, '--output-path', (Join-Path -Path $generatedDir -ChildPath "system/font-substitutes.locked.dsc.yml"))
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'winget-dsc' -Arguments @('--config-path', (Join-Path -Path $resolvedConfigDir -ChildPath "system/remote-desktop.dsc.yml"), '--lockfile-path', $lockfilePath, '--output-path', (Join-Path -Path $generatedDir -ChildPath "system/remote-desktop.locked.dsc.yml"))

$wingetPackagesPath = Join-Path -Path $PSScriptRoot -ChildPath "..\..\hosts\Windows\system\winget-packages.json"
$enabledWingetPackages = $null
if (Test-Path -Path $wingetPackagesPath) {
  try {
    $wingetPkgDoc = Get-Content -Path $wingetPackagesPath -Raw | ConvertFrom-Json -AsHashtable
    $enabledWingetPackages = @{}
    foreach ($pkgId in $wingetPkgDoc['packages']) {
      $enabledWingetPackages[$pkgId] = $true
    }
    Write-NucleusInfo -CommandName 'apply' "loaded $($enabledWingetPackages.Count) enabled WinGet packages from winget-packages.json"
  } catch {
    Write-NucleusWarning -CommandName 'apply' "winget-packages.json parse failed, emitting all packages"
  }
} else {
  Write-NucleusWarning -CommandName 'apply' "winget-packages.json not found at $wingetPackagesPath, emitting all packages"
}
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'winget-dsc' -Arguments @('--config-path', (Join-Path -Path $resolvedConfigDir -ChildPath "system/packages.dsc.yml"), '--lockfile-path', $lockfilePath, '--output-path', (Join-Path -Path $resolvedConfigDir -ChildPath "system/packages.locked.dsc.yml")) + $(if ($enabledWingetPackages) { @('--enabled-packages') + $enabledWingetPackages } else { @() })

$effectiveConfigFiles = @($effectiveConfigFiles | ForEach-Object {
  if ($_ -eq "system/scheduler.dsc.yml") { ".generated/system/scheduler.locked.dsc.yml" }
  elseif ($_ -eq "system/scheduler-user.dsc.yml") { ".generated/system/scheduler-user.locked.dsc.yml" }
  elseif ($_ -eq "system/developer-mode.dsc.yml") { ".generated/system/developer-mode.locked.dsc.yml" }
  elseif ($_ -eq "system/firewall.dsc.yml") { ".generated/system/firewall.locked.dsc.yml" }
  elseif ($_ -eq "system/taskbar.dsc.yml") { ".generated/system/taskbar.locked.dsc.yml" }
  elseif ($_ -eq "system/computer-name.dsc.yml") { ".generated/system/computer-name.locked.dsc.yml" }
  elseif ($_ -eq "system/long-paths.dsc.yml") { ".generated/system/long-paths.locked.dsc.yml" }
  elseif ($_ -eq "system/storage-sense.dsc.yml") { ".generated/system/storage-sense.locked.dsc.yml" }
  elseif ($_ -eq "system/font-substitutes.dsc.yml") { ".generated/system/font-substitutes.locked.dsc.yml" }
  elseif ($_ -eq "system/remote-desktop.dsc.yml") { ".generated/system/remote-desktop.locked.dsc.yml" }
  elseif ($_ -eq "system/packages.dsc.yml") { ".generated/system/packages.locked.dsc.yml" }
  else { $_ }
})

$managedServicesJson = Join-Path -Path $repoRoot -ChildPath "src\modules\services.json"
# Enable gates are cleared before DSC so the rebuild sees enabled targets.
# No target starts here; repair runs after the service Sync-* calls.
$clearedManagedServices = @(Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'managed-services' -Arguments @('--name', 'clear', '--registry-path', $managedServicesJson, '--host', 'Windows'))

$script:ApplyHistoryPhase = 'rebuild'
foreach ($configFile in $effectiveConfigFiles) {
  Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'winget-configuration' -Arguments @('--config-path', (Join-Path -Path $resolvedConfigDir -ChildPath $configFile), '--wallpaper-path', $activeWallpaperPath, '--existing-wallpaper', '', '--temp-dir', $env:TEMP, '--fallback-wallpaper', '')
}

wevtutil sl Application /ms:209715200 2>$null  # check-suppress:suppression_doc: may already be at desired size; wevtutil exits non-zero but this is harmless

# After the ScoopInstall DSC bootstrap, since the shims directory is not on
# PATH until Invoke-ScoopSetup prepends it.
# rustup runs after WinGet DSC installs Rustlang.Rustup, and before
# Invoke-CargoBinstallSetup so the stable toolchain and its cargo binary exist
# for the compilation fallback.
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'setup' -Arguments @('--repo-root', $repoRoot, '--name', 'rustup', '--user', $sessionUser)
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'setup' -Arguments @('--repo-root', $repoRoot, '--name', 'scoop')
# After Invoke-ScoopSetup installs cargo-binstall and prepends the shims
# directory to PATH.
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'setup' -Arguments @('--repo-root', $repoRoot, '--name', 'cargo-binstall')
# After WinGet DSC installs Oven-sh.Bun; WinGet updates the persisted User or
# Machine PATH, while this elevated process still carries its startup PATH.
# Resolve the installed executable first so bun setup, and the pi setup that
# follows it, use the binary DSC actually installed.
if ($EnableBunParity) {
  $bunExecutable = Get-NucleusBunExecutable
  if ([string]::IsNullOrWhiteSpace($bunExecutable)) {
    throw "bun not found in the process PATH or the persisted User/Machine PATH; ensure the Oven-sh.Bun DSC package was installed before this setup step"
  }
  Add-NucleusPathEntry -Path (Split-Path -Parent $bunExecutable) -Position Prepend
  # Invoke-BunSetup prepends ~/.bun/bin to PATH for this session.
  Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'setup' -Arguments @('--repo-root', $repoRoot, '--name', 'bun')
}
# pi itself is a bun global package, so this runs after Invoke-BunSetup made
# the pi CLI reachable.
if ($EnablePiExtensionsParity) {
  Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'setup' -Arguments @('--repo-root', $repoRoot, '--name', 'pi')
}
# After WinGet DSC installs astral-sh.uv; Invoke-UvSetup appends ~/.local/bin
# to PATH for this session.
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'setup' -Arguments @('--repo-root', $repoRoot, '--name', 'uv')
# The harness resolver reads YAML through this venv before the harness-models step runs.
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'setup' -Arguments @('--repo-root', $repoRoot, '--name', 'harness-python')
# PowerShell modules: pinned versions for DSC validation and code hygiene.
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'setup' -Arguments @('--repo-root', $repoRoot, '--name', 'pwsh-modules')
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'setup' -Arguments @('--repo-root', $repoRoot, '--name', 'camilladsp')
# camillagui-backend prebuilt bundle (same rationale as CamillaDSP).
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'setup' -Arguments @('--repo-root', $repoRoot, '--name', 'camillagui')
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'setup' -Arguments @('--repo-root', $repoRoot, '--name', 'source-builds')

Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'setup-misc' -Arguments @('--home', $HOME, '--enabled', 'true', '--repository', $repoRoot, '--prek-exe', $prekExe)

$currentUser = [System.Environment]::UserName
$userDevRepos = $null
foreach ($user in $userRegistry.users) {
  if ($user.name -eq $currentUser) {
    $userDevRepos = $user.devRepos
    break
  }
}

$devRepositories = @()
$devReposEnabled = $false

if ($userDevRepos -and $userDevRepos.repositories) {
  $devReposEnabled = if ($userDevRepos.enable) { $true } else { $false }
  $userHome = [Environment]::GetFolderPath('UserProfile')
  foreach ($repo in $userDevRepos.repositories) {
    $repoEntry = @{
      name   = $repo.name
      target = (Join-Path -Path $userHome -ChildPath $repo.target)
    }

    if ($repo.symlinkFromRepoRoot) {
      $repoEntry.symlink = $repoRoot
    }
    elseif ($repo.url) {
      $repoEntry.url = $repo.url
    }

    $devRepositories += $repoEntry
  }
}

$superpowersSkillsSource = Join-Path -Path (Get-NucleusServiceOutput -RepoRoot $repoRoot -Service 'paths' -Arguments @('--name', 'user-root')) -ChildPath 'plugins\superpowers\skills'

Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'links' -Arguments @('--repo-root', $repoRoot, '--user', $sessionUser, '--label', 'agents-config', '--enabled', "$EnableAgentsConfigParity".ToLower())
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'superpowers-plugin' -Arguments @('--repo-root', $repoRoot, '--enabled', "$EnableSuperpowersParity".ToLower())
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'artifacts' -Arguments @('--repo-root', $repoRoot, '--section', 'deepfilternet', '--enabled', "$EnableDeepFilterNetModelParity".ToLower())
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'artifacts' -Arguments @('--repo-root', $repoRoot, '--section', 'qmd', '--enabled', "$EnableQmdModelsParity".ToLower())
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'artifacts' -Arguments @('--repo-root', $repoRoot, '--section', 'whisper', '--enabled', "$EnableWhisperModelParity".ToLower())
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'artifacts' -Arguments @('--repo-root', $repoRoot, '--section', 'nltk', '--enabled', "$EnableNltkCorpusParity".ToLower())
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'links' -Arguments @('--repo-root', $repoRoot, '--user', $sessionUser, '--label', 'opencode-config', '--enabled', "$EnableOpenCodeConfigParity".ToLower())
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'agents-skill-manifest' -Arguments @('--repo-root', $repoRoot, '--user', $sessionUser, '--enabled', "$EnableAgentsSkillsParity".ToLower(), '--extra-skills-source', $superpowersSkillsSource)
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'links' -Arguments @('--repo-root', $repoRoot, '--user', $sessionUser, '--label', 'pi-agent-config', '--enabled', "$EnablePiExtensionsParity".ToLower())
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'clawhub-skill-manifest' -Arguments @('--repo-root', $repoRoot, '--user', $sessionUser, '--enabled', "$EnableAgentsClawHubSkillsParity".ToLower())
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'links' -Arguments @('--repo-root', $repoRoot, '--user', $sessionUser, '--label', 'cursor-config', '--enabled', "$EnableAgentsConfigParity".ToLower())
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'editors' -Arguments @('--repo-root', $repoRoot, '--enabled', "$EnableVsCodeSettingsParity", '--username', $sessionUser, '--vscode-config', 'true')
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'editors' -Arguments @('--repo-root', $repoRoot, '--enabled', "$EnableVsCodeExtensionsParity", '--vscode-extensions', 'true')
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'editors' -Arguments @('--repo-root', $repoRoot, '--enabled', "$EnableVsCodeExtensionsParity", '--cursor-extensions', 'true')
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'setup-misc' -Arguments @('--home', $HOME, '--enabled', "$EnableDevDirectoryParity")
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'editors' -Arguments @('--repo-root', $repoRoot, '--enabled', "$EnableVsCodeWorkspaceTrustParity", '--vscode-trust', 'true')
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'editors' -Arguments @('--repo-root', $repoRoot, '--enabled', "$EnablePiProjectTrustParity", '--pi-trust', 'true')
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'git-ssh' -Arguments @('--repo-root', $repoRoot, '--host', $env:NUCLEUS_HOST, '--enabled', "$EnableGitSshParity".ToLower(), '--system-drive', $env:SystemDrive)
# check-suppress:config-method: method 3 (merge) -- LibreOffice owns registrymodifications.xcu and
# overwrites it on exit. A symlink would be replaced. Merge injects managed
# entries while preserving user-configured settings outside managed keys.
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'libreoffice' -Arguments @('--repo-root', $repoRoot, '--enabled', "$EnableLibreOfficeParity".ToLower())
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'app-configs' -Arguments @('--repo-root', $repoRoot, '--app', 'obsidian', '--enabled', "$EnableObsidianParity".ToLower())
# check-suppress:config-method: method 3 (merge) -- RimSort owns settings.json and writes theme, sorting,
# and window state into it. A symlink would let app-owned writes reach the
# repo file. Merge preserves both managed and app-owned keys.
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'app-configs' -Arguments @('--repo-root', $repoRoot, '--app', 'rimsort', '--enabled', "$EnableRimSortParity".ToLower(), '--host', $env:NUCLEUS_HOST)
$steamCmdUserArgs = @()
if ($EnableRimSortParity) {
  foreach ($userRecord in $selectedUserRecords) {
    $steamCmdUserArgs += @('--user', "$($userRecord.username)=$($userRecord.homeDirectory)")
  }
}
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'steamcmd' -Arguments (@('--enabled', "$EnableRimSortParity".ToLower(), '--repo-root', $repoRoot, '--host-key', $env:NUCLEUS_HOST, '--download', (Join-Path -Path $env:TEMP -ChildPath 'steamcmd.zip')) + $steamCmdUserArgs)
# check-suppress:config-method: method 3 (merge) -- Picard defaults INI merged via the app-configs step on Windows
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'app-configs' -Arguments @('--repo-root', $repoRoot, '--app', 'picard', '--enabled', "$EnablePicardParity".ToLower())
# WHY: QtPass stores settings in platform-native stores (registry on Windows), so Method 1 (symlink) does not apply.
# check-suppress:config-method: method 3 (merge) -- QtPass shared settings JSON source of truth shared with POSIX activation
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'qtpass' -Arguments @('--repo-root', $repoRoot, '--enabled', "$EnableQtPassParity".ToLower())
# Default to false if devReposEnabled not yet set (user not in registry or no repos configured).
if ($null -eq $EnableDevReposParity) {
  $EnableDevReposParity = $devReposEnabled
}

# After Git/SSH config, so clones see the same secret and key ordering as
# macOS and NixOS.
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'dev-repos' -Arguments @('--repo-root', $repoRoot, '--user', $sessionUser, '--enabled', "$EnableDevReposParity".ToLower())
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'shell-profile' -Arguments @('--repo-root', $repoRoot, '--user', $sessionUser, '--enabled', "$EnableShellParity".ToLower())
# check-suppress:config-method: method 1 (writable symlink) -- bun and uv configs symlinked to repo files.
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'user-configs' -Arguments @('--repo-root', $repoRoot, '--config', 'bun', '--enabled', "$EnableShellParity".ToLower(), '--user', $sessionUser)
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'user-configs' -Arguments @('--repo-root', $repoRoot, '--config', 'uv', '--enabled', "$EnableShellParity".ToLower(), '--user', $sessionUser)
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'user-configs' -Arguments @('--repo-root', $repoRoot, '--config', 'rumdl', '--enabled', "$EnableShellParity".ToLower(), '--user', $sessionUser)
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'user-configs' -Arguments @('--repo-root', $repoRoot, '--config', 'nextest', '--enabled', "$EnableShellParity".ToLower(), '--user', $sessionUser)
# check-suppress:config-method: method 1 (writable symlink) -- direnvrc cross-platform base config.
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'user-configs' -Arguments @('--repo-root', $repoRoot, '--config', 'direnv', '--enabled', "$EnableShellParity".ToLower(), '--user', $sessionUser)
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'user-configs' -Arguments @('--repo-root', $repoRoot, '--config', 'starship', '--enabled', "$EnableShellParity".ToLower(), '--user', $sessionUser)
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'user-configs' -Arguments @('--repo-root', $repoRoot, '--config', 'srt', '--enabled', 'true', '--user', $sessionUser)
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'hermes-config' -Arguments @('--repo-root', $repoRoot, '--user', $sessionUser, '--enabled', 'true', '--gpg-exe', $gpgExe, '--host-key-path', "$env:ProgramData\ssh\ssh_host_ed25519_key", '--sops-exe', $sopsExe, '--primary-ssh-key-path', $primarySshKeyPath)
# Nucleus command shims on the managed PATH so `nucleus-*` commands resolve by
# bare name from user processes and harness hooks.
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'nucleus-app-shim' -Arguments @('--repo-root', $repoRoot, '--enabled', "$EnableHarnessBridgeParity".ToLower())
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'safe-delete' -Arguments @('--repo-root', $repoRoot, '--enabled', 'true')
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'user-configs' -Arguments @('--repo-root', $repoRoot, '--config', 'claude', '--enabled', 'true', '--user', $sessionUser)
# Materialise LiteLLM secrets before harness model merge, which substitutes
# the master key into real-file harness targets.
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'litellm' -Arguments @('--repo-root', $repoRoot, '--enabled', 'true', '--secrets-dir', $secretsDir, '--gpg-exe', $gpgExe, '--host-key-path', $machineSshHostKeyPath, '--sops-exe', $sopsExe, '--primary-ssh-key-path', $primarySshKeyPath)
# After the harness config syncs above, so a harness whose config file is
# deployed by sync has its final shape before the model slots are merged.
$litellmMasterKeyFile = Join-Path -Path $env:ProgramData -ChildPath "nucleus\secrets\env_litellm_master_key"
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'harness-models' -Arguments @('--repo-root', $repoRoot, '--host', $env:NUCLEUS_HOST, '--home', $sessionUserRecord.homeDirectory, '--master-key-file', $litellmMasterKeyFile, '--enabled', "$EnableHarnessModelsParity".ToLower())
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'rv-packages' -Arguments @('--repo-root', $repoRoot, '--enabled', "$EnableRvPackagesParity".ToLower())
if ($EnableCloudDrivesParity) {
  Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'cloud-drives' -Arguments @('--repo-root', $repoRoot, '--enabled', 'true')
}
# The health re-arm clears every instance record so no blocked state or loop
# history survives an apply. A block otherwise clears only on reboot, when the
# record's boot id stops matching, so a blocked service would stay blocked even
# though apply just restarted it. Mirrors the POSIX
# home.activation.resetServiceHealth step in src/modules/cloud-drives.nix.
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'service-health' -Arguments @()
# Ensure the log subdirectories exist before services start.
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'ensure-log-dir' -Arguments @('--services-json', (Join-Path -Path $repoRoot -ChildPath "src\modules\services.json"), '--repo-root', $repoRoot)
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'caddy' -Arguments @('--repo-root', $repoRoot, '--enabled', 'true')
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'caddy-ca' -Arguments @('--repo-root', $repoRoot, '--enabled', 'true')
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'jellyfin-accounts' -Arguments @('--repo-root', $repoRoot, '--gpg-exe', $gpgExe, '--host-key-path', $machineSshHostKeyPath, '--sops-exe', $sopsExe, '--primary-ssh-key-path', $primarySshKeyPath)
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'jellyfin-libraries' -Arguments @('--repo-root', $repoRoot, '--gpg-exe', $gpgExe, '--host-key-path', $machineSshHostKeyPath, '--sops-exe', $sopsExe, '--primary-ssh-key-path', $primarySshKeyPath)
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'symlink-manifest' -Arguments @('--repo-root', $repoRoot, '--enabled', "$EnableSymlinkParity".ToLower())
$homeDir = $env:USERPROFILE
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'discord-music-rpc' -Arguments @('--enabled', "$EnableDiscordMusicRPCParity".ToLower())
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'camilladsp-service' -Arguments @('--enabled', "$EnableCamillaDSPServiceParity".ToLower(), '--home', $homeDir, '--port', "$camillaDSPPort")
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'camilladsp-heartbeat' -Arguments @('--enabled', "$EnableCamillaDSPHeartbeatServiceParity".ToLower(), '--port', "$camillaDSPPort")
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'camilladsp-gui' -Arguments @('--enabled', "$EnableCamillaGUIServiceParity".ToLower(), '--home', $homeDir)
# Auto-start has one owner on every host: nucleus_integrations.autostart reads
# apps.json itself, so the Windows Run key converges like the macOS LaunchAgent.
$autostartAction = if ($EnableAppAutostartParity) { 'apply' } else { 'disable-all' }
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'autostart' -Arguments @($autostartAction)
# Icon visibility has one owner too: nucleus_integrations.menu_bar reads the
# same apps.json declaration macOS uses, so the tray preference converges alike.
$menuBarAction = if ($EnableMenuBarParity) { 'apply' } else { 'disable-all' }
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'menu-bar' -Arguments @($menuBarAction)
# Input parity: en-US + zh-HK Cangjie. Win+Space is the switch key because
# Windows reserves it; single accepted deviation from Ctrl+Space (see module).
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'input-language' -Arguments @('--enabled', 'true')
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'redis' -Arguments @('--repo-root', $repoRoot, '--enabled', 'true')
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'postgres' -Arguments @('--repo-root', $repoRoot, '--enabled', 'true')
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'replica-task' -Arguments @('--repo-root', $repoRoot, '--enabled', "$EnableCloudDrivesParity".ToLower())
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'openssh' -Arguments @('--enabled', "$EnableRemoteAccessParity".ToLower())
# Re-run after the openssh step has started sshd, which generates host keys
# on a fresh machine. No-op once the key is registered, so a first apply
# completes without a second run.
if ($EnableHostAgeKeyRegistration) {
  Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'secrets' `
    -Arguments @('--repo-root', $repoRoot, '--name', 'register-host-key', `
    '--host-key-pub-path', $machineSshHostKeyPubPath, '--sops-exe', $sopsExe, `
    '--sops-yaml-path', $sopsYamlPath, '--secrets-dir', $secretsDir)
}
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'rdp' -Arguments @('--enabled', "$EnableRdpParity".ToLower())
# WHY: the rdp step stops TermService and sets it to Manual when RDP parity
# is off, so repair must follow the last service-mutating Sync call. It stays
# ahead of post-apply, which verifies the result.
# The repair pass reports through its own exit status, which the handover
# already propagates, so there is no return value to keep.
$null = Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'managed-services' -Arguments @('--name', 'repair', '--registry-path', $managedServicesJson, '--host', 'Windows', '--targets', ($clearedManagedServices -join ','))  # check-suppress:suppression_doc: the repair pass reports through its exit status
if ($LASTEXITCODE -ne 0) { throw "Repair-ManagedServiceSet failed with status $LASTEXITCODE" }
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'power-policy' -Arguments @('--enabled', "$EnablePowerParity".ToLower())
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'user-state' -Arguments @('path', '--directories', ($env:Path -split ';' | Where-Object { $_ -like '*\nucleus\bin*' }) -join ';', '--enabled', "$EnableShellParity".ToLower())
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'wifi-mac' -Arguments @('--enabled', "$EnableWiFiParity".ToLower())
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'terminal-activation' -Arguments @('--local-app-data', $env:LOCALAPPDATA)
# WHY: terminal-activations (last resort): this stage runs in the user's
# terminal context (outside the Nix rebuild) for macOS TCC-sensitive commands.
# On Windows the manifest is absent by default (no TCC constraints), but the
# mechanism is shared cross-platform.  See src/modules/terminal-activations.nix
# for the full policy.
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'agent-host-shell' -Arguments @('--program-data', $env:ProgramData)

# Post-apply provisioning: service verification, AI sync, replica sync,
# VM setup/sync, garbage collection, and manual display.
$script:ApplyHistoryPhase = 'post-apply'
$postApplyArgs = @('--repo-root', $repoRoot)
foreach ($flag in @(
    @('--no-ai-sync', $NoAISync), @('--replica-sync', $ReplicaSync),
    @('--vm-setup', $VMSetup), @('--no-vm-sync', $NoVMSync))) {
  if ($flag[1]) { $postApplyArgs += $flag[0] }
}
Invoke-NucleusServiceCommand -RepoRoot $repoRoot -Service 'post-apply' -Arguments $postApplyArgs

try {
  Add-ApplyHistoryRecord -Result success -Phase $null -RepoRoot $script:ApplyHistoryRepoRoot -HostName $script:ApplyHistoryHost -User $script:ApplyHistoryUser
} catch {
  # best-effort: do not mask a successful apply or convert it into a failure record
  Write-NucleusWarning -CommandName 'apply-history' "failed to record apply success: $($_.Exception.Message)"
}
$script:ApplyHistoryRecorded = $true
} catch {
  if (-not $script:ApplyHistoryRecorded) {
    $ahRepo = $script:ApplyHistoryRepoRoot
    if ([string]::IsNullOrWhiteSpace($ahRepo)) { $ahRepo = $actionRepoRoot }
    $ahUser = $script:ApplyHistoryUser
    if ([string]::IsNullOrWhiteSpace($ahUser)) { $ahUser = [Environment]::UserName }
    try {
      Add-ApplyHistoryRecord -Result failure -Phase $script:ApplyHistoryPhase -RepoRoot $ahRepo -HostName $script:ApplyHistoryHost -User $ahUser
      $script:ApplyHistoryRecorded = $true
    } catch {
      # WHY: failure-history recording is best-effort; the original apply failure must not be masked.
      Write-Verbose "apply-history: failed to record apply failure: $($_.Exception.Message)" -ErrorAction SilentlyContinue # check-suppress:suppression_doc: best-effort failure-record logging must not mask the original apply failure
    }
  }
  throw
}
