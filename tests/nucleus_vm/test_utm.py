"""Tests for the macOS UTM bundle sync: plist, hard links, and registration.

Every test builds its bundle and disks in a temporary directory and passes the
UTM side effects in as recorders, so nothing here opens UTM, waits for
``utmctl``, or reads the real ``virtual machines`` tree.
"""

import os
import pathlib
import stat
from collections.abc import Sequence
from dataclasses import dataclass

import pytest

from nucleus_vm import context, manifest, utm

from .conftest import posix_double

"""The keys ``vm_validate_utm_plist_template`` requires, as the shell listed them."""
_UTM_KEYS = (
    "IconCustom",
    "Sound",
    "ClipboardSharing",
    "DirectoryShareReadOnly",
    "DownscalingFilter",
    "UpscalingFilter",
    "NativeResolution",
    "MacAddress",
    "IsolateFromHost",
    "PortForward",
    "AdditionalArguments",
    "BalloonDevice",
    "DebugLog",
    "PS2Controller",
    "RNGDevice",
    "RTCLocalTime",
    "TPMDevice",
    "MaximumUsbShare",
    "UsbBusSupport",
    "UsbSharing",
    "CPUFlagsAdd",
    "CPUFlagsRemove",
    "ForceMulticore",
    "JITCacheSize",
)

"""The plist the bundle holds until the sync refreshes it."""
_OLD_CONFIG = '<?xml version="1.0"?>\n<plist><dict><key>Sound</key></dict></plist>\n'


@dataclass(frozen=True, slots=True)
class _Machine:
    """One temporary VM directory, its disks, and its template directory."""

    vm_dir: pathlib.Path
    data_dir: pathlib.Path
    src_dir: pathlib.Path
    template_dir: pathlib.Path

    def bundle(self, vm_id: str) -> pathlib.Path:
        """Return the UTM bundle path for ``vm_id``."""
        return self.vm_dir / f"{vm_id}.utm"

    def resolution(self, *vms: manifest.Vm) -> context.Context:
        """Return the resolution a caller hands to :func:`utm.sync_all`."""
        return context.Context(
            repo_root=self.vm_dir.parent / "repo",
            host="MacBook",
            home=self.vm_dir.parent,
            vm_dir=self.vm_dir,
            src_dir=self.src_dir,
            manifest=self.vm_dir.parent / "VMs.json",
            vms_dir=self.vm_dir.parent / "repo" / "src" / "vms",
            templates_dir=self.template_dir,
            accelerator="hvf",
            vms=tuple(vms),
        )


class _Recorder:
    """The UTM side effects the module would perform, answered from a table."""

    def __init__(
        self,
        *registered: str,
        open_ok: bool = True,
        wait_ok: bool = True,
        deregister_ok: bool = True,
    ) -> None:
        """Hold the registered names and the status every effect reports."""
        self.names = list(registered)
        self.opened: list[pathlib.Path] = []
        self.deleted: list[str] = []
        self.waited: list[str] = []
        self.open_ok = open_ok
        self.wait_ok = wait_ok
        self.deregister_ok = deregister_ok

    def registered(self) -> tuple[str, ...]:
        """Return the names UTM currently has registered."""
        return tuple(self.names)

    def open_bundle(self, bundle: pathlib.Path) -> bool:
        """Record one attempt to open ``bundle``."""
        self.opened.append(bundle)
        return self.open_ok

    def deregister(self, name: str) -> bool:
        """Record one attempt to delete the registration ``name``."""
        self.deleted.append(name)
        return self.deregister_ok

    def wait_registered(self, name: str) -> bool:
        """Record one wait for ``name`` to appear in the registration list."""
        self.waited.append(name)
        return self.wait_ok


@pytest.fixture(autouse=True)
def _graveyard(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Put a ``safe-rm`` stub first on ``PATH`` so no removal leaves the test."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    graveyard = bin_dir / "graveyard"
    graveyard.mkdir()
    stub = bin_dir / "safe-rm"
    stub.write_text(
        '#!/bin/sh\nfor last do :; done\nmv -- "$last" ' + f"'{graveyard}/'\n"
    )
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")


@pytest.fixture
def machine(tmp_path: pathlib.Path) -> _Machine:
    """Build the VM directory, the canonical disk directory, and the templates."""
    built = _Machine(
        vm_dir=tmp_path / "virtual machines",
        data_dir=tmp_path / "virtual machines" / "data",
        src_dir=tmp_path / "virtual machines" / "src",
        template_dir=tmp_path / "config" / "vms",
    )
    built.data_dir.mkdir(parents=True)
    for vm_type in ("NixOS", "Android"):
        (built.src_dir / vm_type).mkdir(parents=True)
    built.template_dir.mkdir(parents=True)
    return built


def _vm(vm_type: str = "NixOS") -> manifest.Vm:
    """Return a manifest entry shaped like ``VMs.json`` for ``vm_type``."""
    return manifest.Vm(
        id=vm_type,
        type=vm_type,
        document={
            "id": vm_type,
            "name": vm_type,
            "type": vm_type,
            "enabled": True,
            "hosts": ["MacBook"],
            "portForwards": [{"guestPort": 22, "hostPort": 22020}],
            "macAddressPrefix": "52",
        },
    )


def _template(
    machine: _Machine, vm: manifest.Vm, *, keys: Sequence[str] = _UTM_KEYS
) -> pathlib.Path:
    """Write the Nix-rendered plist for ``vm`` holding ``keys``."""
    entries = "".join(f"<key>{key}</key>\n<string>value</string>\n" for key in keys)
    path = machine.template_dir / f"{vm.id}-config.plist"
    path.write_text(
        '<?xml version="1.0"?>\n<plist version="1.0">\n<dict>\n'
        f"{entries}"
        "</dict>\n</plist>\n",
        encoding="utf-8",
    )
    return path


def _bundle(
    machine: _Machine, vm: manifest.Vm, *, config: str | None = _OLD_CONFIG
) -> pathlib.Path:
    """Create the bundle for ``vm`` with its ``Data`` directory and config."""
    bundle = machine.bundle(vm.id)
    (bundle / "Data").mkdir(parents=True)
    if config is not None:
        (bundle / "config.plist").write_text(config, encoding="utf-8")
    return bundle


def _disk(path: pathlib.Path, content: str = "disk") -> pathlib.Path:
    """Write one canonical disk file and return its path."""
    path.write_text(content, encoding="utf-8")
    return path


def _sync(
    machine: _Machine,
    vm: manifest.Vm,
    recorder: _Recorder,
    *,
    dry_run: bool = False,
) -> None:
    """Sync ``vm`` against its bundle, with every UTM effect recorded."""
    utm.sync_one(
        vm,
        machine.bundle(vm.id),
        data_dir=machine.data_dir,
        system_image=machine.src_dir / vm.type / "system image.qcow2",
        template_dir=machine.template_dir,
        registered=recorder.registered,
        open_bundle=recorder.open_bundle,
        deregister=recorder.deregister,
        wait_registered=recorder.wait_registered,
        dry_run=dry_run,
    )


def _snapshot(root: pathlib.Path) -> dict[str, tuple[int, bytes]]:
    """Return every file under ``root`` with its inode and bytes."""
    return {
        str(path.relative_to(root)): (path.stat().st_ino, path.read_bytes())
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def test_a_macos_guest_is_skipped_entirely(
    machine: _Machine, capsys: pytest.CaptureFixture[str]
) -> None:
    """A macOS guest runs under Tart, so its bundle is never opened or refreshed."""
    vm = _vm("macOS")
    _template(machine, vm)
    bundle = _bundle(machine, vm)
    recorder = _Recorder()
    _sync(machine, vm, recorder)
    assert capsys.readouterr().out == ""
    assert (bundle / "config.plist").read_text(encoding="utf-8") == _OLD_CONFIG
    assert recorder.opened == []
    assert recorder.waited == []


def test_an_absent_bundle_is_a_notice_and_not_an_error(
    machine: _Machine, capsys: pytest.CaptureFixture[str]
) -> None:
    """A bundle setup has not created yet is announced, and the run continues."""
    vm = _vm()
    _template(machine, vm)
    _sync(machine, vm, _Recorder())
    captured = capsys.readouterr()
    assert "[notice]" in captured.out
    assert "UTM bundle not found for 'NixOS'" in captured.out
    assert "run 'nucleus-vm setup' to create it" in captured.out
    assert captured.err == ""


def test_a_stale_template_key_is_rejected_with_the_shell_message(
    machine: _Machine, capsys: pytest.CaptureFixture[str]
) -> None:
    """A template from before the device rename keeps its bundle untouched."""
    vm = _vm()
    template = _template(machine, vm)
    template.write_text(
        template.read_text(encoding="utf-8") + "<string>virtio-ramfb-gl</string>\n",
        encoding="utf-8",
    )
    bundle = _bundle(machine, vm)
    recorder = _Recorder(vm.id)
    _sync(machine, vm, recorder)
    assert "stale UTM template detected at" in capsys.readouterr().err
    assert (bundle / "config.plist").read_text(encoding="utf-8") == _OLD_CONFIG
    assert recorder.opened == []


def test_a_missing_template_key_is_rejected_naming_the_key(
    machine: _Machine, capsys: pytest.CaptureFixture[str]
) -> None:
    """The incomplete-template warning lists the required key that is absent."""
    vm = _vm()
    _template(machine, vm, keys=tuple(key for key in _UTM_KEYS if key != "TPMDevice"))
    bundle = _bundle(machine, vm)
    _sync(machine, vm, _Recorder(vm.id))
    error = capsys.readouterr().err
    assert "stale or incomplete UTM template detected at" in error
    assert "missing key(s): TPMDevice" in error
    assert (bundle / "config.plist").read_text(encoding="utf-8") == _OLD_CONFIG


def test_an_absent_template_is_reported_before_any_copy(
    machine: _Machine, capsys: pytest.CaptureFixture[str]
) -> None:
    """A host that never applied the macOS config names the missing plist."""
    vm = _vm()
    bundle = _bundle(machine, vm)
    _sync(machine, vm, _Recorder(vm.id))
    assert "UTM config template not found at" in capsys.readouterr().err
    assert (bundle / "config.plist").read_text(encoding="utf-8") == _OLD_CONFIG


def test_an_already_linked_system_base_keeps_its_inode(
    machine: _Machine, capsys: pytest.CaptureFixture[str]
) -> None:
    """Two paths on one inode are reported, never relinked."""
    vm = _vm()
    _template(machine, vm, keys=_UTM_KEYS)
    bundle = _bundle(machine, vm)
    canonical = _disk(machine.src_dir / vm.type / "system image.qcow2")
    os.link(canonical, bundle / "Data" / "system base.qcow2")
    # WHY: a re-registration copies the whole bundle, which would replace this
    # link before the assertion; an unregistered bundle is opened instead.
    _sync(machine, vm, _Recorder())
    assert f"system base already linked: {bundle / 'Data' / 'system base.qcow2'}" in (
        capsys.readouterr().out
    )
    assert os.path.samefile(canonical, bundle / "Data" / "system base.qcow2")


def test_an_absent_system_base_leaves_the_bundle_alone(
    machine: _Machine, capsys: pytest.CaptureFixture[str]
) -> None:
    """Nothing is linked when the type image was never built."""
    vm = _vm()
    _template(machine, vm)
    bundle = _bundle(machine, vm)
    _sync(machine, vm, _Recorder(vm.id))
    assert not (bundle / "Data" / "system base.qcow2").exists()
    assert "system base" not in capsys.readouterr().out


def test_android_userdata_is_hard_linked_into_the_bundle(
    machine: _Machine, capsys: pytest.CaptureFixture[str]
) -> None:
    """The canonical userdata disk stays the source of truth for the bundle."""
    vm = _vm("Android")
    _template(machine, vm)
    bundle = _bundle(machine, vm)
    canonical = _disk(machine.data_dir / f"{vm.id}.qcow2")
    _sync(machine, vm, _Recorder())
    linked = bundle / "Data" / "user data.qcow2"
    assert os.path.samefile(canonical, linked)
    assert f"linked Android userdata disk into UTM bundle: {linked}" in (
        capsys.readouterr().out
    )


def test_nvram_is_copied_only_when_the_bytes_differ(
    machine: _Machine, capsys: pytest.CaptureFixture[str]
) -> None:
    """Adoption copies the bundle file once, then only hard-links it back."""
    vm = _vm()
    _template(machine, vm)
    bundle = _bundle(machine, vm)
    nvram = bundle / "Data" / "efi_vars.fd"
    nvram.write_text("adopted\n", encoding="utf-8")
    canonical = machine.data_dir / f"{vm.id} (nvram).fd"
    recorder = _Recorder(vm.id)
    _sync(machine, vm, recorder)
    assert canonical.read_text(encoding="utf-8") == "adopted\n"
    assert os.path.samefile(canonical, nvram)
    assert f"adopted UTM NVRAM vars into data/: {canonical}" in capsys.readouterr().out
    # WHY: a second sync sees identical bytes, so it says so and copies nothing.
    canonical.write_text("adopted\n", encoding="utf-8")
    inode = canonical.stat().st_ino
    _sync(machine, vm, recorder)
    assert f"NVRAM vars already canonical: {canonical}" in capsys.readouterr().out
    assert canonical.read_text(encoding="utf-8") == "adopted\n"
    assert canonical.stat().st_ino == inode


def test_nvram_adoption_overwrites_a_canonical_copy_that_drifted(
    machine: _Machine,
) -> None:
    """Different bytes mean the bundle's UEFI variables win, and neither side goes."""
    vm = _vm()
    _template(machine, vm)
    bundle = _bundle(machine, vm)
    nvram = bundle / "Data" / "efi_vars.fd"
    nvram.write_text("from UTM\n", encoding="utf-8")
    canonical = _disk(machine.data_dir / f"{vm.id} (nvram).fd", "stale\n")
    _sync(machine, vm, _Recorder(vm.id))
    assert canonical.read_text(encoding="utf-8") == "from UTM\n"
    assert os.path.samefile(canonical, nvram)


@posix_double
def test_drift_re_registers_the_bundle_and_preserves_its_files(
    machine: _Machine, capsys: pytest.CaptureFixture[str]
) -> None:
    """A stale registration is repaired through a staged copy of the whole bundle."""
    vm = _vm()
    template = _template(machine, vm)
    bundle = _bundle(machine, vm)
    (bundle / "Data" / "state.bin").write_text("kept\n", encoding="utf-8")
    recorder = _Recorder(vm.id)
    _sync(machine, vm, recorder)
    captured = capsys.readouterr()
    assert (
        "detected config drift in existing bundle; VM will be re-registered "
        f"to refresh runtime state: {vm.id}" in captured.out
    )
    assert recorder.deleted == [vm.id]
    assert recorder.opened == [bundle]
    assert recorder.waited == [vm.id]
    assert (bundle / "config.plist").read_text(encoding="utf-8") == (
        template.read_text(encoding="utf-8")
    )
    assert (bundle / "Data" / "state.bin").read_text(encoding="utf-8") == "kept\n"
    assert not (bundle.parent / f"{vm.id}.utm.reimport").exists()
    assert f"stale UTM registration repaired: {vm.id}" in captured.out


def test_a_registration_that_does_not_drift_is_left_alone(
    machine: _Machine, capsys: pytest.CaptureFixture[str]
) -> None:
    """An identical template and plist need no re-import."""
    vm = _vm()
    template = _template(machine, vm)
    bundle = _bundle(machine, vm, config=template.read_text(encoding="utf-8"))
    recorder = _Recorder(vm.id)
    _sync(machine, vm, recorder)
    assert f"UTM VM already registered: {vm.id}" in capsys.readouterr().out
    assert recorder.deleted == []
    assert (bundle / "config.plist").read_text(encoding="utf-8") == (
        template.read_text(encoding="utf-8")
    )


@posix_double
def test_a_failed_deregistration_keeps_the_current_registration(
    machine: _Machine, capsys: pytest.CaptureFixture[str]
) -> None:
    """A refused delete warns, restores the staged copy, and stops the repair."""
    vm = _vm()
    _template(machine, vm)
    bundle = _bundle(machine, vm)
    (bundle / "Data" / "state.bin").write_text("kept\n", encoding="utf-8")
    recorder = _Recorder(vm.id, deregister_ok=False)
    _sync(machine, vm, recorder)
    captured = capsys.readouterr()
    assert (
        f"failed to delete stale UTM registration for {vm.id}; "
        "keeping current registration" in captured.err
    )
    assert recorder.opened == []
    assert (bundle / "Data" / "state.bin").read_text(encoding="utf-8") == "kept\n"
    assert not (bundle.parent / f"{vm.id}.utm.reimport").exists()


def test_a_dry_run_changes_nothing(
    machine: _Machine, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every planned step is printed and no file or inode moves."""
    vm = _vm()
    _template(machine, vm)
    bundle = _bundle(machine, vm)
    (bundle / "screenshot.png").write_text("shot\n", encoding="utf-8")
    (bundle / "Data" / "efi_vars.fd").write_text("vars\n", encoding="utf-8")
    before = _snapshot(machine.vm_dir.parent)
    recorder = _Recorder(vm.id)
    _sync(machine, vm, recorder, dry_run=True)
    captured = capsys.readouterr()
    assert _snapshot(machine.vm_dir.parent) == before
    assert "[dry-run]" in captured.out
    assert f"remove UTM screenshot: {bundle / 'screenshot.png'}" in captured.out
    assert f"refresh UTM bundle {bundle} from" in captured.out
    assert recorder.opened == []
    assert recorder.deleted == []
    assert (bundle / "Data" / "efi_vars.fd").read_text(encoding="utf-8") == "vars\n"
    assert not (machine.data_dir / f"{vm.id} (nvram).fd").exists()


def test_a_host_without_utm_skips_the_sync(
    machine: _Machine, capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing UTM application means no bundle can be refreshed."""
    vm = _vm()
    _template(machine, vm)
    bundle = _bundle(machine, vm)
    utm.sync_all(
        machine.resolution(vm),
        utm_app=machine.vm_dir.parent / "UTM.app",
        template_dir=machine.template_dir,
        registered=_Recorder().registered,
        open_bundle=lambda path: True,
        deregister=lambda name: True,
        wait_registered=lambda name: True,
        dry_run=False,
    )
    captured = capsys.readouterr()
    assert "UTM not found at" in captured.out
    assert "skipping macOS VM sync" in captured.out
    assert (bundle / "config.plist").read_text(encoding="utf-8") == _OLD_CONFIG


def test_sync_all_syncs_every_enabled_vm_of_this_host(
    machine: _Machine, capsys: pytest.CaptureFixture[str]
) -> None:
    """The entry point walks the host's enabled entries and closes with a line."""
    vm = _vm()
    _template(machine, vm)
    _bundle(machine, vm)
    utm_app = machine.vm_dir.parent / "UTM.app"
    utm_app.mkdir()
    disabled = manifest.Vm(
        id="Windows",
        type="Windows",
        document={
            "id": "Windows",
            "name": "Windows",
            "type": "Windows",
            "enabled": False,
            "hosts": ["MacBook"],
            "portForwards": [],
            "macAddressPrefix": "52",
        },
    )
    utm.sync_all(
        machine.resolution(vm, disabled),
        utm_app=utm_app,
        template_dir=machine.template_dir,
        registered=_Recorder().registered,
        open_bundle=lambda path: True,
        deregister=lambda name: True,
        wait_registered=lambda name: True,
        dry_run=False,
    )
    captured = capsys.readouterr()
    assert f"syncing UTM VM '{vm.id}'..." in captured.out
    assert "macOS VM sync complete" in captured.out
    assert "Windows" not in captured.out


"""Public API of this test module."""
__all__: tuple[str, ...] = ()
