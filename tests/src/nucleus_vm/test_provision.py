"""Tests for ``setup``: which guests are provisioned and what each host writes.

Every external tool is the conftest stub, which records its argv and answers from
the environment, so the tests prove the arguments the implementation built rather
than the state of this machine. ``_SYSTEM`` is patched wherever the implementation
branches on it, so a run is never tied to the host the suite happens to execute
on.
"""

from dataclasses import replace
from pathlib import Path

import pytest

from nucleus.core import process, stream
from nucleus_vm import console, context, manifest, provision, provision_marker
from nucleus_vm.credentials import Credentials
from nucleus_vm.options import Options

from .conftest import Tree, posix_double

"""Public API of this test module."""
__all__ = ()

"""The manifest fields every fixture document carries."""
_BASE = {"portForwards": [], "macAddressPrefix": "52", "hostname": "Guest"}

"""The Android userdata size the fixture manifest asks for, in bytes."""
_ANDROID_DISK = 64_000_000_000


def _credentials() -> Credentials:
    """Return a fixture credential set."""
    return Credentials(
        owner="owner", username="user", password="secret", ssh_public_key=None
    )


def _resolved(tree: Tree, *, credentials: Credentials | None = None) -> context.Context:
    """Return the context ``tree``'s checkout resolves to, holding ``credentials``."""
    base = context.build(Options(repo_root=tree.repo.as_posix()))
    return replace(base, credentials=credentials)


def _vm(resolved: context.Context, vm_id: str) -> manifest.Vm:
    """Return the manifest entry ``vm_id`` names."""
    vm = manifest.find(resolved.vms, vm_id)
    assert vm is not None
    return vm


def _system_image(resolved: context.Context, vm_type: str) -> Path:
    """Create and return the type-scoped system image ``vm_type`` validates against."""
    image = resolved.system_image(vm_type)
    image.parent.mkdir(parents=True, exist_ok=True)
    image.write_bytes(b"qcow2")
    return image


def _tool(call: tuple[str, ...]) -> tuple[str, str]:
    """Return the program and its first argument from one recorded stub call."""
    return call[0], call[1].split()[0]


def test_selection_without_names_takes_every_enabled_host_guest(tree: Tree) -> None:
    """No name means every guest the manifest enables for this host."""
    resolved = _resolved(tree)

    selected = provision._selected(resolved, Options())

    assert tuple(vm.id for vm in selected) == ("Android", "NixOS")


def test_selection_with_names_takes_exactly_those(tree: Tree) -> None:
    """A named guest is taken even when the manifest disables it."""
    resolved = _resolved(tree)

    selected = provision._selected(resolved, Options(arguments=("Windows", "NixOS")))

    assert tuple(vm.id for vm in selected) == ("Windows", "NixOS")


def test_selection_rejects_an_unknown_name(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """A name the manifest does not hold abandons the run."""
    resolved = _resolved(tree)

    with pytest.raises(console.VmError, match="Ghost"):
        provision._selected(resolved, Options(arguments=("Ghost",)))

    assert "VM 'Ghost' not found in manifest" in capsys.readouterr().err


@posix_double
def test_setup_skips_a_disabled_guest_unless_it_is_named(
    tree: Tree,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The disabled guest is provisioned only when the run names it."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(provision, "_SYSTEM", "Windows")
    monkeypatch.setattr(provision.sync, "run", lambda options: 0)

    assert provision.setup(Options(repo_root=tree.repo.as_posix())) == 0
    assert "Windows QEMU VM 'Windows'" not in capsys.readouterr().out

    named = Options(repo_root=tree.repo.as_posix(), arguments=("Windows",))
    assert provision.setup(named) == 0
    captured = capsys.readouterr()
    assert "Windows QEMU VM 'Windows'" in captured.out
    assert captured.out.endswith("VM: done\n")


def test_an_usable_image_is_returned(
    tree: Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An image that exists and meets its minimum size is the one returned."""
    resolved = _resolved(tree)
    image = _system_image(resolved, "NixOS")
    monkeypatch.setenv("QEMU_SIZE", "10000000000")

    assert provision._usable_image(_vm(resolved, "NixOS"), resolved) == image


def test_a_missing_image_warns_and_yields_none(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """A build that has not produced the image yet skips only this guest."""
    resolved = _resolved(tree)

    assert provision._usable_image(_vm(resolved, "NixOS"), resolved) is None

    assert "image not found" in capsys.readouterr().err


@posix_double
def test_an_undersized_image_warns_and_yields_none(
    tree: Tree, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An image below the manifest minimum is reported as invalid."""
    resolved = _resolved(tree)
    _system_image(resolved, "NixOS")
    monkeypatch.setenv("QEMU_SIZE", "0")

    assert provision._usable_image(_vm(resolved, "NixOS"), resolved) is None

    assert "pre-built image is invalid for 'NixOS'" in capsys.readouterr().err


@posix_double
def test_a_missing_data_disk_is_created_as_an_overlay(
    tree: Tree,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Creation passes the system image as the overlay's backing file.

    The run happens in ``tmp_path`` because the ``qemu-img`` stub writes the
    file its second argv names, which is the ``-f`` flag here.
    """
    monkeypatch.chdir(tmp_path)
    resolved = _resolved(tree)
    vm = _vm(resolved, "NixOS")
    target = resolved.disk(vm.id)
    base = resolved.system_image(vm.type)

    assert provision._ensure_disk(vm, resolved, Options()) is True

    assert ("qemu-img", f"create -f qcow2 -b {base} -F qcow2 {target}") in tree.calls()
    assert f"data disk ready: {target}" in capsys.readouterr().out


def test_an_existing_data_disk_is_left_alone(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """An existing disk is named and not recreated."""
    resolved = _resolved(tree)
    vm = _vm(resolved, "NixOS")
    target = resolved.disk(vm.id)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"qcow2")

    assert provision._ensure_disk(vm, resolved, Options()) is True

    assert not any(_tool(call) == ("qemu-img", "create") for call in tree.calls())
    assert f"data disk already exists: {target}" in capsys.readouterr().out


def test_a_dry_run_reports_the_data_disk_without_creating_it(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """A dry run names the disk it would create and writes nothing."""
    resolved = _resolved(tree)
    vm = _vm(resolved, "NixOS")
    target = resolved.disk(vm.id)

    assert provision._ensure_disk(vm, resolved, Options(dry_run=True)) is True

    assert not target.exists()
    assert tree.calls() == ()
    assert f"[dry-run] ensure data disk: {target}" in capsys.readouterr().out


def _marked(resolved: context.Context, vm_id: str, body: str) -> Path:
    """Write ``body`` into ``vm_id``'s marker and return the marker path."""
    marker = provision_marker.marker_for(resolved.disk(vm_id))
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(body, encoding="utf-8")
    return marker


def test_drift_reporting_is_silent_when_the_marker_matches(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """A disk built from the current inputs is reported as nothing at all."""
    credentials = _credentials()
    resolved = _resolved(tree, credentials=credentials)
    vm = _vm(resolved, "NixOS")
    expected = provision_marker.fingerprint(vm, resolved.vms_dir, credentials)
    _marked(resolved, vm.id, f"{expected}\n")

    provision._report_drift(vm, resolved)

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_drift_reporting_rewrites_an_android_marker(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """Android userdata is never injected, so its marker is refreshed here."""
    credentials = _credentials()
    resolved = _resolved(tree, credentials=credentials)
    vm = _vm(resolved, "Android")
    marker = _marked(resolved, vm.id, "stale\n")

    provision._report_drift(vm, resolved)

    expected = provision_marker.fingerprint(vm, resolved.vms_dir, credentials)
    assert marker.read_text(encoding="utf-8") == f"{expected}\n"
    assert capsys.readouterr().out == ""


def test_drift_reporting_advises_injection_for_other_types(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """A non-Android guest is left alone and told how to re-inject in place."""
    credentials = _credentials()
    resolved = _resolved(tree, credentials=credentials)
    vm = _vm(resolved, "NixOS")
    marker = _marked(resolved, vm.id, "stale\n")

    provision._report_drift(vm, resolved)

    assert marker.read_text(encoding="utf-8") == "stale\n"
    assert "run 'nucleus vm inject NixOS' to re-inject in place" in (
        capsys.readouterr().out
    )


def test_drift_reporting_is_skipped_without_credentials(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """No credentials means no fingerprint, so no drift is claimed."""
    resolved = _resolved(tree)
    vm = _vm(resolved, "NixOS")
    marker = _marked(resolved, vm.id, "stale\n")

    provision._report_drift(vm, resolved)

    assert marker.read_text(encoding="utf-8") == "stale\n"
    assert capsys.readouterr().out == ""


def test_a_macos_guest_stays_on_tart_in_utm_setup(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """UTM never bundles a macOS guest, so nothing is created for it."""
    resolved = _resolved(tree)
    vm = manifest.Vm(
        id="MacBook",
        type="macOS",
        document={**_BASE, "enabled": True, "name": "MacBook"},
    )

    provision._setup_utm(resolved, Options(), vm)

    assert not (resolved.vm_dir / "MacBook.utm").exists()
    assert tree.calls() == ()
    assert "stays on Tart runtime" in capsys.readouterr().out


def test_setup_macos_warns_when_tart_has_no_such_vm(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """A macOS guest Tart never built is named and skipped."""
    resolved = _resolved(tree)
    vm = manifest.Vm(
        id="MacBook",
        type="macOS",
        document={**_BASE, "enabled": True, "name": "MacBook"},
    )

    provision._setup_macos(resolved, Options(), vm)

    captured = capsys.readouterr()
    assert "tart VM 'MacBook' not found, Packer build may have failed" in captured.err
    assert not (resolved.vm_dir / "MacBook.utm").exists()


@posix_double
def test_setup_macos_reports_a_registered_tart_vm(
    tree: Tree, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A macOS guest Tart lists is reported ready and touches no disk."""
    resolved = _resolved(tree)
    vm = manifest.Vm(
        id="MacBook",
        type="macOS",
        document={**_BASE, "enabled": True, "name": "MacBook"},
    )
    monkeypatch.setenv("TART_TABLE", "local  MacBook\n")

    provision._setup_macos(resolved, Options(), vm)

    assert (
        "tart VM ready: MacBook, start with tart run MacBook" in capsys.readouterr().out
    )
    assert not any(_tool(call)[0] == "qemu-img" for call in tree.calls())


@posix_double
def test_setup_macos_defers_a_non_macos_guest_to_utm(
    tree: Tree, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every other type gets its UTM bundle, backed by the type image."""
    monkeypatch.chdir(tmp_path)
    resolved = _resolved(tree)
    vm = _vm(resolved, "NixOS")
    base = _system_image(resolved, vm.type)
    monkeypatch.setenv("QEMU_SIZE", "10000000000")

    provision._setup_macos(resolved, Options(), vm)

    bundle = resolved.vm_dir / "NixOS.utm"
    target = resolved.disk(vm.id)
    assert (bundle / "Data").is_dir()
    assert ("qemu-img", f"create -f qcow2 -b {base} -F qcow2 {target}") in tree.calls()


def test_a_linux_guest_without_an_image_is_only_named(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """A libvirt guest whose image is unusable gets no disk, only its name."""
    resolved = _resolved(tree)
    vm = _vm(resolved, "NixOS")

    provision._setup_linux(resolved, Options(), vm)

    assert not resolved.disk(vm.id).exists()
    assert not any(_tool(call) == ("qemu-img", "create") for call in tree.calls())
    captured = capsys.readouterr()
    assert "configuring libvirt VM 'NixOS', hosts MacBook, NixOS" in captured.out
    assert "image not found" in captured.err


@posix_double
def test_windows_android_userdata_is_created_when_absent(
    tree: Tree,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A missing Android userdata disk is created at the manifest size."""
    monkeypatch.chdir(tmp_path)
    resolved = _resolved(tree)
    vm = _vm(resolved, "Android")
    target = resolved.disk(vm.id)

    provision._setup_windows(resolved, Options(), vm)

    assert (
        "qemu-img",
        f"create -f qcow2 {target} {_ANDROID_DISK}",
    ) in tree.calls()
    assert f"creating Android userdata disk for 'Android', {_ANDROID_DISK} bytes" in (
        capsys.readouterr().out
    )


@posix_double
def test_windows_android_userdata_grows_only(
    tree: Tree, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A smaller disk grows to the manifest size and a larger one is left alone."""
    resolved = _resolved(tree)
    vm = _vm(resolved, "Android")
    target = resolved.disk(vm.id)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"qcow2")
    monkeypatch.setenv("QEMU_SIZE", "1000")

    provision._setup_windows(resolved, Options(), vm)

    assert ("qemu-img", f"resize {target} {_ANDROID_DISK}") in tree.calls()
    assert "grow-only" in capsys.readouterr().out

    monkeypatch.setenv("QEMU_SIZE", str(_ANDROID_DISK * 2))
    provision._setup_windows(resolved, Options(), vm)

    resizes = [call for call in tree.calls() if _tool(call) == ("qemu-img", "resize")]
    assert resizes == [("qemu-img", f"resize {target} {_ANDROID_DISK}")]
    assert "already exists" in capsys.readouterr().out


def test_the_tart_probe_is_hidden(monkeypatch: pytest.MonkeyPatch) -> None:
    """The Tart listing feeds the registration check, so it stays hidden."""
    calls: list[dict[str, object]] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the probe options and answer with no guests."""
        calls.append(dict(options))
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(provision.shutil, "which", lambda name: "/usr/bin/tart")
    monkeypatch.setattr(provision.stream, "run", run)
    assert provision._tart_names() == ()
    assert calls[0]["display"] is stream.Display.HIDDEN
    assert calls[0]["reason"] is stream.HiddenReason.PROTOCOL
    assert "out" not in calls[0]
    assert "err" not in calls[0]


def test_tart_names_are_empty_without_tart(
    tree: Tree, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An absent Tart registers no guests, which is not an error."""
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))

    assert provision._tart_names() == ()
    assert tree.calls() == ()


@posix_double
def test_tart_names_parse_the_listing(
    tree: Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second column of every row after the header is a registered name."""
    monkeypatch.setenv("TART_TABLE", "local  Guest\nlocal  Second\n")

    assert provision._tart_names() == ("Guest", "Second")
    assert ("tart", "list") in tree.calls()


@posix_double
def test_tart_names_are_empty_when_the_listing_fails(
    tree: Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A listing Tart refuses leaves the registration set empty."""
    monkeypatch.setenv("TART_LIST_FAIL", "1")

    assert provision._tart_names() == ()
