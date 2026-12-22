"""The deterministic identity and hardware profile of each guest.

A guest's UUID and MAC address are derived from its id, so two hosts render the
same machine and a re-apply never renumbers one. The arch, machine, and UEFI
choice follow from the type, and the descriptor writer in
:mod:`nucleus_vm.descriptor` is the only consumer.
"""

import hashlib
import platform
from collections.abc import Sequence
from typing import cast

from nucleus.core import jsonio
from nucleus_vm import console, manifest

"""Public API of this module."""
__all__ = (
    "arch_suffix",
    "derive_arch",
    "derive_machine",
    "derive_uefi",
    "mac_address",
    "uuid",
)


def _sha256(text: str) -> str:
    """Return the hex SHA-256 of ``text``."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def uuid(vm_id: str) -> str:
    """Return the deterministic 8-4-4-4-12 UUID for ``vm_id``.

    This mirrors ``mkUuid`` in ``src/nucleus_macos/host/vms.nix``, so the Nix and
    Python sides name the same machine.
    """
    digest = _sha256(vm_id)
    return "-".join(
        (digest[0:8], digest[8:12], digest[12:16], digest[16:20], digest[20:32])
    )


def mac_address(vm_id: str, prefix: str) -> str:
    """Return the deterministic MAC address for ``vm_id`` under ``prefix``.

    Raises:
        VmError: When the prefix is empty, because a guest without one would
            take an address that collides with another.
    """
    if not prefix:
        raise console.VmError(f"VM {vm_id!r} has no macAddressPrefix")
    digest = _sha256(f"mac:{vm_id}")
    octets = [digest[index : index + 2] for index in range(0, 10, 2)]
    return ":".join((prefix, *octets))


def derive_arch(vm_type: str, machine: str | None = None) -> str:
    """Return the architecture ``vm_type`` runs on.

    A type that names its architecture (``arm64`` or ``aarch64``) runs that;
    Android is always aarch64 and Windows always x86_64; every other type
    follows the host, which ``machine`` names so a test needs no real host.
    """
    lowered = vm_type.lower()
    if "arm64" in lowered or "aarch64" in lowered:
        return "aarch64"
    if vm_type == "Android":
        return "aarch64"
    if vm_type == "Windows":
        return "x86_64"
    host = platform.machine() if machine is None else machine
    return "aarch64" if host in {"arm64", "aarch64"} else "x86_64"


def arch_suffix(vm: manifest.Vm) -> str:
    """Return the recovery asset suffix this guest's architecture needs."""
    return "arm64only" if derive_arch(vm.type) == "aarch64" else "x86_64"


def derive_machine(arch: str) -> str:
    """Return the QEMU machine type an architecture needs."""
    return "q35" if arch == "x86_64" else "virt"


def derive_uefi(vm_type: str, arch: str) -> bool:
    """Return whether the guest boots through UEFI.

    Every non-Windows aarch64 guest does; Windows brings its own firmware.
    """
    return vm_type != "Windows" and arch == "aarch64"


def disks(vm: manifest.Vm) -> tuple[dict[str, str], ...]:
    """Return the descriptor disk entries for ``vm``.

    Raises:
        VmError: When an Android entry does not declare the images it needs.
    """
    if vm.type != "Android":
        return (
            {"role": "system", "path": f"src/{vm.type}/system image.qcow2"},
            {"role": "data", "path": f"data/{vm.id}.qcow2"},
        )
    block = vm.block
    if block is None:
        raise console.VmError(f"{vm.id} declares no Android block")
    entries = [
        {
            "role": "system",
            "path": f"src/{vm.type}/{_text(block.get('systemImage'), vm.id, 'systemImage')}",
        }
    ]
    if block.get("gsiUrl") is not None:
        entries.append(
            {
                "role": "gsi",
                "path": f"src/{vm.type}/{_text(block.get('gsiImage'), vm.id, 'gsiImage')}",
            }
        )
    entries.append({"role": "userdata", "path": f"data/{vm.id}.qcow2"})
    return tuple(entries)


def _text(value: object, vm_id: str, field: str) -> str:
    """Return ``value`` as a string.

    Raises:
        VmError: When the field is missing, so a descriptor never names an empty
            path.
    """
    if not isinstance(value, str) or not value:
        raise console.VmError(f"{vm_id}.Android.{field} must be a non-empty string")
    return value


def type_block(vm: manifest.Vm) -> dict[str, jsonio.JSON]:
    """Return the per-type block a descriptor carries, keyed by the type name."""
    block = vm.block
    return {} if block is None else {vm.type: cast("dict[str, jsonio.JSON]", block)}


def mac_prefix(vm: manifest.Vm) -> str:
    """Return the manifest MAC prefix or abandon the run."""
    if not vm.mac_address_prefix:
        raise console.VmError(
            f"VM {vm.id!r} lacks macAddressPrefix in the manifest; every managed "
            "VM must have a deterministic MAC"
        )
    return vm.mac_address_prefix


def ordered(vms: Sequence[manifest.Vm]) -> tuple[manifest.Vm, ...]:
    """Return ``vms`` in manifest order, which the descriptors follow."""
    return tuple(vms)
