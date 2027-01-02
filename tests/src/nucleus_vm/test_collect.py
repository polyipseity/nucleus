"""Tests for ``gc`` and ``pack``: what the keep-set preserves and what it clears."""

import json
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core import process, stream
from nucleus_vm import cli, collect, context

from .conftest import Tree, posix_double, running_probe

"""Public API of this test module (empty)."""
__all__ = ()


def _run(*arguments: str) -> int:
    """Run the command with ``arguments`` and return its status."""
    return cli.main(Invocation("vm", arguments, frozenset(), {}))


def _repo(tree: Tree) -> tuple[str, ...]:
    """Return the leading arguments that name ``tree``'s checkout."""
    return ("--repo-root", tree.repo.as_posix())


def _seed(tree: Tree) -> dict[str, Path]:
    """Create one stale artifact of every class GC scans."""
    stale_disk = tree.vm_dir / "src" / "NixOS" / "old.qcow2"
    stale_disk.write_bytes(b"disk")
    stale_data = tree.vm_dir / "data" / "Ghost.qcow2"
    stale_data.write_bytes(b"disk")
    stale_marker = tree.vm_dir / "data" / "Ghost.qcow2.vm-provision-sha256"
    stale_marker.write_text("abc\n", encoding="utf-8")
    ghost_type = tree.vm_dir / "src" / "Ghost"
    ghost_type.mkdir()
    orphan_marker = ghost_type / "system image.vm-type-config-sha256"
    orphan_marker.write_text("abc\n", encoding="utf-8")
    descriptor = tree.vm_dir / "Ghost.vm.json"
    descriptor.write_text("{}\n", encoding="utf-8")
    return {
        "disk": stale_disk,
        "data": stale_data,
        "marker": stale_marker,
        "type_marker": orphan_marker,
        "descriptor": descriptor,
    }


def test_the_gc_listing_probes_are_hidden(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both hypervisor listings feed a keep-set, so neither prints."""
    calls: list[dict[str, object]] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the probe options and answer with one orphan name."""
        calls.append(dict(options))
        return process.Completed(
            argv=tuple(argv), returncode=0, stdout="Ghost\n", stderr=""
        )

    monkeypatch.setattr(collect.stream, "run", run)
    monkeypatch.setattr(collect.tools, "which", lambda name: True)
    resolved = context.Context(
        repo_root=Path(),
        host="MacBook",
        home=Path(),
        vm_dir=Path(),
        src_dir=Path(),
        manifest=Path(),
        vms_dir=Path(),
        templates_dir=Path(),
        accelerator="",
        vms=(),
    )
    collect._tart_vms(resolved, ("Android",), dry_run=True)
    collect._libvirt_vms(("Android",), dry_run=True)
    assert len(calls) == 2
    for options in calls:
        assert options["display"] is stream.Display.HIDDEN
        assert options["reason"] is stream.HiddenReason.PROTOCOL
        assert "out" not in options
        assert "err" not in options


def test_gc_dry_run_reports_every_orphan_and_removes_nothing(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """A dry run names each artifact and leaves every one in place.

    The data disk stays out of the report, because ``--gc-data`` is off.
    """
    seeded = _seed(tree)
    assert _run(*_repo(tree), "gc", "--dry-run") == 0
    out = capsys.readouterr().out
    assert "GC — removing non-provisioned disk image: " in out
    assert "GC — removing orphaned VM descriptor: " in out
    assert str(seeded["data"]) not in out
    assert all(path.exists() for path in seeded.values())
    assert not any(call[0] == "safe-rm" for call in tree.calls())
    assert out.splitlines()[-2:] == ["VM: GC — done", "VM: done"]


@posix_double
def test_gc_removes_orphans_through_the_recoverable_transport(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every removal goes through the safe-delete transport, never a raw unlink."""
    seeded = _seed(tree)
    assert _run(*_repo(tree), "gc") == 0
    assert not seeded["disk"].exists()
    assert not seeded["type_marker"].exists()
    assert not seeded["descriptor"].exists()
    removals = [call for call in tree.calls() if call[0] == "safe-rm"]
    assert len(removals) == 3
    assert "GC — removing orphaned VM descriptor: " in capsys.readouterr().out


@posix_double
def test_gc_keeps_the_data_disks_without_the_data_flag(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """``data/`` is only scanned with ``--gc-data``."""
    seeded = _seed(tree)
    assert _run(*_repo(tree), "gc") == 0
    assert seeded["data"].exists()
    assert seeded["marker"].exists()


@posix_double
def test_gc_disabled_narrows_the_keep_set_to_the_host(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--gc-disabled`` clears artifacts of a disabled guest on this host."""
    windows_image = tree.vm_dir / "src" / "Windows"
    windows_image.mkdir(parents=True)
    image = windows_image / "system image.qcow2"
    image.write_bytes(b"disk")
    marker = windows_image / "system image.vm-type-config-sha256"
    marker.write_text("abc\n", encoding="utf-8")
    assert _run(*_repo(tree), "gc", "--gc-disabled", "--gc-data") == 0
    assert not image.exists()
    assert not marker.exists()
    assert "GC — including disabled VM entries, --gc-disabled..." in (
        capsys.readouterr().out
    )


def test_gc_keeps_the_type_image_every_manifest_entry_references(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """The default keep-set is every manifest id, enabled or not."""
    image = tree.vm_dir / "src" / "Windows"
    image.mkdir(parents=True)
    kept = image / "system image.qcow2"
    kept.write_bytes(b"disk")
    assert _run(*_repo(tree), "gc") == 0
    assert kept.exists()


@pytest.mark.skipif(
    __import__("sys").platform != "darwin", reason="Tart only runs on macOS"
)
def test_gc_deletes_a_tart_entry_no_manifest_entry_names(
    tree: Tree, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The registered set comes from Tart, not from the manifest."""
    monkeypatch.setenv("TART_TABLE", "local  Ghost\n")
    assert _run(*_repo(tree), "gc") == 0
    assert ("tart", "delete Ghost") in tree.calls()
    assert "GC — removing non-provisioned Tart VM: Ghost" in capsys.readouterr().out


def test_a_dry_run_tart_gc_deletes_nothing(
    tree: Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The dry run still reports but never calls ``tart delete``."""
    monkeypatch.setenv("TART_TABLE", "local  Ghost\n")
    assert _run(*_repo(tree), "gc", "--dry-run") == 0
    assert ("tart", "delete Ghost") not in tree.calls()


def test_pack_is_a_dry_run_unless_forced(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """Pack prints planned removals and removes nothing without ``--force``."""
    bundle = tree.vm_dir / "NixOS.utm"
    bundle.mkdir()
    script = tree.vm_dir / "scripts" / "start-NixOS.sh"
    script.write_text("#!/bin/sh\n", encoding="utf-8")
    assert _run(*_repo(tree), "pack") == 0
    out = capsys.readouterr().out
    assert "pack — removing regenerable UTM bundle: " in out
    assert "pack — dry-run: nothing was removed, pass --force to perform" in out
    assert bundle.exists() and script.exists()
    assert not any(call[0] == "safe-rm" for call in tree.calls())


@posix_double
def test_pack_force_removes_the_regenerable_artifacts(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--force`` removes bundles, generated scripts, and transient build dirs."""
    bundle = tree.vm_dir / "NixOS.utm"
    bundle.mkdir()
    script = tree.vm_dir / "scripts" / "start-NixOS.sh"
    script.write_text("#!/bin/sh\n", encoding="utf-8")
    packer = tree.vm_dir / "src" / "NixOS" / "Packer"
    packer.mkdir()
    payload = tree.vm_dir / "data" / "NixOS.qcow2"
    payload.write_bytes(b"disk")
    assert _run(*_repo(tree), "pack", "--force") == 0
    assert not bundle.exists()
    assert not script.exists()
    assert not packer.exists()
    assert payload.exists()


@running_probe
@posix_double
def test_pack_refuses_while_a_vm_runs(
    tree: Tree, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A running guest may be writing its bundle, so pack refuses."""
    monkeypatch.setenv("TART_JSON", json.dumps([{"Name": "NixOS", "Running": True}]))
    assert _run(*_repo(tree), "pack", "--force") == 1
    assert "cannot pack while a VM is running: NixOS" in capsys.readouterr().err
