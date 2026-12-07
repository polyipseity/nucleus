"""The provision marker: what a guest disk was last built from.

``vm_provision_fingerprint`` in the shell hashed three things together: every file
under the guest's config directory, the manifest fields that shape the guest, and
the credentials fingerprint. A marker records that hash beside the disk so a later
run can tell whether the disk still matches its inputs.
"""

import hashlib
import json
from pathlib import Path

from nucleus_vm.credentials import Credentials
from nucleus_vm.manifest import Vm

"""Public API of this module."""
__all__ = ("fingerprint", "marker_for", "matches", "refresh")

"""The suffix appended to a disk path to name its marker."""
_SUFFIX = ".vm-provision-sha256"


def marker_for(disk: Path) -> Path:
    """Return the marker path recorded beside ``disk``."""
    return disk.with_name(disk.name + _SUFFIX)


def fingerprint(vm: Vm, vms_dir: Path, credentials: Credentials) -> str:
    """Hash everything that decides what a guest disk contains.

    The manifest fields are the ones the shell selected, in the shell's order, so
    a marker written by either side compares equal.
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
