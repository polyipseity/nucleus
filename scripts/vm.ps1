<#
.SYNOPSIS
  Unified VM management for Windows.

.DESCRIPTION
  Subcommands: setup, sync, build-system, list, status, start, stop, upgrade, reset, android-config, inject, resize, gc, pack, unpack.

  setup:   Full provision, delegating to Invoke-VMSetup.ps1 (phase 1 Packer build,
           phase 2 QEMU start scripts + disk images).
  sync:    Refresh VM config (descriptors, start/stop scripts). Non-destructive.
  build-system: Build/rebuild a single type's system image (src/<type>/system image.qcow2).
  inject:   Re-run in-place disk injection for one VM (--force recreates the data disk; destructive).
  list:    List VMs from the manifest.
  status:  Show VM configuration (same as list with more detail).
  reset:   Factory-reset an Android VM userdata disk (data/<id>.qcow2).
  android-config: Android post-provision (recovery, GApps, ADB keys, Magisk, root, fake Wi-Fi).
    Flags (after VM name; omit all flags to print the manual):
      --gapps               Sideload MindTheGapps in recovery (enter fastboot first).
      --adb-keys            Install host ~/.android/adbkey.pub into guest adb_keys.
      --magisk              Install Magisk on booted Lineage (patch boot, flash, Magisk su).
      --root                Enable rooted debugging (dev options, persist.sys.root_access).
      --fake-wifi           Create wlan0 via virt_wifi on eth0 (requires Magisk su).
      --fake-wifi-revert    Remove persisted fake Wi-Fi and restore eth0.
  resize:  Grow-only resize of the writable disk (data/<id>.qcow2); pass --allow-shrink to shrink.
  gc:      Remove stale VM artifacts. Default GC preserves disabled VM entries; pass
           --gc-disabled to clear them too.
  pack:    Strip trivially regenerable artifacts so the tree copies as-is to another
           host. Dry-run by default; pass --force to perform. Refuses while any VM runs.
  unpack:  Regenerate per-platform VM artifacts from the <id>.vm.json descriptors after
           copying a packed tree here. Pass --dry-run to preview.

  General flags:
    --accept-gsi-license      Accept the Android GSI license.
    --no-accept-gsi-license   Do not accept the Android GSI license (default).

.PARAMETER Action
  The operation to perform: setup, sync, build-system, list, status, start, stop, upgrade, reset, android-config, inject, resize, gc, pack, unpack.

.NOTES
  Environment variables: NUCLEUS_REPO_ROOT.
  Exit codes: 0 on success; 1 on failure.
#>

[CmdletBinding(PositionalBinding = $false)]
param(
  [ValidateSet('setup', 'sync', 'build-system', 'list', 'status', 'start', 'stop', 'upgrade', 'reset', 'android-config', 'inject', 'resize', 'gc', 'pack', 'unpack')]
  [string]$Action,

  [Parameter(ValueFromRemainingArguments = $true)]
  [string[]]$SubcommandArgs = @(),

  [Alias("h")]
  [switch]$Help,

  [Alias('windows-iso')]
  [string]$WindowsIso,

  [Alias('windows-iso-source')]
  [string]$WindowsIsoSource,

  [Alias('windows-iso-retries')]
  [string]$WindowsIsoRetries,

  [string]$Accelerator,

  [Alias('vm-dir-override')]
  [string]$VmDirOverride,

  [Alias('mido-patch-file')]
  [string]$MidoPatchFile,

  [Alias('mido-script')]
  [string]$MidoScript,

  [string]$RepoRoot,

  [switch]$Json,

  [Alias('dry-run')]
  [switch]$DryRun,

  [switch]$Gc,

  [Alias('no-gc')]
  [switch]$NoGc,

  [Alias('gc-disabled')]
  [switch]$GcDisabled,

  [Alias('no-gc-disabled')]
  [switch]$NoGcDisabled,

  [Alias('gc-data')]
  [switch]$GcData,

  [Alias('no-gc-data')]
  [switch]$NoGcData,

  [switch]$Force,

  [Alias('allow-shrink')]
  [switch]$AllowShrink,

  [Alias('accept-gsi-license')]
  [switch]$AcceptGsiLicense,

  [Alias('no-accept-gsi-license')]
  [switch]$NoAcceptGsiLicense,

  [switch]$Headful,

  [Alias('no-headful')]
  [switch]$NoHeadful,

  [switch]$Gapps,

  [Alias('adb-keys')]
  [switch]$AdbKeys,

  [switch]$Magisk,

  [switch]$Root,

  [Alias('fake-wifi')]
  [switch]$FakeWifi,

  [Alias('fake-wifi-revert')]
  [switch]$FakeWifiRevert
)
. (Join-Path $PSScriptRoot '..\src\scripts\lib\pwsh-guard.ps1')
Assert-NucleusPowerShell -Minimum '7.0'

$ErrorActionPreference = 'Stop'

if ($Help) {
  Get-Help $PSCommandPath -Detailed
  exit 0
}

# WHY every declared parameter is forwarded rather than re-derived here: the
# command is Python's (nucleus_vm), and scripts/vm.sh is the POSIX twin that
# already passes its arguments straight through. Mirroring that keeps one owner
# of the flag surface and makes the two platforms agree by construction.
$forward = [System.Collections.Generic.List[string]]::new()

if (-not [string]::IsNullOrWhiteSpace($Action)) { $forward.Add($Action) }
foreach ($argument in @($SubcommandArgs)) {
  if (-not [string]::IsNullOrWhiteSpace([string]$argument)) { $forward.Add([string]$argument) }
}

$flagValues = [ordered]@{
  '--windows-iso'          = $WindowsIso
  '--windows-iso-source'   = $WindowsIsoSource
  '--windows-iso-retries'  = $WindowsIsoRetries
  '--accelerator'          = $Accelerator
  '--vm-dir-override'      = $VmDirOverride
  '--mido-patch-file'      = $MidoPatchFile
  '--mido-script'          = $MidoScript
  '--repo-root'            = $RepoRoot
}
foreach ($pair in $flagValues.GetEnumerator()) {
  if (-not [string]::IsNullOrWhiteSpace([string]$pair.Value)) {
    $forward.Add($pair.Key)
    $forward.Add([string]$pair.Value)
  }
}

$switchFlags = [ordered]@{
  '--json'                 = $Json
  '--dry-run'              = $DryRun
  '--gc'                   = $Gc
  '--no-gc'                = $NoGc
  '--gc-disabled'          = $GcDisabled
  '--no-gc-disabled'       = $NoGcDisabled
  '--gc-data'              = $GcData
  '--no-gc-data'           = $NoGcData
  '--force'                = $Force
  '--allow-shrink'         = $AllowShrink
  '--accept-gsi-license'   = $AcceptGsiLicense
  '--no-accept-gsi-license' = $NoAcceptGsiLicense
  '--headful'              = $Headful
  '--no-headful'           = $NoHeadful
  '--gapps'                = $Gapps
  '--adb-keys'             = $AdbKeys
  '--magisk'               = $Magisk
  '--root'                 = $Root
  '--fake-wifi'            = $FakeWifi
  '--fake-wifi-revert'     = $FakeWifiRevert
}
foreach ($pair in $switchFlags.GetEnumerator()) {
  if ($pair.Value) { $forward.Add($pair.Key) }
}

. (Join-Path $PSScriptRoot '..\src\scripts\lib\python-handover.ps1')
Invoke-NucleusPythonHandover -Command 'vm' -Module 'nucleus_vm' -RepoRoot (Split-Path -Parent $PSScriptRoot) -Arguments @($forward)
