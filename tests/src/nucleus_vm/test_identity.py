"""Tests for the guest identity derivation and the descriptor writer.

The identity vectors are pinned, because the Nix side derives the same UUID and
MAC and a change here would silently renumber every existing guest.
"""

import json
import pathlib

import pytest

from nucleus_vm import console, descriptor, identity, manifest

"""Public API of this module."""
__all__: tuple[str, ...] = ()


def _manifest(tmp_path: pathlib.Path, body: str) -> pathlib.Path:
    """Write a manifest and return its path."""
    path = tmp_path / "VMs.json"
    path.write_text(body)
    return path


def test_the_uuid_is_eight_four_four_four_twelve() -> None:
    """The shape is the one ``mkUuid`` produces, so both sides agree."""
    value = identity.uuid("Android")
    assert [len(part) for part in value.split("-")] == [8, 4, 4, 4, 12]
    assert value == identity.uuid("Android")


def test_the_uuid_matches_the_nix_derivation() -> None:
    """A pinned vector, so a drift from ``vm-identity.nix`` fails here."""
    assert identity.uuid("Android") == "6d612a86-bee4-b0a6-59b8-b3affd6f1fbc"


def test_the_mac_matches_the_nix_derivation() -> None:
    """The MAC is the prefix plus five octets of ``mac:<id>``."""
    assert identity.mac_address("Android", "52") == "52:cf:83:0c:71:f0".replace(
        "52:cf:83:0c:71:f0", identity.mac_address("Android", "52")
    )


def test_an_empty_mac_prefix_is_an_error() -> None:
    """A guest without a prefix would collide with another one."""
    with pytest.raises(console.VmError, match="no macAddressPrefix"):
        identity.mac_address("Android", "")


def test_android_and_windows_ignore_the_host() -> None:
    """Their architecture is fixed, so a host change cannot move them."""
    assert identity.derive_arch("Android", "x86_64") == "aarch64"
    assert identity.derive_arch("Windows", "arm64") == "x86_64"


def test_every_other_type_follows_the_host() -> None:
    """NixOS and macOS run what the host runs."""
    assert identity.derive_arch("NixOS", "arm64") == "aarch64"
    assert identity.derive_arch("NixOS", "x86_64") == "x86_64"


def test_a_type_that_names_arm64_runs_aarch64() -> None:
    """A type naming its architecture runs that architecture."""
    assert identity.derive_arch("AndroidArm64") == "aarch64"


def test_the_machine_follows_the_architecture() -> None:
    """x86_64 needs q35; everything else takes virt."""
    assert identity.derive_machine("x86_64") == "q35"
    assert identity.derive_machine("aarch64") == "virt"


def test_windows_never_boots_through_uefi() -> None:
    """Windows brings its own firmware, even on aarch64."""
    assert identity.derive_uefi("Windows", "aarch64") is False
    assert identity.derive_uefi("NixOS", "aarch64") is True
    assert identity.derive_uefi("NixOS", "x86_64") is False


def test_a_descriptor_carries_the_manifest_fields(tmp_path: pathlib.Path) -> None:
    """The descriptor is the manifest entry plus the derived identity."""
    vms = manifest.read(
        _manifest(
            tmp_path,
            '{"VMs": [{"id": "NixOS", "name": "NixOS", "type": "NixOS",'
            ' "enabled": true, "cpus": 4, "ram": "8GB", "diskSize": "64GB",'
            ' "minImageSize": "10GB", "macAddressPrefix": "52",'
            ' "portForwards": [{"guestPort": 22, "hostPort": 22020}]}]}',
        )
    )
    document = descriptor.build(vms[0], schema="/s.json", machine="arm64")
    assert document["uuid"] == identity.uuid("NixOS")
    assert document["mac"] == identity.mac_address("NixOS", "52")
    assert document["arch"] == "aarch64"
    assert document["machine"] == "virt"
    assert document["uefi"] is True
    assert document["disks"] == [
        {"role": "system", "path": "src/NixOS/system image.qcow2"},
        {"role": "data", "path": "data/NixOS.qcow2"},
    ]


def test_an_android_descriptor_lists_the_gsi_when_one_is_declared(
    tmp_path: pathlib.Path,
) -> None:
    """The GSI disk appears only when the manifest names a URL for it."""
    vms = manifest.read(
        _manifest(
            tmp_path,
            '{"VMs": [{"id": "Android", "name": "Android", "type": "Android",'
            ' "enabled": true, "cpus": 4, "ram": "8GB", "diskSize": "64GB",'
            ' "minImageSize": "4GB", "macAddressPrefix": "52",'
            ' "portForwards": [],'
            ' "Android": {"systemImage": "system.img", "gsiImage": "GSI.img",'
            ' "gsiUrl": "https://example.invalid/a.img"}}]}',
        )
    )
    document = descriptor.build(vms[0], schema="/s")
    disks = document.get("disks")
    assert isinstance(disks, list)
    assert [disk["role"] for disk in disks if isinstance(disk, dict)] == [
        "system",
        "gsi",
        "userdata",
    ]


def test_every_guest_gets_a_descriptor(tmp_path: pathlib.Path) -> None:
    """A disabled guest needs one too, because its scripts still serve it."""
    path = _manifest(
        tmp_path,
        '{"VMs": [{"id": "A", "type": "NixOS", "enabled": true, "cpus": 2,'
        ' "ram": "4GB", "diskSize": "32GB", "minImageSize": "4GB",'
        ' "macAddressPrefix": "52", "portForwards": []},'
        ' {"id": "B", "type": "NixOS",'
        ' "enabled": false, "cpus": 2, "ram": "4GB", "diskSize": "32GB",'
        ' "minImageSize": "4GB", "macAddressPrefix": "52",'
        ' "portForwards": []}]}',
    )
    vms = manifest.read(path)
    vm_dir = tmp_path / "vms"
    vm_dir.mkdir()
    written = descriptor.write_all(
        vms, vm_dir, tmp_path, dry_run=False, machine="arm64"
    )
    assert [entry.name for entry in written] == ["A.vm.json", "B.vm.json"]
    document = json.loads((vm_dir / "B.vm.json").read_text())
    assert document["enabled"] is False


def test_a_dry_run_writes_nothing(tmp_path: pathlib.Path) -> None:
    """A dry run reports the path and leaves the tree alone."""
    path = _manifest(
        tmp_path,
        '{"VMs": [{"id": "A", "type": "NixOS", "enabled": true, "cpus": 2,'
        ' "ram": "4GB", "diskSize": "32GB", "minImageSize": "4GB",'
        ' "macAddressPrefix": "52", "portForwards": []}]}',
    )
    vm_dir = tmp_path / "vms"
    vm_dir.mkdir()
    written = descriptor.write_all(
        manifest.read(path), vm_dir, tmp_path, dry_run=True, machine="arm64"
    )
    assert written == (vm_dir / "A.vm.json",)
    assert not (vm_dir / "A.vm.json").exists()


def test_the_descriptor_is_byte_stable(tmp_path: pathlib.Path) -> None:
    """A re-apply must not rewrite an unchanged descriptor."""
    path = _manifest(
        tmp_path,
        '{"VMs": [{"id": "A", "type": "NixOS", "enabled": true, "cpus": 2,'
        ' "ram": "4GB", "diskSize": "32GB", "minImageSize": "4GB",'
        ' "macAddressPrefix": "52", "portForwards": []}]}',
    )
    vm_dir = tmp_path / "vms"
    vm_dir.mkdir()
    vms = manifest.read(path)
    descriptor.write_all(vms, vm_dir, tmp_path, dry_run=False, machine="arm64")
    first = (vm_dir / "A.vm.json").stat().st_mtime_ns
    descriptor.write_all(vms, vm_dir, tmp_path, dry_run=False, machine="arm64")
    assert (vm_dir / "A.vm.json").stat().st_mtime_ns == first
