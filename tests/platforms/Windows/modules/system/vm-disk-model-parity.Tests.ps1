<#
.SYNOPSIS
    Verifies Windows-side VM disk-model parity (P8): Invoke-VMSetup.ps1 and
    scripts/vm.ps1 must provision writable data disks as data/<id>.qcow2 qcow2
    overlays over src/<type>/system image.qcow2 (absolute backing path),
    mirroring vm_ensure_data_disk in src/scripts/lib/vm.sh. GC keep-sets,
    grow-only resize, running-VM guards, data preservation, and Android
    standalone userdata must match the POSIX disk model.
.DESCRIPTION
    Static analysis tests (parse files, do not execute).  Enforces the
    disk-model parity invariant established across P7/P8:

    - The writable data disk is data/<id>.qcow2, rendered RELATIVE in
      generated start scripts (templates re-anchor to the tree root first).
    - The type system image is src/<type>/system image.qcow2; the data disk
      backs it directly and is never recreated/refreshed during setup (data
      preservation), with in-place injection on credential drift while the VM
      is stopped.
    - Data disk growth is grow-only (never shrinks below the manifest size).
    - Android userdata is a standalone qcow2 under data/ (no base).
    - GC orphan sweeps never touch the data/ payload.

.NOTES
    Run with: pwsh -NoProfile -Command "Invoke-Pester tests/platforms/Windows/modules/system/vm-disk-model-parity.Tests.ps1 -Passthru"
    Exit codes: 0 on success; 1 on failure
#>

BeforeAll {
  $ErrorActionPreference = "Stop"

  $RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..\..\..\..\..\")
  $InvokeVMSetupPath = Join-Path $RepoRoot "src\platforms\Windows\modules\system\Invoke-VMSetup.ps1"
  $VmPs1Path = Join-Path $RepoRoot "scripts\vm.ps1"
  $VmShLibPath = Join-Path $RepoRoot "src\scripts\lib\vm.sh"
  $GcArtifactsPath = Join-Path $RepoRoot "src\nucleus_gc\artifacts.py"

  # Path variables are read through these closures so PSUseDeclaredVarsMoreThanAssignments
  # sees them used within the BeforeAll scriptblock (It blocks are sibling scopes).
  function Get-VmSetupPs1Content { return Get-Content -Raw -Path $InvokeVMSetupPath }
  function Get-VmPs1Content { return Get-Content -Raw -Path $VmPs1Path }
  function Get-VmShLibContent { return Get-Content -Raw -Path $VmShLibPath }
  function Get-GcArtifactsContent { return Get-Content -Raw -Path $GcArtifactsPath }
}

Describe "Windows VM disk-model parity (P8)" {
  It "GC orphan sweeps src/ always and data/ only with -GcData" {
    $content = Get-VmSetupPs1Content
    $content | Should -Match ([regex]::Escape('Get-ChildItem -LiteralPath $srcDir -Directory'))
    $content | Should -Match ([regex]::Escape('if ($gcDataEnabled -and (Test-Path -LiteralPath $dataDir'))
  }

  It "GC delegates VM-artifact collection to vm.sh gc" {
    # WHY the Python module: nucleus gc is one Python command on every host, so
    # the twin these cases used to read is gone. tests/nucleus_gc/test_artifacts.py
    # pins the behavior; this case keeps the Windows suite's claim about which
    # data/ payload the GC may touch anchored to the surviving implementation.
    $content = Get-GcArtifactsContent

    $content | Should -Match ([regex]::Escape('arguments = [str(script), "gc"]'))
    $content | Should -Match ([regex]::Escape('if data:'))
    $content | Should -Match ([regex]::Escape('arguments.append("--gc-data")'))
    $content | Should -Match ([regex]::Escape('if dry_run:'))
    $content | Should -Not -Match ([regex]::Escape("*.qcow2"))
  }

  It "start-helper renders the runtime disk path relative (data/<id>.qcow2)" {
    (Get-VmSetupPs1Content) | Should -Match ([regex]::Escape('$diskPath = Join-Path ''data'' "$($Vm.id).qcow2"'))
  }

  It "unpack renders the runtime disk path relative (data/<id>.qcow2)" {
    (Get-VmPs1Content) | Should -Match ([regex]::Escape('$diskPath = Join-Path ''data'' "$vmId.qcow2"'))
  }

  It "system image backing path is absolute (Get-VMSystemImagePath)" {
    (Get-VmSetupPs1Content) | Should -Match ([regex]::Escape('Get-VMSystemImagePath -SrcDir $srcDir -Type $vm.type'))
    (Get-VmSetupPs1Content) | Should -Match ([regex]::Escape('& $qemuImg create -f qcow2 -b $backing -F qcow2 $diskPath'))
  }

  It "data disk creation guards against running VMs and preserves existing disks" {
    $content = Get-VmSetupPs1Content
    $content | Should -Match ([regex]::Escape('Test-VMProcessRunning -VmId $vm.id -VmDisplay $vm.name'))
    $content | Should -Match ([regex]::Escape('function Get-VMRunningProcessNameList'))
    $content | Should -Match ([regex]::Escape('data disk already exists: $diskPath'))
    $content | Should -Match ([regex]::Escape('provision drift detected for'))
    $content | Should -Not -Match ([regex]::Escape('adopting missing provision marker for existing data disk'))
    $content | Should -Not -Match ([regex]::Escape('Copy-Item $prebuilt $basePath'))
  }

  It "list/status share the same QEMU running-process probe as sync" {
    $vmPs1 = Get-VmPs1Content
    $vmPs1 | Should -Match ([regex]::Escape('Get-VMRunningProcessNameList'))
    $vmPs1 | Should -Not -Match ([regex]::Escape("Name = 'qemu-system-x86_64w.exe'"))
  }

  It "data disk growth is grow-only via qemu-img resize" {
    $content = Get-VmSetupPs1Content
    $content | Should -Match ([regex]::Escape('Get-VMQcow2VirtualSize -ImagePath $diskPath'))
    $content | Should -Match ([regex]::Escape('$qemuImg resize $diskPath $diskBytes'))
  }

  It "Android userdata is a standalone data/ qcow2 (no base)" {
    (Get-VmSetupPs1Content) | Should -Match ([regex]::Escape('Join-Path -Path $dataDir -ChildPath "$($vm.id).qcow2"'))
  }

  It "Android system overlay is a data/ qcow2 over src/Android/system image.qcow2" {
    $content = Get-VmSetupPs1Content
    $content | Should -Match ([regex]::Escape('Join-Path -Path $dataDir -ChildPath "$($vm.id) (system).qcow2"'))
    $content | Should -Match ([regex]::Escape('& $qemuImg create -f qcow2 -b $systemImage -F qcow2 $systemOverlayPath'))
  }

  It "per-VM UEFI NVRAM is a data/ (nvram).fd seeded once from the firmware vars template" {
    $content = Get-VmSetupPs1Content
    $content | Should -Match ([regex]::Escape('Join-Path -Path $dataDir -ChildPath "$($vm.id) (nvram).fd"'))
    $content | Should -Match ([regex]::Escape('edk2-arm-vars.fd'))
    $content | Should -Match ([regex]::Escape('Copy-Item -LiteralPath $firmwareVarsPath -Destination $nvramImagePath'))
  }

  It "both Android start-script renderers emit the (nvram).fd leaf" {
    (Get-VmSetupPs1Content) | Should -Match ([regex]::Escape('Replace(''__ANDROID_NVRAM_IMAGE__'', "$($Vm.id) (nvram).fd")'))
    (Get-VmPs1Content) | Should -Match ([regex]::Escape('Replace(''__ANDROID_NVRAM_IMAGE__'', "$vmId (nvram).fd")'))
  }

  It "per-VM UEFI NVRAM is a data/ (nvram).fd seeded once from the firmware vars template" {
    $content = Get-VmSetupPs1Content
    $content | Should -Match ([regex]::Escape('Join-Path -Path $dataDir -ChildPath "$($vm.id) (nvram).fd"'))
    $content | Should -Match ([regex]::Escape('edk2-arm-vars.fd'))
    $content | Should -Match ([regex]::Escape('Copy-Item -LiteralPath $firmwareVarsPath -Destination $nvramImagePath'))
  }

  It "both Android start-script renderers emit the (nvram).fd leaf" {
    (Get-VmSetupPs1Content) | Should -Match ([regex]::Escape('Replace(''__ANDROID_NVRAM_IMAGE__'', "$($Vm.id) (nvram).fd")'))
    (Get-VmPs1Content) | Should -Match ([regex]::Escape('Replace(''__ANDROID_NVRAM_IMAGE__'', "$vmId (nvram).fd")'))
  }

  It "pack refuses while a VM runs and retains the data/ payload" {
    $content = Get-VmPs1Content
    $content | Should -Match ([regex]::Escape('Get-VMRunningIdList'))
    $content | Should -Match ([regex]::Escape('payload retained (src, data, descriptors, README)'))
  }

  It "POSIX lib mirrors the relative data/ path and data-disk provisioning" {
    $content = Get-VmShLibContent
    $content | Should -Match ([regex]::Escape('_wss_disk_path="data/${_wss_id}.qcow2"'))
    $content | Should -Match ([regex]::Escape('vm_ensure_data_disk'))
  }

  It "pack.ps1 wrappers propagate exit codes in both renderers" {
    (Get-VmSetupPs1Content) | Should -Match ([regex]::Escape('exit $LASTEXITCODE'))
    (Get-VmPs1Content) | Should -Match ([regex]::Escape('exit $LASTEXITCODE'))
  }
}
