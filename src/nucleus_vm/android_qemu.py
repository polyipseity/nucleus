"""The QEMU command line the Windows Android guest starts with.

The guest is aarch64, so no accelerator on an x86_64 host can run it: the machine
is ``virt`` with TCG. The system overlay and the userdata disk are QCOW2 under
``data/``, the optional GSI payload stays read-only under ``src/Android/``, and
the UEFI variables are a per-guest writable file under ``data/``. They are
per-guest because a shared firmware directory would corrupt them when two guests
start together.

``vm setup`` no longer renders this guest's start script from a template: the
argument list was the only thing that script held, so it is a list here and
``vm start`` replaces itself with QEMU, exactly as it does for every other host
backend.
"""

import shutil
from pathlib import Path

from nucleus_vm import console, manifest, qemu_windows, sizes

"""Public API of this module."""
__all__ = ("arguments",)

"""The writable-disk directory below the VM directory."""
_DATA = "data"

"""The per-type source directory below the VM directory."""
_SRC = "src"

"""The guest payload directory the read-only GSI image lives under."""
_ANDROID = "Android"

"""The QEMU binary the Windows Android guest runs under."""
_QEMU = "qemu-system-aarch64.exe"

"""The tool whose directory names the firmware, when the package splits them."""
_QEMU_IMG = "qemu-img.exe"

"""The UEFI firmware image the guest boots from."""
_FIRMWARE = "edk2-aarch64-code.fd"

"""The kernel arguments the Android guest is booted with."""
_APPEND = "androidboot.hardware=android_x86_64 androidboot.selinux=permissive"


def arguments(vm: manifest.Vm, *, vm_dir: Path) -> tuple[str, ...]:
    """Return the full QEMU argv for ``vm``, the binary first.

    Raises:
        VmError: When QEMU is not on ``PATH``, an Android image field is not a
            string, or a required disk image is absent.
    """
    qemu = shutil.which(_QEMU)
    if qemu is None:
        console.error(f"{_QEMU} is required but was not found in PATH")
    block = _block(vm)
    data = vm_dir / _DATA
    system = data / f"{vm.id} (system).qcow2"
    userdata = data / _text(block, "userdataImage", vm)
    nvram = data / f"{vm.id} (nvram).fd"
    for image in (system, userdata, nvram):
        if not image.is_file():
            console.error(f"required disk image not found: {image}")
    # WHY the firmware comes from qemu-img's directory when it exists: a package
    # manager that shims qemu-system puts the real executable in a versioned
    # tree, while the firmware sits beside qemu-img in the standard installation
    # layout the guest was set up against.
    qemu_img = shutil.which(_QEMU_IMG)
    firmware_dir = Path(qemu_img or qemu).parent
    return (
        qemu,
        "-machine",
        "virt",
        "-accel",
        "tcg",
        "-cpu",
        "max",
        "-smp",
        str(vm.cpus),
        "-m",
        str(sizes.parse_size(vm.ram)),
        "-drive",
        f"if=pflash,format=raw,readonly=on,file={firmware_dir / _FIRMWARE}",
        "-drive",
        f"if=pflash,format=raw,file={nvram}",
        "-drive",
        f"file={system},format=qcow2,if=none,id=drive-system",
        "-device",
        "virtio-blk-pci,drive=drive-system",
        "-drive",
        f"file={userdata},format=qcow2,if=none,id=drive-userdata",
        "-device",
        "virtio-blk-pci,drive=drive-userdata",
        *_gsi_arguments(vm_dir / _SRC / _ANDROID / _text(block, "gsiImage", vm)),
        "-netdev",
        f"user,id=net0,{qemu_windows.hostfwds(vm)}",
        "-device",
        "virtio-net-pci,netdev=net0",
        "-device",
        "virtio-gpu-pci",
        "-display",
        "gtk",
        "-device",
        "usb-tablet",
        "-device",
        "qemu-xhci",
        "-append",
        _APPEND,
    )


def _gsi_arguments(gsi: Path) -> tuple[str, ...]:
    """Return the read-only GSI disk arguments, or nothing when the payload is absent.

    The payload is only needed to reinstall from LineageOS recovery, so a guest
    without it still boots to system.
    """
    if not gsi.is_file():
        return ()
    return (
        "-drive",
        f"file={gsi},format=raw,readonly=on,if=none,id=drive-gsi",
        "-device",
        "virtio-blk-pci,drive=drive-gsi",
    )


def _block(vm: manifest.Vm) -> manifest.Document:
    """Return the Android block ``vm`` declares, or abandon the run.

    Raises:
        VmError: When the guest declares no Android block.
    """
    block = vm.block
    if block is None:
        raise console.VmError(f"{vm.id} declares no Android block")
    return block


def _text(block: manifest.Document, field: str, vm: manifest.Vm) -> str:
    """Return the Android block field ``field``, or abandon the run naming it.

    Raises:
        VmError: When the field is not a string.
    """
    value = block.get(field)
    if not isinstance(value, str):
        raise console.VmError(f"{vm.id}.Android.{field} must be a string")
    return value
