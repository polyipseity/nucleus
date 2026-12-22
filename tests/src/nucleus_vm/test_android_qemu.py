"""The QEMU command line the Windows Android guest starts with."""

import json
import os
import stat
import sys
from pathlib import Path

import pytest

from nucleus_vm import android_qemu, console, manifest

"""Public API of this test module (empty)."""

__all__: tuple[str, ...] = ()

"""A test that needs a symlinked shim naming the QEMU binary.

WHY win32: the shim models Homebrew's ``qemu-system`` symlink, and creating a
symlink there needs a privilege the runner does not have.
"""
symlinked_shim = pytest.mark.skipif(
    sys.platform == "win32", reason="a symlinked QEMU shim is a POSIX packaging detail"
)


def _guest(root: Path) -> manifest.Vm:
    """Write a manifest holding one Android guest and return its entry."""
    path = root / "VMs.json"
    path.write_text(
        json.dumps(
            {
                "VMs": [
                    {
                        "id": "Android",
                        "name": "Android VM",
                        "type": "Android",
                        "enabled": True,
                        "hosts": ["Windows"],
                        "cpus": 4,
                        "ram": "8GB",
                        "macAddressPrefix": "52",
                        "portForwards": [
                            {"guestPort": 5555, "hostPort": 22040},
                            {"guestPort": 5554, "hostPort": 22041},
                        ],
                        "Android": {
                            "userdataImage": "Android.qcow2",
                            "gsiImage": "GSI.img",
                        },
                    }
                ]
            }
        )
        + "\n"
    )
    return manifest.read(path)[0]


def _disks(vm_dir: Path, *, gsi: bool) -> Path:
    """Create the disk files every launch needs, and the GSI payload on request."""
    data = vm_dir / "data"
    data.mkdir(parents=True)
    for name in ("Android (system).qcow2", "Android.qcow2", "Android (nvram).fd"):
        (data / name).write_text("disk")
    if gsi:
        payload = vm_dir / "src" / "Android"
        payload.mkdir(parents=True)
        (payload / "GSI.img").write_text("gsi")
    return vm_dir


def _path(*directories: Path) -> str:
    """Join ``directories`` onto the host's ``PATH``, POSIX ``:`` or Windows ``;``.

    WHY: the separator is an ``os.pathsep`` decision, and only the POSIX one is a
    colon, so a hard-coded colon makes the whole ``PATH`` one directory on Windows.
    """
    return os.pathsep.join(str(directory) for directory in directories)


def _qemu(monkeypatch: pytest.MonkeyPatch, root: Path, *, qemu_img: bool) -> Path:
    """Put a QEMU stub first on ``PATH`` and return the directory holding it."""
    bin_dir = root / "bin"
    (bin_dir / "lib").mkdir(parents=True)
    for name in ("qemu-system-aarch64.exe", "qemu-img.exe"):
        if name == "qemu-img.exe" and not qemu_img:
            continue
        stub = bin_dir / name
        stub.write_text("#!/bin/sh\nexit 0\n")
        stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", _path(bin_dir, Path("/usr/bin"), Path("/bin")))
    return bin_dir


def test_the_argv_boots_aarch64_under_tcg(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The guest is emulated, so the machine is virt and the accelerator is tcg."""
    guest = _guest(tmp_path)
    vm_dir = _disks(tmp_path / "virtual machines", gsi=False)
    _qemu(monkeypatch, tmp_path, qemu_img=False)
    argv = android_qemu.arguments(guest, vm_dir=vm_dir)
    assert argv[0].endswith("qemu-system-aarch64.exe")
    assert argv[1:7] == ("-machine", "virt", "-accel", "tcg", "-cpu", "max")
    assert ("-smp", "4") == argv[7:9]
    assert ("-m", "8000000000") == argv[9:11]


def test_the_argv_names_every_disk_and_the_firmware(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The overlays, the userdata disk, and the UEFI variables are the guest's own."""
    guest = _guest(tmp_path)
    vm_dir = _disks(tmp_path / "virtual machines", gsi=False)
    bin_dir = _qemu(monkeypatch, tmp_path, qemu_img=False)
    joined = " ".join(android_qemu.arguments(guest, vm_dir=vm_dir))
    assert f"file={bin_dir / 'edk2-aarch64-code.fd'}" in joined
    assert f"file={vm_dir / 'data' / 'Android (system).qcow2'}" in joined
    assert f"file={vm_dir / 'data' / 'Android.qcow2'}" in joined
    assert f"file={vm_dir / 'data' / 'Android (nvram).fd'}" in joined


@symlinked_shim
def test_the_firmware_comes_from_the_qemu_img_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A split package keeps the firmware beside qemu-img, not the shimmed binary."""
    guest = _guest(tmp_path)
    vm_dir = _disks(tmp_path / "virtual machines", gsi=False)
    bin_dir = _qemu(monkeypatch, tmp_path, qemu_img=True)
    (bin_dir / "qemu-system-aarch64.exe").unlink()
    (bin_dir / "qemu-system-aarch64.exe").symlink_to(bin_dir / "lib" / "qemu-system")
    target = bin_dir / "lib" / "qemu-system"
    target.write_text("#!/bin/sh\nexit 0\n")
    target.chmod(target.stat().st_mode | stat.S_IXUSR)
    joined = " ".join(android_qemu.arguments(guest, vm_dir=vm_dir))
    assert f"file={bin_dir / 'edk2-aarch64-code.fd'}" in joined


def test_the_gsi_payload_is_attached_read_only_when_present(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The payload is only needed to reinstall, so it is optional and never writable."""
    guest = _guest(tmp_path)
    _qemu(monkeypatch, tmp_path, qemu_img=False)
    bare = android_qemu.arguments(guest, vm_dir=_disks(tmp_path / "without", gsi=False))
    assert not any("drive-gsi" in argument for argument in bare)
    full = android_qemu.arguments(guest, vm_dir=_disks(tmp_path / "with", gsi=True))
    joined = " ".join(full)
    assert "drive-gsi" in joined
    assert "format=raw,readonly=on" in joined


def test_every_forward_reaches_the_guest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both forwarded ports are spelled into the user-mode network device."""
    guest = _guest(tmp_path)
    vm_dir = _disks(tmp_path / "virtual machines", gsi=False)
    _qemu(monkeypatch, tmp_path, qemu_img=False)
    argv = android_qemu.arguments(guest, vm_dir=vm_dir)
    assert "user,id=net0,hostfwd=tcp::22040-:5555,hostfwd=tcp::22041-:5554" in argv


@pytest.mark.parametrize(
    "name",
    ["Android (system).qcow2", "Android.qcow2", "Android (nvram).fd"],
)
def test_a_missing_disk_image_is_an_error(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The launch refuses rather than starting a guest with a disk it cannot see."""
    guest = _guest(tmp_path)
    vm_dir = _disks(tmp_path / "virtual machines", gsi=False)
    (vm_dir / "data" / name).unlink()
    _qemu(monkeypatch, tmp_path, qemu_img=False)
    with pytest.raises(console.VmError, match="required disk image not found"):
        android_qemu.arguments(guest, vm_dir=vm_dir)


def test_a_missing_qemu_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A guest cannot start without its hypervisor, so the absence is fatal."""
    guest = _guest(tmp_path)
    vm_dir = _disks(tmp_path / "virtual machines", gsi=False)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    with pytest.raises(console.VmError, match="qemu-system-aarch64.exe"):
        android_qemu.arguments(guest, vm_dir=vm_dir)
