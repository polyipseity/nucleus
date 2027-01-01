"""Tests for ``transfer.unpack``: re-rendering the wrappers of a packed tree.

Every test builds a checkout-shaped tree and a VM directory in a temporary
directory, and passes the UTM, libvirt, and deletion sides in as recorders, so
nothing here opens UTM, waits for ``utmctl``, or defines a real domain.
"""

import json
import os
import pathlib
import shutil
from dataclasses import dataclass

import pytest

from nucleus.core import process, stream
from nucleus_vm import console, manifest, transfer
from nucleus_vm.options import Options

"""Public API of this test module."""
__all__: tuple[str, ...] = ()

"""The real templates every render reads, so a render is not a fixture."""
_TEMPLATES = (
    pathlib.Path(__file__).resolve().parents[3] / "src" / "nucleus_vm" / "templates"
)

"""The manifest the resolved context reads; ``unpack`` never consults its guests."""
_MANIFEST = '{"VMs": []}\n'

"""The canonical NVRAM file name UTM generates on a first import."""
_NVRAM = "efi_vars.fd"

"""A realistic ``utmctl list`` table with a separator row and a spaced name."""
_UTM_LIST = """UUID                                    Status    Name
--------------------------------------  --------  ---------------
E6F0D7E0-0000-0000-0000-000000000000  stopped   Android
4A0C1D2E-1111-1111-1111-111111111111  started   NixOS VM
"""


@dataclass(frozen=True, slots=True)
class _Tree:
    """A temporary checkout, its VM directory, and a UTM template directory."""

    repo: pathlib.Path
    vm_dir: pathlib.Path
    plist_dir: pathlib.Path
    domain_dir: pathlib.Path

    def descriptor(self, document: dict[str, object], *, name: str) -> pathlib.Path:
        """Write one descriptor file ``name`` and return its path."""
        path = self.vm_dir / f"{name}.vm.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        return path

    def options(self, *, dry_run: bool = False) -> Options:
        """Return the options a run needs, rooted at this tree."""
        return Options(
            action="unpack",
            dry_run=dry_run,
            repo_root=str(self.repo),
            vm_dir_override=str(self.vm_dir),
        )


@pytest.fixture(name="tree")
def _tree(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> _Tree:
    """Build the checkout, the VM directory, and the redirected side paths."""
    repo = tmp_path / "repo"
    (repo / "src" / "nucleus_vm" / "manifests").mkdir(parents=True)
    (repo / "src" / "flake.nix").write_text("{}\n", encoding="utf-8")
    (repo / "src" / "nucleus_vm" / "manifests" / "VMs.json").write_text(
        _MANIFEST, encoding="utf-8"
    )
    templates = repo / "src" / "nucleus_vm" / "templates"
    templates.mkdir(parents=True)
    for template in _TEMPLATES.iterdir():
        shutil.copyfile(template, templates / template.name)
    vm_dir = tmp_path / "vms"
    (vm_dir / "data").mkdir(parents=True)
    (vm_dir / "scripts").mkdir()
    (vm_dir / "src" / "NixOS").mkdir(parents=True)
    (vm_dir / "src" / "Android").mkdir(parents=True)
    built = _Tree(
        repo=repo,
        vm_dir=vm_dir,
        plist_dir=tmp_path / "plists",
        domain_dir=tmp_path / "domains",
    )
    built.plist_dir.mkdir()
    built.domain_dir.mkdir()
    monkeypatch.setattr(transfer, "_UTM_TEMPLATE_DIR", built.plist_dir)
    monkeypatch.setattr(transfer, "_LIBVIRT_DIR", built.domain_dir)
    monkeypatch.setattr(
        transfer.deletion,
        "remove",
        lambda path, **_: (shutil.rmtree(path), True)[1],
    )
    monkeypatch.setattr(transfer, "_registered_names", lambda: ())
    monkeypatch.setattr(transfer, "_open_bundle", _record([], True))
    monkeypatch.setattr(transfer, "_wait_registered", lambda name: True)
    return built


def _record(log: list[tuple[str, ...]], answer: bool):
    """Return a recorder that appends its argv to ``log`` and returns ``answer``."""

    def record(*arguments: object, **_: object) -> bool:
        """Append the call and answer as the stand-in is told to."""
        log.append(tuple(str(argument) for argument in arguments))
        return answer

    return record


def _record_argv(log: list[tuple[str, ...]]):
    """Return a ``stream.run`` stand-in that records the argv it was handed."""

    def record(argv, **_: object):
        """Append one argv and report success."""
        log.append(tuple(str(argument) for argument in argv))
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    return record


def _nixos(*, enabled: bool = True, vm_id: str = "NixOS") -> dict[str, object]:
    """Return a NixOS descriptor carrying every field the renderers read."""
    return {
        "id": vm_id,
        "name": vm_id,
        "type": "NixOS",
        "enabled": enabled,
        "cpus": 4,
        "ram": "8GB",
        "diskSize": "64GB",
        "minImageSize": "10GB",
        "macAddressPrefix": "52",
        "hostname": vm_id,
        "portForwards": [{"guestPort": 22, "hostPort": 22020}],
    }


def _darwin(monkeypatch: pytest.MonkeyPatch) -> None:
    """Select the macOS host the UTM branch runs on."""
    monkeypatch.setattr(transfer.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(transfer, "_open_bundle", _record([], True))


def test_registered_names_reads_the_name_column(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The registered set holds guest names, not the UUID column."""
    calls: list[dict[str, object]] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the probe options and return the fixed table."""
        calls.append(dict(options))
        return process.Completed(
            argv=tuple(argv), returncode=0, stdout=_UTM_LIST, stderr=""
        )

    monkeypatch.setattr(transfer.stream, "run", run)
    assert transfer._registered_names() == ("Android", "NixOS VM")
    assert calls[0]["display"] is stream.Display.HIDDEN
    assert calls[0]["reason"] is stream.HiddenReason.PROTOCOL
    assert "out" not in calls[0]
    assert "err" not in calls[0]


def test_a_failed_utm_probe_reports_once_and_skips_opening_the_bundle(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failed utmctl listing reports once and never opens or waits on a guest."""
    calls: list[tuple[str, ...]] = []

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Record the probe and return the failure utmctl exiting 134 gives."""
        calls.append(tuple(argv))
        return process.Completed(argv=tuple(argv), returncode=134, stdout="", stderr="")

    monkeypatch.setattr(transfer.stream, "run", run)
    opened: list[pathlib.Path] = []
    waited: list[str] = []
    monkeypatch.setattr(
        transfer, "_open_bundle", lambda bundle: opened.append(bundle) or True
    )
    monkeypatch.setattr(
        transfer, "_wait_registered", lambda name: waited.append(name) or True
    )
    bundle = tmp_path / "NixOS.utm"
    with pytest.raises(console.VmError, match="status 134"):
        transfer._open_utm_bundle(bundle, "NixOS")
    assert capsys.readouterr().err.count("utmctl list failed with status 134") == 1
    assert len(calls) == 1
    assert opened == []
    assert waited == []


def test_no_descriptors_is_a_notice(
    tree: _Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """A packed tree with no descriptor says how to write them, and succeeds."""
    assert transfer.unpack(tree.options()) == 0
    assert "no descriptors found" in capsys.readouterr().out


def test_a_descriptor_without_an_id_is_skipped(
    tree: _Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """A descriptor that cannot name its guest is reported, not rendered."""
    tree.descriptor({"type": "NixOS"}, name="nameless")
    assert transfer.unpack(tree.options()) == 0
    assert "descriptor without an id" in capsys.readouterr().err
    assert not (tree.vm_dir / "scripts" / "start-None.sh").exists()


def test_every_descriptor_renders_its_helpers(
    tree: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Enabled and disabled guests both get their start and stop helpers."""
    _darwin(monkeypatch)
    tree.descriptor(_nixos(), name="NixOS")
    tree.descriptor(_nixos(enabled=False, vm_id="Off"), name="Off")
    transfer.unpack(tree.options())
    for vm_id in ("NixOS", "Off"):
        for prefix in ("start", "stop"):
            for suffix in ("sh", "ps1"):
                script = tree.vm_dir / "scripts" / f"{prefix}-{vm_id}.{suffix}"
                assert script.is_file()
                assert vm_id in script.read_text(encoding="utf-8")
    assert (tree.vm_dir / "scripts" / "unpack.sh").is_file()
    assert (tree.vm_dir / "scripts" / "pack.ps1").is_file()


def test_a_disabled_descriptor_stops_after_rendering(
    tree: _Tree,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A disabled guest is not registered with any hypervisor."""
    _darwin(monkeypatch)
    opened: list[tuple[str, ...]] = []
    monkeypatch.setattr(transfer, "_open_bundle", _record(opened, True))
    plist = tree.plist_dir / "Off-config.plist"
    plist.write_text("<plist/>", encoding="utf-8")
    tree.descriptor(_nixos(enabled=False, vm_id="Off"), name="Off")
    transfer.unpack(tree.options())
    assert "is disabled, scripts rendered" in capsys.readouterr().out
    assert not (tree.vm_dir / "Off.utm").exists()
    assert opened == []


def test_a_tart_guest_has_no_bundle(
    tree: _Tree,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A macOS guest belongs to Tart, so ``unpack`` only re-renders its scripts."""
    _darwin(monkeypatch)
    tree.descriptor(
        {
            "id": "MacBook",
            "name": "MacBook",
            "type": "macOS",
            "enabled": True,
            "macAddressPrefix": "52",
            "portForwards": [],
        },
        name="MacBook",
    )
    transfer.unpack(tree.options())
    assert "managed by Tart" in capsys.readouterr().out
    assert not (tree.vm_dir / "MacBook.utm").exists()


def test_a_missing_plist_template_is_warned(
    tree: _Tree,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The plist comes from the applied macOS config, and is never synthesized."""
    _darwin(monkeypatch)
    tree.descriptor(_nixos(), name="NixOS")
    transfer.unpack(tree.options())
    assert "UTM config template not found" in capsys.readouterr().err
    assert not (tree.vm_dir / "NixOS.utm").exists()


def _system_image(tree: _Tree) -> None:
    """Write the pristine base a macOS overlay must back onto."""
    (tree.vm_dir / "src" / "NixOS" / "system image.qcow2").write_text(
        "base", encoding="utf-8"
    )


def test_a_bundle_links_the_disks_and_adopts_the_nvram(
    tree: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rebuilt bundle hard-links the disks, copies the plist, and adopts NVRAM."""
    _darwin(monkeypatch)
    opened: list[tuple[str, ...]] = []
    monkeypatch.setattr(transfer, "_open_bundle", _record(opened, True))
    (tree.plist_dir / "NixOS-config.plist").write_text("<plist/>", encoding="utf-8")
    _system_image(tree)
    disk = tree.vm_dir / "data" / "NixOS.qcow2"
    disk.write_text("disk", encoding="utf-8")
    stale = tree.vm_dir / "NixOS.utm"
    stale.mkdir()
    (stale / "stale.txt").write_text("stale", encoding="utf-8")
    tree.descriptor(_nixos(), name="NixOS")
    transfer.unpack(tree.options())
    data = tree.vm_dir / "NixOS.utm" / "Data"
    assert os.path.samefile(data / "system disk.qcow2", disk)
    assert not (tree.vm_dir / "NixOS.utm" / "stale.txt").exists()
    config = tree.vm_dir / "NixOS.utm" / "config.plist"
    assert config.read_text(encoding="utf-8") == "<plist/>"
    assert config.stat().st_mode & 0o200
    assert opened == [(str(tree.vm_dir / "NixOS.utm"),)]
    assert (data / _NVRAM).is_file() is False
    canonical = tree.vm_dir / "data" / "NixOS (nvram).fd"
    assert not canonical.exists()


def test_the_nvram_is_adopted_when_utm_wrote_one(
    tree: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """UEFI variables UTM generated land in ``data/`` and are linked back."""
    _darwin(monkeypatch)
    (tree.plist_dir / "NixOS-config.plist").write_text("<plist/>", encoding="utf-8")
    _system_image(tree)
    (tree.vm_dir / "data" / "NixOS.qcow2").write_text("disk", encoding="utf-8")
    tree.descriptor(_nixos(), name="NixOS")

    def fake_open(bundle: pathlib.Path, vm_id: str) -> None:
        """Stand in for UTM, which writes its firmware variables on import."""
        (bundle / "Data" / _NVRAM).write_text("vars", encoding="utf-8")

    monkeypatch.setattr(transfer, "_open_utm_bundle", fake_open)
    transfer.unpack(tree.options())
    canonical = tree.vm_dir / "data" / "NixOS (nvram).fd"
    assert canonical.read_text(encoding="utf-8") == "vars"
    assert os.path.samefile(tree.vm_dir / "NixOS.utm" / "Data" / _NVRAM, canonical)


def test_an_absent_data_disk_is_recreated(
    tree: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A packed tree carries no writable disk, so ``unpack`` recreates it."""
    _darwin(monkeypatch)
    (tree.plist_dir / "NixOS-config.plist").write_text("<plist/>", encoding="utf-8")
    system_image = tree.vm_dir / "src" / "NixOS" / "system image.qcow2"
    system_image.write_text("base", encoding="utf-8")
    created: list[tuple[str, ...]] = []

    def fake_create(path: pathlib.Path, backing: pathlib.Path) -> None:
        """Record the overlay creation and write the overlay file."""
        created.append((str(path), str(backing)))
        path.write_text("overlay", encoding="utf-8")

    monkeypatch.setattr(transfer.disk, "create", fake_create)
    tree.descriptor(_nixos(), name="NixOS")
    transfer.unpack(tree.options())
    disk = tree.vm_dir / "data" / "NixOS.qcow2"
    assert created == [
        (str(disk), str(tree.vm_dir / "NixOS.utm" / "Data" / "system base.qcow2"))
    ]
    assert os.path.samefile(
        tree.vm_dir / "NixOS.utm" / "Data" / "system base.qcow2", system_image
    )


def test_a_missing_system_image_skips_the_bundle(
    tree: _Tree,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A tree that lost its type image is reported, never booted from nothing."""
    _darwin(monkeypatch)
    (tree.plist_dir / "NixOS-config.plist").write_text("<plist/>", encoding="utf-8")
    tree.descriptor(_nixos(), name="NixOS")
    transfer.unpack(tree.options())
    assert "system image missing" in capsys.readouterr().err
    assert not (tree.vm_dir / "NixOS.utm" / "config.plist").exists()


def _android(*, gsi_url: str | None) -> dict[str, object]:
    """Return an Android descriptor with the images the bundle links."""
    return {
        "id": "Android",
        "name": "Android",
        "type": "Android",
        "enabled": True,
        "cpus": 4,
        "ram": "8GB",
        "diskSize": "64GB",
        "minImageSize": "4GB",
        "macAddressPrefix": "52",
        "hostname": "Android",
        "portForwards": [{"guestPort": 5555, "hostPort": 22040}],
        "Android": {
            "systemImage": "system image.qcow2",
            "userdataImage": "Android.qcow2",
            "gsiImage": "GSI.img",
            "gsiUrl": gsi_url,
        },
    }


def _android_images(tree: _Tree) -> None:
    """Write the canonical Android disks a bundle links."""
    (tree.vm_dir / "data" / "Android (system).qcow2").write_text(
        "system", encoding="utf-8"
    )
    (tree.vm_dir / "data" / "Android.qcow2").write_text("userdata", encoding="utf-8")
    (tree.vm_dir / "src" / "Android" / "GSI.img").write_text("gsi", encoding="utf-8")


def test_android_links_userdata_and_gsi(
    tree: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The overlay, the userdata disk, and a fetched GSI are hard links."""
    _darwin(monkeypatch)
    (tree.plist_dir / "Android-config.plist").write_text("<plist/>", encoding="utf-8")
    _android_images(tree)
    tree.descriptor(_android(gsi_url="https://example.invalid/gsi.zip"), name="Android")
    transfer.unpack(tree.options())
    data = tree.vm_dir / "Android.utm" / "Data"
    assert os.path.samefile(
        data / "system disk.qcow2", tree.vm_dir / "data" / "Android (system).qcow2"
    )
    assert os.path.samefile(
        data / "user data.qcow2", tree.vm_dir / "data" / "Android.qcow2"
    )
    assert os.path.samefile(
        data / "GSI disk.qcow2", tree.vm_dir / "src" / "Android" / "GSI.img"
    )


def test_android_gsi_is_skipped_without_a_url(
    tree: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A guest that never fetched a GSI has no GSI disk to link."""
    _darwin(monkeypatch)
    (tree.plist_dir / "Android-config.plist").write_text("<plist/>", encoding="utf-8")
    _android_images(tree)
    tree.descriptor(_android(gsi_url=None), name="Android")
    transfer.unpack(tree.options())
    assert not (tree.vm_dir / "Android.utm" / "Data" / "GSI disk.qcow2").exists()


def test_a_missing_android_userdata_skips_the_bundle(
    tree: _Tree,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A bundle without its userdata disk would boot an empty guest."""
    _darwin(monkeypatch)
    (tree.plist_dir / "Android-config.plist").write_text("<plist/>", encoding="utf-8")
    (tree.vm_dir / "data" / "Android (system).qcow2").write_text(
        "system", encoding="utf-8"
    )
    tree.descriptor(_android(gsi_url=None), name="Android")
    transfer.unpack(tree.options())
    assert "Android userdata missing" in capsys.readouterr().err
    assert not (tree.vm_dir / "Android.utm" / "config.plist").exists()


def test_a_missing_libvirt_domain_is_warned(
    tree: _Tree,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The domain XML comes from the applied NixOS config."""
    monkeypatch.setattr(transfer.platform, "system", lambda: "Linux")
    tree.descriptor(_nixos(), name="NixOS")
    transfer.unpack(tree.options())
    assert "libvirt domain XML not found" in capsys.readouterr().err


def test_a_libvirt_domain_is_defined(
    tree: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An enabled guest is defined once its domain XML and disk exist."""
    monkeypatch.setattr(transfer.platform, "system", lambda: "Linux")
    (tree.domain_dir / "NixOS-domain.xml").write_text("<domain/>", encoding="utf-8")
    _system_image(tree)
    (tree.vm_dir / "data" / "NixOS.qcow2").write_text("disk", encoding="utf-8")
    ran: list[tuple[str, ...]] = []
    monkeypatch.setattr(transfer.stream, "run", _record_argv(ran))
    tree.descriptor(_nixos(), name="NixOS")
    transfer.unpack(tree.options())
    assert ran == [("virsh", "define", str(tree.domain_dir / "NixOS-domain.xml"))]


def test_windows_reports_only_the_rendered_scripts(
    tree: _Tree,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Windows has no hypervisor domain, so the scripts are the whole product."""
    monkeypatch.setattr(transfer.platform, "system", lambda: "MSYS_NT-10.0")
    tree.descriptor(_nixos(), name="NixOS")
    transfer.unpack(tree.options())
    assert "no bundle/domain to regenerate" in capsys.readouterr().out
    assert (tree.vm_dir / "scripts" / "start-NixOS.ps1").is_file()


def test_a_dry_run_changes_nothing(
    tree: _Tree,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A dry run reports the work without writing a script or a bundle."""
    _darwin(monkeypatch)
    (tree.plist_dir / "NixOS-config.plist").write_text("<plist/>", encoding="utf-8")
    tree.descriptor(_nixos(), name="NixOS")
    transfer.unpack(tree.options(dry_run=True))
    captured = capsys.readouterr()
    assert "[dry-run]" in captured.out
    assert "nothing was regenerated" in captured.out
    assert not (tree.vm_dir / "scripts" / "start-NixOS.sh").exists()
    assert not (tree.vm_dir / "NixOS.utm").exists()


def test_the_summary_names_the_descriptor_count(
    tree: _Tree,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The closing line says how many descriptors the run regenerated."""
    _darwin(monkeypatch)
    tree.descriptor(_nixos(), name="NixOS")
    tree.descriptor(_nixos(enabled=False, vm_id="Off"), name="Off")
    transfer.unpack(tree.options())
    assert "summary: regenerated wrappers from descriptors" in (capsys.readouterr().out)


def test_a_descriptor_is_read_as_a_manifest_guest(
    tree: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The descriptor's fields, not the manifest, decide what is rendered."""
    _darwin(monkeypatch)
    (tree.plist_dir / "Off-config.plist").write_text("<plist/>", encoding="utf-8")
    tree.descriptor(_nixos(enabled=False, vm_id="Off"), name="Off")
    rendered: list[manifest.Vm] = []
    monkeypatch.setattr(
        transfer.scripts,
        "start_documents",
        lambda vm, *_, **__: (rendered.append(vm), ())[1],
    )
    monkeypatch.setattr(transfer.scripts, "stop_documents", lambda *_, **__: ())
    transfer.unpack(tree.options())
    assert [(vm.id, vm.type, vm.enabled) for vm in rendered] == [
        ("Off", "NixOS", False)
    ]
