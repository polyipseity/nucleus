"""Tests for the QEMU argument list a Windows guest starts with.

The list used to be a template rendered by ``nucleus vm setup``, so these tests
are the only place the argument list is pinned: nothing generates a copy of it.
"""

import json
import pathlib

import pytest

from nucleus_vm import console, manifest, qemu_windows

"""Public API of this test module."""
__all__: tuple[str, ...] = ()


def _vm(
    path: pathlib.Path,
    *,
    vm_id: str = "Windows",
    name: str = "Windows VM",
    forwards: str = '[{"guestPort": 22, "hostPort": 22030}]',
) -> manifest.Vm:
    """Return one manifest entry with every field the argument list reads."""
    path.write_text(
        json.dumps(
            {
                "VMs": [
                    {
                        "id": vm_id,
                        "name": name,
                        "type": "Windows",
                        "enabled": True,
                        "hosts": ["Windows"],
                        "cpus": 4,
                        "ram": "8GB",
                        "macAddressPrefix": "52",
                        "portForwards": json.loads(forwards),
                    }
                ]
            }
        )
        + "\n"
    )
    return manifest.read(path)[0]


@pytest.mark.parametrize(
    ("machine", "arch"),
    [
        ("x86_64", "x86_64"),
        ("AMD64", "x86_64"),
        ("arm64", "aarch64"),
        ("ARM64", "aarch64"),
        ("aarch64", "aarch64"),
    ],
)
def test_every_host_spelling_maps_to_a_qemu_arch(machine: str, arch: str) -> None:
    """``platform.machine`` spells the same arch differently on three hosts."""
    assert qemu_windows.host_arch(machine) == arch


def test_an_unknown_host_arch_is_an_error_not_a_default() -> None:
    """A host with no QEMU binary must abandon the run instead of guessing."""
    with pytest.raises(console.VmError, match="no QEMU system binary"):
        qemu_windows.host_arch("riscv64")


def test_the_machine_type_is_the_one_qemu_names(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``q35`` on x86_64 and ``virt`` on aarch64, never the host spelling."""
    vm = _vm(tmp_path / "VMs.json")
    monkeypatch.setattr(qemu_windows.shutil, "which", lambda name: f"/qemu/{name}")
    intel = qemu_windows.arguments(vm, vm_dir=tmp_path / "vms", machine="AMD64")
    arm = qemu_windows.arguments(vm, vm_dir=tmp_path / "vms", machine="arm64")
    assert intel[0] == "/qemu/qemu-system-x86_64.exe"
    assert intel[intel.index("-machine") + 1] == "q35"
    assert arm[0] == "/qemu/qemu-system-aarch64.exe"
    assert arm[arm.index("-machine") + 1] == "virt"


def test_the_argument_list_names_the_guest_and_its_absolute_disk(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The disk path resolves from the VM tree, so no working directory is used."""
    vm = _vm(tmp_path / "VMs.json")
    monkeypatch.setattr(qemu_windows.shutil, "which", lambda name: f"/qemu/{name}")
    argv = qemu_windows.arguments(vm, vm_dir=tmp_path / "vms", machine="AMD64")
    assert argv[argv.index("-name") + 1] == "Windows VM"
    assert argv[argv.index("-smp") + 1] == "4"
    assert argv[argv.index("-m") + 1] == "8000000000B"
    assert argv[argv.index("-drive") + 1] == (
        f"file={tmp_path / 'vms' / 'data' / 'Windows.qcow2'},format=qcow2,if=virtio"
    )


def test_every_manifest_port_forward_becomes_one_hostfwd(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A literal host port would drift; the forwards come from the manifest."""
    vm = _vm(
        tmp_path / "VMs.json",
        forwards='[{"guestPort": 22, "hostPort": 22030},'
        ' {"guestPort": 3389, "hostPort": 23389}]',
    )
    monkeypatch.setattr(qemu_windows.shutil, "which", lambda name: f"/qemu/{name}")
    argv = qemu_windows.arguments(vm, vm_dir=tmp_path / "vms", machine="AMD64")
    assert argv[argv.index("-netdev") + 1] == (
        "user,id=net0,hostfwd=tcp::22030-:22,hostfwd=tcp::23389-:3389"
    )


def test_the_guest_agent_pipe_carries_the_id_stop_matches_on(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``nucleus vm stop`` finds the process by the pipe, so it must hold the id."""
    vm = _vm(tmp_path / "VMs.json", vm_id="Win11", name="Windows 11")
    monkeypatch.setattr(qemu_windows.shutil, "which", lambda name: f"/qemu/{name}")
    argv = qemu_windows.arguments(vm, vm_dir=tmp_path / "vms", machine="AMD64")
    assert argv[argv.index("-chardev") + 1] == (r"pipe,id=qga,path=\\.\pipe\qga-Win11")


def test_a_missing_qemu_binary_abandons_the_run(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A start with no QEMU must not reach ``execv`` with a name it cannot resolve."""
    vm = _vm(tmp_path / "VMs.json")
    monkeypatch.setattr(qemu_windows.shutil, "which", lambda name: None)
    with pytest.raises(console.VmError, match="qemu-system-x86_64.exe is required"):
        qemu_windows.arguments(vm, vm_dir=tmp_path / "vms", machine="AMD64")
