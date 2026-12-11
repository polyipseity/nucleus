"""QEMU on a Windows host: the guest argument list and the host facts it needs.

A Windows guest starts by ``nucleus-vm start``, which replaces itself with QEMU
exactly as it does for the Android guest, so the argument list has one owner
here. Setup once rendered it into ``start-<id>.ps1`` from
``src/vms/templates/start-windows.ps1``, which made a generated copy the only
implementation and let a stale checkout run the old one.
"""

import shutil
from pathlib import Path

from nucleus_vm import console, manifest, sizes

"""Public API of this module."""
__all__ = ("arguments", "host_arch", "hostfwds")

"""The host arch spellings ``platform.machine`` reports, mapped to QEMU's names."""
_ARCHES = {
    "aarch64": "aarch64",
    "amd64": "x86_64",
    "arm64": "aarch64",
    "x86_64": "x86_64",
}

"""The machine type QEMU is given for each arch; ``vm.sh`` chose the same pair."""
_MACHINES = {"aarch64": "virt", "x86_64": "q35"}


def host_arch(machine: str) -> str:
    """Return QEMU's arch name for the ``platform.machine()`` spelling ``machine``.

    ``machine`` is a parameter so a caller supplies the host fact and a test
    needs no real host.

    Raises:
        VmError: When the host arch names no QEMU binary.
    """
    arch = _ARCHES.get(machine.casefold())
    if arch is None:
        console.error(f"no QEMU system binary for host arch {machine}")
    return arch


def arguments(vm: manifest.Vm, *, vm_dir: Path, machine: str) -> tuple[str, ...]:
    """Return the full QEMU argv for the Windows guest ``vm``, the binary first.

    ``machine`` is the ``platform.machine()`` spelling, which selects both the
    binary and the machine type.

    Raises:
        VmError: When the host arch is unknown, QEMU is not on ``PATH``, or the
            guest RAM size is malformed.
    """
    arch = host_arch(machine)
    name = f"qemu-system-{arch}.exe"
    qemu = shutil.which(name)
    if qemu is None:
        console.error(f"{name} is required but was not found in PATH")
    return (
        qemu,
        "-name",
        vm.name,
        "-machine",
        _MACHINES[arch],
        "-cpu",
        "host",
        "-smp",
        str(vm.cpus),
        "-m",
        f"{sizes.parse_size(vm.ram)}B",
        # WHY the disk path is derived here: the rendered script kept it
        # relative to a tree root it could not know, so it had to change
        # directory first. The runner knows the tree, so the guest directory
        # still relocates and no working directory is involved.
        "-drive",
        f"file={vm_dir / 'data' / f'{vm.id}.qcow2'},format=qcow2,if=virtio",
        "-netdev",
        f"user,id=net0,{hostfwds(vm)}",
        "-device",
        "virtio-net-pci,netdev=net0",
        "-vga",
        "std",
        "-display",
        "sdl",
        "-rtc",
        "base=localtime",
        # WHY the pipe names the id: the guest agent's channel is per guest, and
        # the id is what `nucleus-vm stop` matches the running QEMU process by.
        "-chardev",
        f"pipe,id=qga,path=\\\\.\\pipe\\qga-{vm.id}",
        "-device",
        "virtio-serial",
        "-device",
        "virtserialport,chardev=qga,name=org.qemu.guest_agent.0",
        "-usb",
        "-device",
        "usb-tablet",
    )


def hostfwds(vm: manifest.Vm) -> str:
    """Return the QEMU ``hostfwd`` list, derived from the manifest port forwards."""
    return ",".join(
        f"hostfwd=tcp::{forward.host_port}-:{forward.guest_port}"
        for forward in vm.port_forwards
    )
