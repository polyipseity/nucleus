<#
.SYNOPSIS
  Apply the configuration for Windows.
.DESCRIPTION
  A trampoline: this file owns the three things only PowerShell can do on this
  host, then hands the ordered convergence to nucleus_windows.apply.

  What stays here is the privilege contract (refuse an already-elevated session,
  then re-launch through UAC), recording NUCLEUS_REPO_ROOT at Machine scope, and
  the pre-flight-free "status" passthrough. Everything else moved to
  src/nucleus_windows/apply.py, which runs every step in one interpreter instead
  of starting a new one per step.

  DSC never calls this file: src/hosts/Windows/system/scheduler.dsc.yml reaches
  python-handover.ps1 directly, so no adapted resource depends on it staying
  PowerShell.
.PARAMETER Users
  Usernames to configure. Each gets secrets materialized, SSH keys adopted, and
  home directory state converged, so the session user must appear here. The
  session user alone is the default; run once per user to keep secret
  materialization isolated.
.PARAMETER ConfigFiles
  Ordered DSC filenames, resolved against the host's configuration directory.
  Per-user files declared in src/users/<username>/windows.json under
  dscConfigFiles are appended for every user in -Users, de-duplicated and
  order-preserving.
.PARAMETER NoOptionalParity
  Skip the secrets, user-state, and system parity groups together.
.PARAMETER NoSecretsParity
  Skip the per-user secret materialization.
.PARAMETER NoUserStateParity
  Skip the per-user home convergence.
.PARAMETER NoSystemParity
  Skip the machine-level remote-access and power steps.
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
  Environment: NUCLEUS_REPO_ROOT, NUCLEUS_HOST (set to "Windows" here),
  USERNAME, HOME, LOCALAPPDATA, ProgramData, ProgramFiles, USERPROFILE.
#>
[CmdletBinding()]
param(
  [Alias("h")]
  [switch]$Help,
  [string[]]$Users = @(),
  [string[]]$ConfigFiles = @(),
  [switch]$NoOptionalParity,
  [switch]$NoSecretsParity,
  [switch]$NoUserStateParity,
  [switch]$NoSystemParity,
  [switch]$NoAISync,
  [switch]$ReplicaSync,
  [switch]$NoVMSync,
  [switch]$VMSetup,
  [string]$Action = "apply",
  # Set by this file's own re-launch, never by a caller.
  [switch]$Elevated,
  [string]$ParamsJson = "",
  [Parameter(ValueFromRemainingArguments = $true)]
  [string[]]$RemainingArgs = @()
)

$ErrorActionPreference = "Stop"

$repoRoot = (Resolve-Path -Path (Join-Path -Path $PSScriptRoot -ChildPath "..\..\..")).Path

if ($ParamsJson -and (Test-Path $ParamsJson)) {
  $p = Get-Content $ParamsJson -Raw | ConvertFrom-Json
  $Users = [string[]]$p.Users
  $ConfigFiles = [string[]]$p.ConfigFiles
  $NoOptionalParity = [bool]$p.NoOptionalParity
  $NoSecretsParity = [bool]$p.NoSecretsParity
  $NoUserStateParity = [bool]$p.NoUserStateParity
  $NoSystemParity = [bool]$p.NoSystemParity
  $NoAISync = [bool]$p.NoAISync
  $ReplicaSync = [bool]$p.ReplicaSync
  $NoVMSync = [bool]$p.NoVMSync
  $VMSetup = [bool]$p.VMSetup
  $Elevated = $true
}

switch ($Action) {
  "apply" {
  }
  "health-check" {
    # WHY no command call: health-check reads df, curl, sops, and the Nix store,
    # none of which this host provides, so claiming a result would be a lie.
    Write-Output "health-check is not yet implemented for Windows; exiting 0"
    exit 0
  }
  "audit-store" {
    # WHY no command call: the store audit reports on the Nix store, which this
    # host does not have.
    Write-Output "audit-store is not yet implemented for Windows; exiting 0"
    exit 0
  }
  "status" {
    # WHY the handover: status is the Python command's, and it exits with the
    # status the Python command returned.
    . (Join-Path -Path $repoRoot -ChildPath "src\scripts\lib\python-handover.ps1")
    Invoke-NucleusPythonHandover -Command 'status' -Module 'nucleus_apply' -RepoRoot $repoRoot -Arguments (@('status') + @($RemainingArgs))
  }
  default {
    Write-Error "Unknown action '$Action'. Valid actions: apply, status, health-check, audit-store."
    exit 1
  }
}
if ($Help) { Get-Help $PSCommandPath -Detailed; return }

# WHY: the privilege probe and the RunAs re-launch run before any state change,
#   so an unelevated apply cannot write anything first.
$isAdmin = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if ($isAdmin -and -not $Elevated) {
  Write-Error "This script must not be run as Administrator. Run as a regular user (elevation is managed internally when needed)."
  exit 1
}

if (-not $Elevated) {
  $params = @{
    Users             = $Users
    ConfigFiles       = $ConfigFiles
    NoOptionalParity  = $NoOptionalParity
    NoSecretsParity   = $NoSecretsParity
    NoUserStateParity = $NoUserStateParity
    NoSystemParity    = $NoSystemParity
    NoAISync          = $NoAISync
    ReplicaSync       = $ReplicaSync
    NoVMSync          = $NoVMSync
    VMSetup           = $VMSetup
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

$env:NUCLEUS_REPO_ROOT = $repoRoot
$env:NUCLEUS_HOST = "Windows"

# WHY Machine scope: services, scheduled tasks, and new shells resolve the
# checkout without inheriting this process's environment.
$existingRoot = [Environment]::GetEnvironmentVariable("NUCLEUS_REPO_ROOT", "Machine")
if ($existingRoot -ne $repoRoot) {
  [Environment]::SetEnvironmentVariable("NUCLEUS_REPO_ROOT", $repoRoot, "Machine")
  Write-Output "apply: set NUCLEUS_REPO_ROOT=$repoRoot (Machine scope)"
  if ($null -ne [Environment]::GetEnvironmentVariable("NUCLEUS_REPO_ROOT", "User")) {
    [Environment]::SetEnvironmentVariable("NUCLEUS_REPO_ROOT", $null, "User")
  }
}

# The switches become the Python command's flags; every value is passed as its
# own argument so a username with a space cannot split into two.
$applyArguments = @()
foreach ($user in $Users) { $applyArguments += @('--user', $user) }
foreach ($configFile in $ConfigFiles) { $applyArguments += @('--config-file', $configFile) }
foreach ($flag in @(
    @($NoOptionalParity, '--no-optional-parity'),
    @($NoSecretsParity, '--no-secrets-parity'),
    @($NoUserStateParity, '--no-user-state-parity'),
    @($NoSystemParity, '--no-system-parity'),
    @($NoAISync, '--no-ai-sync'),
    @($ReplicaSync, '--replica-sync'),
    @($NoVMSync, '--no-vm-sync'),
    @($VMSetup, '--vm-setup'))) {
  if ($flag[0]) { $applyArguments += $flag[1] }
}

. (Join-Path -Path $repoRoot -ChildPath "src\scripts\lib\python-handover.ps1")
$srcDir = Join-Path -Path $repoRoot -ChildPath "src"
$code = @(
  'import sys'
  'sys.path.insert(0, sys.argv[1])'
  'from nucleus import Invocation'
  'from nucleus_windows.apply import main'
  'raise SystemExit(main(Invocation("apply", tuple(sys.argv[2:]), frozenset(), {})))'
) -join "`n"

$python = Find-NucleusPythonInterpreter
if ($null -ne $python) {
  & $python -c $code $srcDir @applyArguments
  exit $LASTEXITCODE
}

# WHY the uv path runs python and not `nucleus apply`: the POSIX apply is a
# different command, and asking it to converge a Windows host would fail on the
# first root it resolves.
# check-suppress:suppression_doc: probing for uv; an absent uv is expected and handled by the explicit error below
$uv = Get-Command uv -CommandType Application -ErrorAction SilentlyContinue |
  Select-Object -First 1
if ($uv) {
  & $uv.Source run --locked --project $repoRoot python -c $code $srcDir @applyArguments
  exit $LASTEXITCODE
}

Write-Error "apply: error: the Windows apply needs Python 3.14 or newer, and uv is not available either." -ErrorAction Continue
Write-Error "hint: install Python 3.14 or uv, then re-run this script." -ErrorAction Continue
exit 1
