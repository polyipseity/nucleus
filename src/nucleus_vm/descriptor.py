"""Write the per-guest descriptor the generated scripts and unpack read.

The descriptor is the one rendered artifact that survives a fresh tree: it
carries the manifest fields, the derived identity, the disk roles, and the
per-type block, so a later ``unpack`` renders from the packed source rather than
from a manifest that may have moved on.

Every manifest guest gets one, enabled or disabled, because the start and stop
scripts serve disabled guests too.
"""

from collections.abc import Sequence
from pathlib import Path

from nucleus.core import jsonio
from nucleus_vm import console, files, identity, manifest

"""Public API of this module."""
__all__ = ("build", "path_for", "write_all")

"""The schema a descriptor points at, relative to the repository root."""
_SCHEMA = "src/nucleus_vm/manifests/vm-descriptor.schema.json"

"""The value ``createdBy`` carries, which identifies the writer."""
_CREATED_BY = "nucleus vm"


def path_for(vm_dir: Path, vm_id: str) -> Path:
    """Return the descriptor path for ``vm_id``."""
    return vm_dir / f"{vm_id}.vm.json"


def build(
    vm: manifest.Vm,
    *,
    schema: str,
    machine: str | None = None,
) -> dict[str, jsonio.JSON]:
    """Return the descriptor document for ``vm``.

    Raises:
        VmError: When the manifest entry lacks an identity field, so no
            descriptor is written with a guessed value.
    """
    arch = identity.derive_arch(vm.type, machine)
    document: dict[str, jsonio.JSON] = {
        "$schema": schema,
        "id": vm.id,
        "name": vm.name,
        "type": vm.type,
        "enabled": vm.enabled,
        "cpus": vm.cpus,
        "ram": vm.ram,
        "diskSize": vm.disk_size,
        "portForwards": [
            {"guestPort": forward.guest_port, "hostPort": forward.host_port}
            for forward in vm.port_forwards
        ],
        "uuid": identity.uuid(vm.id),
        "mac": identity.mac_address(vm.id, identity.mac_prefix(vm)),
        "arch": arch,
        "machine": identity.derive_machine(arch),
        "uefi": identity.derive_uefi(vm.type, arch),
        "disks": list(identity.disks(vm)),
        "createdBy": _CREATED_BY,
    }
    block = identity.type_block(vm)
    if block:
        document[vm.type] = block[vm.type]
    return document


def write_all(
    vms: Sequence[manifest.Vm],
    vm_dir: Path,
    repo_root: Path,
    *,
    dry_run: bool,
    machine: str | None = None,
) -> tuple[Path, ...]:
    """Write one descriptor per guest, returning the paths written.

    Each write is atomic and skipped when the content is unchanged, so a
    re-apply does not rewrite the whole tree.
    """
    schema = str(repo_root / _SCHEMA)
    written: list[Path] = []
    for vm in vms:
        path = path_for(vm_dir, vm.id)
        document = build(vm, schema=schema, machine=machine)
        text = jsonio.dumps(document) + "\n"
        if dry_run:
            console.say(f"dry run: write VM descriptor: {path}")
            written.append(path)
            continue
        files.write_if_changed(path, text, 0o644, dry_run=False)
        written.append(path)
    return tuple(written)
