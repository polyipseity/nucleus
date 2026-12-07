"""Tests for the guest start/stop and pack/unpack script renderers.

Each test renders from fixture templates in a temporary directory, so it proves
the token substitution and the fallback text the shell wrote, not the contents of
``src/vms/templates``.
"""

import json
import pathlib
import stat

import pytest

from nucleus_vm import console, manifest, scripts

"""Public API of this test module."""
__all__: tuple[str, ...] = ()


"""The templates both fixtures render: one token per substitution the port makes."""
_POSIX_START = (
    "#!/bin/sh\n"
    'HOST_KIND="__HOST_KIND__"\n'
    'VM_TYPE="__VM_TYPE__"\n'
    'VM_DIR="__VM_DIR__"\n'
    'VM_DISPLAY="__VM_DISPLAY__"\n'
    'EXPOSE="__TART_SOFTNET_EXPOSE__"\n'
    'exec tart run "__VM_ID__"\n'
)

"""The host start template, which keeps the Tart port list as its own token."""
_HOST_START = (
    "# start __VM_DISPLAY__\n"
    "switch ('__HOST_KIND__') { '__TART_SOFTNET_EXPOSE__' }\n"
    "$vmName = '__VM_ID__'\n"
    "$vmDir = '__VM_DIR__'\n"
)

"""The Windows start template, with the tokens the Windows guest substitutes."""
_WINDOWS_START = (
    "# Windows __VM_DISPLAY__\n"
    "__VIRTIOFS_ARGS__\n"
    "& '__QEMU_SYSTEM__' -name '__VM_DISPLAY__' -machine __MACHINE__\n"
    "  -cpu __CPU__ -smp __CPUS__ -m __RAM_BYTES__B\n"
    "  -drive file='__DISK_PATH__' -netdev user,id=net0,__HOSTFWDS__\n"
    "  -vga __VGA__ -display __DISPLAY_BACKEND__\n"
)

"""The Windows host start template, which carries no virtiofs block."""
_WINDOWS_HOST_START = (
    "#!/bin/sh\n"
    "'__QEMU_SYSTEM__' -name '__VM_DISPLAY__' -machine __MACHINE__ \\\n"
    "  -cpu __CPU__ -smp __CPUS__ -m __RAM_BYTES__B \\\n"
    "  -drive file='__DISK_PATH__' -netdev user,id=net0,__HOSTFWDS__ \\\n"
    "  -vga __VGA__ -display __DISPLAY_BACKEND__\n"
)

"""The POSIX stop template."""
_POSIX_STOP = '#!/bin/sh\nEXPOSE="__HOST_KIND__"\nexec tart stop "__VM_ID__"\n'

"""The host stop template, which names only the kind and the id."""
_HOST_STOP = "# stop __VM_ID__\nswitch ('__HOST_KIND__') {}\n"

"""The shared Android start script, placed under the checkout's scripts tree."""
_ANDROID_START = (
    "# Android\n"
    "__ANDROID_CPU_COUNT__ __ANDROID_RAM_BYTES__\n"
    "__ANDROID_SYSTEM_IMAGE__\n"
    "__ANDROID_USERDATA_IMAGE__\n"
    "__ANDROID_GSI_IMAGE__\n"
    "__ANDROID_NVRAM_IMAGE__\n"
    "__HOSTFWDS__\n"
)

"""The templates every fixture writes, keyed by the name the renderers read."""
_TEMPLATES = {
    "start-posix.sh": _POSIX_START,
    "start-host.ps1": _HOST_START,
    "start-windows.ps1": _WINDOWS_START,
    "start-windows-host.sh": _WINDOWS_HOST_START,
    "stop-posix.sh": _POSIX_STOP,
    "stop-host.ps1": _HOST_STOP,
}


def _guest(vm_id: str, vm_type: str, *, forwards: str = "[]") -> dict[str, object]:
    """Return one manifest entry with the fields the script renderers read."""
    return {
        "id": vm_id,
        "name": f"{vm_id} VM",
        "type": vm_type,
        "enabled": True,
        "hosts": ["MacBook", "NixOS", "Windows"],
        "cpus": 4,
        "ram": "8GB",
        "macAddressPrefix": "52",
        "portForwards": json.loads(forwards),
    }


def _manifest(
    path: pathlib.Path, *guests: dict[str, object]
) -> tuple[manifest.Vm, ...]:
    """Write a manifest holding ``guests`` and return its entries."""
    path.write_text(json.dumps({"VMs": list(guests)}) + "\n")
    return manifest.read(path)


def _templates(root: pathlib.Path, *, skip: tuple[str, ...] = ()) -> pathlib.Path:
    """Write the fixture templates under ``root`` and return that directory."""
    root.mkdir(parents=True, exist_ok=True)
    for name, body in _TEMPLATES.items():
        if name in skip:
            continue
        (root / name).write_text(body)
    return root


def _android_repo(root: pathlib.Path) -> pathlib.Path:
    """Write the shared Android start script and return the checkout root."""
    directory = root / "src" / "scripts" / "vms"
    directory.mkdir(parents=True)
    (directory / "start-android-vm.ps1").write_text(_ANDROID_START)
    return root


def _deletion_stub(bin_dir: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Put a ``safe-rm`` stub first on ``PATH`` that moves the path to a graveyard."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    graveyard = bin_dir / "graveyard"
    graveyard.mkdir()
    stub = bin_dir / "safe-rm"
    stub.write_text(
        '#!/bin/sh\nfor last do :; done\nmv -- "$last" ' + f"'{graveyard}/'\n"
    )
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")


@pytest.fixture
def guests(tmp_path: pathlib.Path) -> tuple[manifest.Vm, ...]:
    """Return the manifest the renderer tests read."""
    return _manifest(
        tmp_path / "VMs.json",
        _guest("NixOS", "NixOS", forwards='[{"guestPort": 22, "hostPort": 22020}]'),
        _guest("Windows", "Windows"),
    )


@pytest.fixture
def vm_dir(tmp_path: pathlib.Path) -> pathlib.Path:
    """Return a VM directory with an empty ``scripts/``."""
    directory = tmp_path / "virtual machines"
    (directory / "scripts").mkdir(parents=True)
    return directory


def test_host_kind_maps_each_host_the_shell_mapped() -> None:
    """Darwin splits on the guest type; Linux and the Windows shells do not."""
    assert scripts.host_kind("macOS", "Darwin") == "darwin-tart"
    assert scripts.host_kind("NixOS", "Darwin") == "darwin-utm"
    assert scripts.host_kind("Windows", "Darwin") == "darwin-utm"
    assert scripts.host_kind("NixOS", "Linux") == "nixos-libvirt"
    assert scripts.host_kind("NixOS", "MINGW64_NT-10.0") == "windows-qemu"
    assert scripts.host_kind("NixOS", "MSYS_NT-10.0") == "windows-qemu"
    assert scripts.host_kind("NixOS", "CYGWIN_NT-10.0") == "windows-qemu"


def test_an_unknown_host_is_an_error_not_a_default() -> None:
    """A host the shell did not know abandoned the run instead of guessing."""
    with pytest.raises(console.VmError, match="unsupported host"):
        scripts.host_kind("NixOS", "FreeBSD")


def test_tart_keeps_the_softnet_port_list(
    guests: tuple[manifest.Vm, ...], tmp_path: pathlib.Path
) -> None:
    """The expose token carries the manifest forwards on the Tart host only."""
    templates = _templates(tmp_path / "templates")
    vm = guests[0]
    document = scripts.start_documents(
        vm,
        tmp_path / "host",
        templates,
        tmp_path,
        host_kind="darwin-tart",
        machine="q35",
        qemu_system="qemu-system-x86_64.exe",
        softnet_expose="22020:22",
    )[0]
    assert document[0].name == "start-NixOS.sh"
    assert 'EXPOSE="22020:22"' in document[1]
    assert document[2] == 0o755
    assert "__" not in document[1]


def test_every_other_kind_empties_the_softnet_token(
    guests: tuple[manifest.Vm, ...], tmp_path: pathlib.Path
) -> None:
    """The token is replaced with nothing, never left for the guest to read."""
    templates = _templates(tmp_path / "templates")
    vm = guests[0]
    documents = scripts.start_documents(
        vm,
        tmp_path / "host",
        templates,
        tmp_path,
        host_kind="nixos-libvirt",
        machine="q35",
        qemu_system="qemu-system-x86_64.exe",
        softnet_expose="22020:22",
    )
    assert [document[0].name for document in documents] == [
        "start-NixOS.sh",
        "start-NixOS.ps1",
    ]
    assert 'EXPOSE=""' in documents[0][1]
    assert "switch ('nixos-libvirt') { '' }" in documents[1][1]
    assert "__" not in documents[0][1] + documents[1][1]


def test_windows_qemu_renders_the_shell_from_the_windows_host_template(
    guests: tuple[manifest.Vm, ...], tmp_path: pathlib.Path
) -> None:
    """The ``.sh`` comes from ``start-windows-host.sh`` so it keeps its inode."""
    templates = _templates(tmp_path / "templates")
    vm = guests[1]
    documents = scripts.start_documents(
        vm,
        tmp_path / "host",
        templates,
        tmp_path,
        host_kind="windows-qemu",
        machine="q35",
        qemu_system="C:/qemu/qemu-system-x86_64.exe",
        softnet_expose="",
    )
    assert [document[0].name for document in documents] == [
        "start-Windows.ps1",
        "start-Windows.sh",
    ]
    shell = documents[1][1]
    assert shell.startswith("#!/bin/sh\n'C:/qemu/qemu-system-x86_64.exe'")
    assert "-m 8000000000B" in shell
    assert "hostfwd=tcp::22030-:22" not in shell
    assert "-machine q35" in shell
    assert "-cpu host -smp 4" in shell
    powershell = documents[0][1]
    assert "__VIRTIOFS_ARGS__" not in powershell
    assert "'Windows VM'" in powershell


def test_windows_qemu_joins_every_host_forward(
    tmp_path: pathlib.Path,
) -> None:
    """``__HOSTFWDS__`` is one ``hostfwd=tcp::<host>-:<guest>`` per manifest forward."""
    vms = _manifest(
        tmp_path / "VMs.json",
        _guest(
            "Windows",
            "Windows",
            forwards='[{"guestPort": 22, "hostPort": 22030},'
            ' {"guestPort": 3389, "hostPort": 23389}]',
        ),
    )
    templates = _templates(tmp_path / "templates")
    document = scripts.start_documents(
        vms[0],
        tmp_path / "host",
        templates,
        tmp_path,
        host_kind="windows-qemu",
        machine="q35",
        qemu_system="qemu-system-x86_64.exe",
        softnet_expose="",
    )[0]
    assert "hostfwd=tcp::22030-:22,hostfwd=tcp::23389-:3389" in document[1]


def test_windows_qemu_takes_the_android_script_from_the_checkout(
    tmp_path: pathlib.Path,
) -> None:
    """An Android guest gets the shared script with its six tokens filled."""
    vms = _manifest(
        tmp_path / "VMs.json",
        {
            **_guest(
                "Android",
                "Android",
                forwards='[{"guestPort": 5555, "hostPort": 22040}]',
            ),
            "Android": {
                "systemImage": "system image.qcow2",
                "userdataImage": "data/Android.qcow2",
                "gsiImage": "GSI.img",
                "gsiUrl": None,
                "gappsUrl": None,
                "magiskUrl": None,
            },
        },
    )
    templates = _templates(tmp_path / "templates")
    documents = scripts.start_documents(
        vms[0],
        tmp_path / "host",
        templates,
        _android_repo(tmp_path / "repo"),
        host_kind="windows-qemu",
        machine="virt",
        qemu_system="qemu-system-aarch64.exe",
        softnet_expose="",
    )
    assert [document[0].name for document in documents] == ["start-Android.ps1"]
    text = documents[0][1]
    assert "4 8000000000B" in text
    assert "Android (system).qcow2" in text
    assert "data/Android.qcow2" in text
    assert "GSI.img" in text
    assert "Android (nvram).fd" in text
    assert "hostfwd=tcp::22040-:5555" in text
    assert "__" not in text


def test_a_missing_shared_android_script_is_an_error(tmp_path: pathlib.Path) -> None:
    """The shell refused rather than writing a start script that cannot launch."""
    vms = _manifest(
        tmp_path / "VMs.json",
        {**_guest("Android", "Android"), "Android": {"userdataImage": "u.qcow2"}},
    )
    with pytest.raises(console.VmError, match="shared Android VM start script"):
        scripts.start_documents(
            vms[0],
            tmp_path / "host",
            _templates(tmp_path / "templates"),
            tmp_path / "repo",
            host_kind="windows-qemu",
            machine="virt",
            qemu_system="qemu-system-aarch64.exe",
            softnet_expose="",
        )


def test_windows_qemu_writes_no_posix_start_script_without_its_template(
    guests: tuple[manifest.Vm, ...],
    tmp_path: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The shell wrote no ``.sh`` at all when ``start-windows-host.sh`` was absent."""
    templates = _templates(tmp_path / "templates", skip=("start-windows-host.sh",))
    documents = scripts.start_documents(
        guests[1],
        tmp_path / "host",
        templates,
        tmp_path,
        host_kind="windows-qemu",
        machine="q35",
        qemu_system="qemu-system-x86_64.exe",
        softnet_expose="",
    )
    assert [document[0].name for document in documents] == ["start-Windows.ps1"]
    assert "start-windows-host.sh template not found at" in capsys.readouterr().err


def test_windows_qemu_writes_no_posix_stop_script(
    guests: tuple[manifest.Vm, ...], tmp_path: pathlib.Path
) -> None:
    """``stop-posix.sh`` dispatches to tart, utmctl, and virsh only."""
    documents = scripts.stop_documents(
        guests[1],
        tmp_path / "host",
        _templates(tmp_path / "templates"),
        host_kind="windows-qemu",
    )
    assert [document[0].name for document in documents] == ["stop-Windows.ps1"]


def test_a_posix_guest_gets_both_stop_scripts(
    guests: tuple[manifest.Vm, ...], tmp_path: pathlib.Path
) -> None:
    """The POSIX stop script names the kind and the display name."""
    documents = scripts.stop_documents(
        guests[0],
        tmp_path / "host",
        _templates(tmp_path / "templates"),
        host_kind="darwin-utm",
    )
    assert [document[0].name for document in documents] == [
        "stop-NixOS.sh",
        "stop-NixOS.ps1",
    ]
    assert documents[0][1] == '#!/bin/sh\nEXPOSE="darwin-utm"\nexec tart stop "NixOS"\n'
    assert documents[1][1] == "# stop NixOS\nswitch ('darwin-utm') {}\n"
    assert [document[2] for document in documents] == [0o755, 0o755]


def test_a_missing_template_warns_and_writes_the_shell_fallback(
    guests: tuple[manifest.Vm, ...],
    tmp_path: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The fallback text is the shell's, verbatim, and the warning names the path."""
    empty = tmp_path / "templates"
    empty.mkdir()
    documents = scripts.start_documents(
        guests[0],
        tmp_path / "host",
        empty,
        tmp_path,
        host_kind="nixos-libvirt",
        machine="q35",
        qemu_system="qemu-system-x86_64.exe",
        softnet_expose="",
    )
    assert [document[1] for document in documents] == [
        '#!/bin/sh\nset -eu\necho "VM start script for NixOS"\n',
        "# start script for NixOS\n",
    ]
    reported = capsys.readouterr().err
    assert "start-posix.sh template not found at" in reported
    assert "start-host.ps1 template not found at" in reported


def test_a_missing_stop_template_warns_and_writes_the_shell_fallback(
    guests: tuple[manifest.Vm, ...],
    tmp_path: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The stop fallback is the shell's text too."""
    empty = tmp_path / "templates"
    empty.mkdir()
    documents = scripts.stop_documents(
        guests[0], tmp_path / "host", empty, host_kind="darwin-tart"
    )
    assert [document[1] for document in documents] == [
        '#!/bin/sh\nset -eu\necho "stop script for NixOS"\n',
        "# stop script for NixOS\n",
    ]
    assert "stop-posix.sh template not found at" in capsys.readouterr().err


def test_write_all_writes_every_guest_script_and_the_wrappers(
    guests: tuple[manifest.Vm, ...], vm_dir: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """Every manifest guest gets its scripts, enabled or not, plus the wrappers."""
    written = scripts.write_all(
        guests,
        vm_dir,
        _templates(tmp_path / "templates"),
        tmp_path,
        dry_run=False,
        host_kind_for=lambda _vm_type: "nixos-libvirt",
        machine="q35",
        qemu_system="qemu-system-x86_64.exe",
    )
    assert [path.name for path in written] == [
        "start-NixOS.sh",
        "start-NixOS.ps1",
        "stop-NixOS.sh",
        "stop-NixOS.ps1",
        "start-Windows.sh",
        "start-Windows.ps1",
        "stop-Windows.sh",
        "stop-Windows.ps1",
        "pack.sh",
        "unpack.sh",
        "pack.ps1",
        "unpack.ps1",
    ]
    assert sorted(path.name for path in (vm_dir / "scripts").iterdir()) == sorted(
        path.name for path in written
    )
    for path in written:
        assert path.stat().st_mode & 0o777 == 0o755


def test_write_pack_unpack_writes_four_wrappers_at_755(
    vm_dir: pathlib.Path,
) -> None:
    """The wrappers delegate to ``nucleus-vm`` and are executable."""
    written = scripts.write_pack_unpack(vm_dir / "scripts", dry_run=False)
    assert [path.name for path in written] == [
        "pack.sh",
        "unpack.sh",
        "pack.ps1",
        "unpack.ps1",
    ]
    assert (vm_dir / "scripts" / "pack.sh").read_text() == (
        '#!/usr/bin/env bash\nset -euo pipefail\nexec nucleus-vm pack "$@"\n'
    )
    assert (vm_dir / "scripts" / "unpack.ps1").read_text() == (
        "# Generated by nucleus-vm setup: unpack.ps1. Delegates to nucleus-vm unpack.\n"
        "& nucleus-vm unpack @args\n"
        "exit $LASTEXITCODE\n"
    )
    for path in written:
        assert path.stat().st_mode & 0o777 == 0o755


def test_a_dry_run_writes_nothing(
    guests: tuple[manifest.Vm, ...], vm_dir: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """A dry run names the files it would write and leaves the tree empty."""
    written = scripts.write_all(
        guests,
        vm_dir,
        _templates(tmp_path / "templates"),
        tmp_path,
        dry_run=True,
        host_kind_for=lambda _vm_type: "nixos-libvirt",
        machine="q35",
        qemu_system="qemu-system-x86_64.exe",
    )
    assert len(written) == 12
    assert list((vm_dir / "scripts").iterdir()) == []


def test_prune_removes_a_stale_script_and_keeps_the_rest(
    guests: tuple[manifest.Vm, ...],
    vm_dir: pathlib.Path,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only managed names are pruned; a name the manifest still asks for stays."""
    _deletion_stub(tmp_path / "bin", monkeypatch)
    scripts_dir = vm_dir / "scripts"
    (scripts_dir / "start-Old.sh").write_text("stale\n")
    (scripts_dir / "pack.sh").write_text("wrapper\n")
    (scripts_dir / "notes.txt").write_text("hand-written\n")
    removed = scripts.prune(scripts_dir, scripts.desired_names(guests), dry_run=False)
    assert [path.name for path in removed] == ["start-Old.sh"]
    assert sorted(path.name for path in scripts_dir.iterdir()) == [
        "notes.txt",
        "pack.sh",
    ]


def test_prune_reports_without_removing_on_a_dry_run(
    guests: tuple[manifest.Vm, ...], vm_dir: pathlib.Path
) -> None:
    """A dry run names the stale script and leaves it in place."""
    scripts_dir = vm_dir / "scripts"
    (scripts_dir / "start-Old.ps1").write_text("stale\n")
    removed = scripts.prune(scripts_dir, scripts.desired_names(guests), dry_run=True)
    assert [path.name for path in removed] == ["start-Old.ps1"]
    assert (scripts_dir / "start-Old.ps1").is_file()


def test_desired_names_lists_four_scripts_per_guest_and_the_wrappers(
    guests: tuple[manifest.Vm, ...],
) -> None:
    """The desired set is every guest's four names plus the four wrappers."""
    assert scripts.desired_names(guests) == (
        "start-NixOS.sh",
        "start-NixOS.ps1",
        "stop-NixOS.sh",
        "stop-NixOS.ps1",
        "start-Windows.sh",
        "start-Windows.ps1",
        "stop-Windows.sh",
        "stop-Windows.ps1",
        "pack.sh",
        "unpack.sh",
        "pack.ps1",
        "unpack.ps1",
    )
