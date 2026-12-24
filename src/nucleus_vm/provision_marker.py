"""The provision marker: what a guest disk was last built from.

The fingerprint hashes three things together: every file under the guest's
config directory, the manifest fields that shape the guest, and the credentials
fingerprint. A marker records that hash beside the disk so a later run can tell
whether the disk still matches its inputs.
"""

import hashlib
import json
from pathlib import Path

from nucleus_vm import console, windows_iso
from nucleus_vm.credentials import Credentials
from nucleus_vm.manifest import Vm
from nucleus_vm.options import Options

"""Public API of this module."""
__all__ = (
    "fingerprint",
    "marker_for",
    "matches",
    "refresh",
    "type_fingerprint",
    "type_marker_for",
)

"""The suffix a type-scoped config marker carries in its source directory."""
_TYPE_SUFFIX = ".vm-type-config-sha256"

"""The per-type config files each image bakes in, relative to the source dir."""
_TYPE_INPUTS = {
    "NixOS": ("base-guest.nix",),
    "Windows": ("Autounattend.xml", "packer.pkr.hcl"),
    "macOS": ("packer.pkr.hcl",),
}

"""The subdirectories of a type source directory whose files also shape it."""
_TYPE_DIRS = {
    "NixOS": ("disk-image", "formats"),
    "Windows": ("patches",),
    "macOS": (),
}

"""The suffix appended to a disk path to name its marker."""
_SUFFIX = ".vm-provision-sha256"


def marker_for(disk: Path) -> Path:
    """Return the marker path recorded beside ``disk``."""
    return disk.with_name(disk.name + _SUFFIX)


def fingerprint(vm: Vm, vms_dir: Path, credentials: Credentials) -> str:
    """Hash everything that decides what a guest disk contains.

    The selected manifest fields are serialized in a fixed compact order, so
    markers compare equal across runs.
    """
    digest = hashlib.sha256()
    guest_dir = vms_dir / "guests" / vm.id
    if guest_dir.is_dir():
        for path in sorted(p for p in guest_dir.rglob("*") if p.is_file()):
            digest.update(path.read_bytes())
    selected = {
        "hostname": vm.document.get("hostname"),
        "shareDevDir": vm.document.get("shareDevDir"),
        "portForwards": [
            {"guestPort": forward.guest_port, "hostPort": forward.host_port}
            for forward in vm.port_forwards
        ],
    }
    digest.update(json.dumps(selected, separators=(",", ":")).encode())
    digest.update(f"{credentials.fingerprint}\n".encode())
    return digest.hexdigest()


def matches(marker: Path, expected: str) -> bool:
    """Return whether ``marker`` already records ``expected``."""
    if not marker.is_file():
        return False
    return marker.read_text().strip() == expected


def refresh(marker: Path, expected: str) -> None:
    """Record ``expected`` in ``marker``."""
    marker.write_text(f"{expected}\n")


def type_marker_for(type_src: Path, vm_type: str) -> Path:
    """Return the marker recording what a type's system image was built from."""
    return type_src / f"{vm_type}{_TYPE_SUFFIX}"


def type_fingerprint(
    vms_dir: Path,
    vm_type: str,
    *,
    credentials: Credentials | None,
    vm: Vm,
    options: Options,
) -> str:
    """Hash the config inputs a type image bakes in.

    NixOS builds an identity-free image, so only its config counts. Windows and
    macOS bake guest identity in, so the credential hash counts too. Windows
    also hashes the ISO resolution inputs and the Mido script and patch bytes.
    """
    if vm_type not in _TYPE_INPUTS:
        raise console.VmError(
            f"no type-config fingerprint definition for VM type: {vm_type}"
        )
    digest = hashlib.sha256()
    type_src = vms_dir / vm_type
    for name in _TYPE_INPUTS[vm_type]:
        path = type_src / name
        if path.is_file():
            digest.update(path.read_bytes())
    for name in _TYPE_DIRS[vm_type]:
        directory = type_src / name
        if directory.is_dir():
            for path in sorted(p for p in directory.rglob("*") if p.is_file()):
                digest.update(path.read_bytes())
    flake_lock = vms_dir.parent / "flake.lock"
    if flake_lock.is_file():
        digest.update(flake_lock.read_bytes())
    if vm_type != "NixOS":
        if credentials is None:
            raise console.VmError(
                f"guest credentials not resolved; cannot fingerprint the {vm_type} image"
            )
        digest.update(f"{credentials.fingerprint}\n".encode())
    if vm_type == "Windows":
        selection = {
            "isoUrl": windows_iso.windows_iso_url(vm),
            "source": options.windows_iso_source,
            "retries": options.windows_iso_retries,
            "windowsIso": options.windows_iso,
        }
        digest.update(b"windows-iso\0")
        digest.update(
            json.dumps(selection, sort_keys=True, separators=(",", ":")).encode()
        )
        repo_root = vms_dir.parent.parent
        script = windows_iso.mido_script_path(repo_root, options)
        digest.update(b"\nmido-script\0")
        if script.is_file():
            digest.update(script.read_bytes())
        patch = windows_iso.mido_patch_path(vms_dir, options)
        digest.update(b"\nmido-patch\0")
        if patch.is_file():
            digest.update(patch.read_bytes())
    return digest.hexdigest()
