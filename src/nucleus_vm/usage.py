"""The usage text ``nucleus vm`` prints, byte-identical to the shell's.

``usage_std`` in ``src/scripts/lib/lib.sh`` wrote the first line from
``basename "$0"`` and the subcommand blocks after it; the provisioned command
reached ``scripts/vm.sh``, so that is the name the port prints. ``--help``
writes the text on stdout, and a caller mistake repeats it on stderr.
"""

import sys
from typing import TextIO

"""Public API of this module."""
__all__ = ("TEXT", "write")

"""The usage text, exactly as ``scripts/vm.sh`` printed it."""
TEXT = """usage: nucleus vm setup|sync|build-system|list|status|start|stop|upgrade|reset|android-config|inject|gc|resize|pack|unpack [vm...] [options]
  sync [vm...]             Refresh VM config (scripts, UTM plists, virsh define).
                          Non-destructive; runs automatically after nucleus-apply.
  build-system <type>      Build/rebuild the type-scoped system image (src/<type>/system image.qcow2).
  setup [vm...]            Full provision: config sync + image build + disk/bundle setup.
  inject <vm>              Re-run in-place disk injection for one VM; --force recreates the data disk (destructive).
  list                     List all VMs from manifest with runtime status.
  status [vm...]           Show runtime status of specified VMs (all if omitted).
  start <vm>               Start a VM.
  stop <vm>                Stop a VM.
  upgrade <vm>             Re-download+replace OS image (Android only; error for others).
  reset <vm>               Factory-reset VM user state (Android only; error for others).
  android-config <vm>      Android post-provision: GApps sideload, ADB keys, Magisk, fake Wi-Fi.
                           Run without flags to print the manual workflow.
  resize <vm> <size>       Grow-only resize of the writable disk (data/<vm>.qcow2)
                          to an explicit size (e.g. 64GB). Pass --allow-shrink to
                          shrink instead.
  gc                       Remove stale VM artifacts (non-provisioned VMs, disks, markers,
                          descriptors). Default GC preserves disabled VM entries and every
                          manifest-referenced image (type system images, Android system/GSI/
                          userdata); pass --gc-disabled to clear disabled entries too.
                          Pass --gc-data to also GC data/ writable disks.
  pack                     Strip trivially regenerable artifacts (UTM bundles, generated
                          start/stop scripts, and src/<type>/Packer/ + stale dot-dirs) so
                          the tree can be copied as-is to another host. Dry-run by default;
                          pass --force to perform. Refuses while any VM is running.
  unpack                   Regenerate per-platform VM artifacts (start/stop scripts +
                          pack/unpack wrappers, UTM bundles, libvirt domains) from the
                          <id>.vm.json descriptors in the VM directory. Complements
                          pack: run it on the target host after copying a packed tree.
                          Requires the target's nucleus config applied (provides the
                          Nix-rendered plist/domain templates); data files are consumed
                          as-is. Pass --dry-run to preview.

  --dry-run                     Print planned actions without executing (default: off).
  --accept-gsi-license          Accept the GSI license for Android GSI downloads.
  --no-accept-gsi-license       Do not accept the GSI license (default).
  --windows-iso PATH            Path to the Windows 11 ISO.
  --windows-iso-source S        ISO auto-resolution: auto|url|mido (default: auto).
  --windows-iso-retries N       Retry attempts for network downloads (default: 0).
  --headful|--no-headful        Run guest builds with visible GUI (--headful) or
                                headless (--no-headful, default).
  --accelerator A               QEMU accelerator override (hvf|kvm|tcg).
  --gc|--no-gc                  Run GC after setup (default: --no-gc).
  --gc-disabled|--no-gc-disabled  Also clear disabled VM entries during GC
                                (default: --no-gc-disabled).
  --gc-data|--no-gc-data        Also GC data/ writable disks during GC
                                (default: --no-gc-data).
  --force                       Recreate invalid data disks during setup, and
                                perform pack removals (default: off; invalid disks
                                are skipped with a pointer to 'nucleus-vm reset <vm>').
  --allow-shrink                Allow shrinking during resize (default: off).
  --vm-dir-override PATH        Override the default ~/virtual machines path.
  --mido-patch-file PATH        Override runtime Mido patch file path.
  --mido-script PATH            Override the Mido script path.
  --json                        Machine-readable JSON output (list, status).
  --repo-root PATH              Override the repository root path.
  -h|--help                     Show usage.

Android android-config flags (after VM name; omit all flags to print the manual):
  --gapps               Sideload MindTheGapps in recovery (enter fastboot first; tap Install anyway when prompted).
  --adb-keys            Install host ~/.android/adbkey.pub into guest adb_keys.
  --magisk              Install Magisk on booted Lineage (patch boot, flash, Magisk su).
  --root                Enable rooted debugging (dev options, persist.sys.root_access).
  --fake-wifi           Create wlan0 via virt_wifi on eth0 (requires Magisk).
  --fake-wifi-revert    Remove persisted fake Wi-Fi and restore eth0.
"""


def write(stream: TextIO | None = None) -> None:
    """Write the usage text to ``stream``, stdout by default."""
    (sys.stdout if stream is None else stream).write(TEXT)
