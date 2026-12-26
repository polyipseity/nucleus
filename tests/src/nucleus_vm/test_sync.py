"""Tests for the ``sync`` dispatch.

The hypervisor calls are all behind :mod:`nucleus.core.stream`, so a test drives
the whole run with a stand-in that records argv and answers by prefix.
"""

import pathlib
import sys
import threading
import time

import pytest

from nucleus.core import process, stream
from nucleus_vm import build, console, context, manifest, sync
from nucleus_vm.options import Options

"""Public API of this module."""
__all__: tuple[str, ...] = ()

"""The manifest body every test starts from: four guests, one disabled."""
_MANIFEST = (
    '{"VMs": ['
    '{"id": "Android", "name": "Android", "type": "Android", "enabled": true,'
    ' "cpus": 4, "ram": "8GB", "diskSize": "64GB", "minImageSize": "4GB",'
    ' "macAddressPrefix": "52", "portForwards": [],'
    ' "Android": {"systemImage": "system.img", "gsiImage": "GSI.img"}},'
    '{"id": "MacBook", "name": "MacBook", "type": "macOS", "enabled": true,'
    ' "cpus": 4, "ram": "8GB", "diskSize": "64GB", "minImageSize": "4GB",'
    ' "macAddressPrefix": "52", "portForwards": []},'
    '{"id": "NixOS", "name": "NixOS", "type": "NixOS", "enabled": true,'
    ' "cpus": 4, "ram": "8GB", "diskSize": "64GB", "minImageSize": "4GB",'
    ' "macAddressPrefix": "52", "portForwards": []},'
    '{"id": "Off", "name": "Off", "type": "NixOS", "enabled": false,'
    ' "cpus": 2, "ram": "4GB", "diskSize": "32GB", "minImageSize": "4GB",'
    ' "macAddressPrefix": "52", "portForwards": []}'
    "]}\n"
)


@pytest.fixture(name="repo")
def _repo(tmp_path: pathlib.Path) -> pathlib.Path:
    """Return a checkout with a manifest and the real templates."""
    manifest_path = tmp_path / "src" / "nucleus_vm" / "manifests" / "VMs.json"
    manifest_path.parent.mkdir(parents=True)
    manifest_path.write_text(_MANIFEST)
    (tmp_path / "src" / "flake.nix").write_text("{}\n")
    source = (
        pathlib.Path(__file__).resolve().parents[3] / "src" / "nucleus_vm" / "templates"
    )
    target = tmp_path / "src" / "nucleus_vm" / "templates"
    target.mkdir(parents=True)
    for template in source.iterdir():
        (target / template.name).write_text(template.read_text())
    return tmp_path


def _resolved(*vms: manifest.Vm) -> context.Context:
    """Return a context carrying only the guests a test needs."""
    return context.Context(
        repo_root=pathlib.Path(),
        host="MacBook",
        home=pathlib.Path(),
        vm_dir=pathlib.Path(),
        src_dir=pathlib.Path(),
        manifest=pathlib.Path(),
        vms_dir=pathlib.Path(),
        templates_dir=pathlib.Path(),
        accelerator="",
        vms=vms,
    )


def _options(repo: pathlib.Path, *arguments: str, dry_run: bool = False) -> Options:
    """Return the options a run needs, rooted at ``repo``."""
    return Options(
        action="sync",
        arguments=arguments,
        dry_run=dry_run,
        repo_root=str(repo),
        vm_dir_override=str(repo / "vms"),
    )


def test_every_manifest_guest_is_rendered_even_when_disabled(
    repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The script writers see the whole manifest, not just the enabled entries."""
    written: list[str] = []
    monkeypatch.setattr(
        sync.descriptor,
        "write_all",
        lambda vms, *_, **__: written.extend(vm.id for vm in vms),
    )
    monkeypatch.setattr(sync.scripts, "write_all", lambda *_, **__: ())
    monkeypatch.setattr(sync.scripts, "prune", lambda *_, **__: ())
    monkeypatch.setattr(sync, "_sync_host", lambda *_, **__: None)
    monkeypatch.setattr(sync, "_warn_running", lambda *_, **__: None)
    sync.run(_options(repo))
    assert written == ["Android", "MacBook", "NixOS", "Off"]


def test_only_the_named_guest_is_rendered(
    repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A named run narrows the render, which is what ``sync <vm>`` means."""
    rendered: list[str] = []
    monkeypatch.setattr(
        sync.scripts,
        "write_all",
        lambda vms, *_, **__: rendered.extend(vm.id for vm in vms),
    )
    monkeypatch.setattr(sync.descriptor, "write_all", lambda *_, **__: ())
    monkeypatch.setattr(sync.scripts, "prune", lambda *_, **__: ())
    monkeypatch.setattr(sync, "_sync_host", lambda *_, **__: None)
    monkeypatch.setattr(sync, "_warn_running", lambda *_, **__: None)
    sync.run(_options(repo, "NixOS"))
    assert rendered == ["NixOS"]


def test_an_unknown_name_is_an_error(repo: pathlib.Path) -> None:
    """A typo must not silently sync nothing."""
    with pytest.raises(console.VmError, match="unknown VM"):
        sync.run(_options(repo, "Nowhere"))


def test_a_running_guest_is_named(
    repo: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A stale running guest is the one thing the operator must act on."""
    monkeypatch.setattr(sync.descriptor, "write_all", lambda *_, **__: ())
    monkeypatch.setattr(sync.scripts, "write_all", lambda *_, **__: ())
    monkeypatch.setattr(sync.scripts, "prune", lambda *_, **__: ())
    monkeypatch.setattr(sync, "_sync_host", lambda *_, **__: None)
    monkeypatch.setattr(manifest, "running_ids", lambda *_, **__: ("NixOS",))
    sync.run(_options(repo))
    assert "NixOS" in capsys.readouterr().err


def test_a_windows_host_has_no_hypervisor_to_define(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Windows refreshes the scripts and stops there."""
    monkeypatch.setattr(sync.platform, "system", lambda: "Windows")
    sync._sync_host(_resolved(), Options())
    assert "no hypervisor domain to define" in capsys.readouterr().out


def test_libvirt_define_is_skipped_without_virsh(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: pathlib.Path,
) -> None:
    """A host that never enabled libvirtd is told what to apply, not crashed."""
    monkeypatch.setattr(sync.tools, "which", lambda name: False)
    sync._sync_libvirt(_resolved(), Options())
    assert "libvirtd may not be enabled yet" in capsys.readouterr().out


def test_a_dry_run_defines_nothing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A dry run reports the command it would run."""
    monkeypatch.setattr(sync.tools, "which", lambda name: True)
    monkeypatch.setattr(sync, "_start_default_network", lambda options: None)
    monkeypatch.setattr(sync, "_LIBVIRT_DIR", pathlib.Path("/nonexistent"))
    sync._sync_libvirt(_resolved(), Options(dry_run=True))
    assert "NixOS VM sync complete" in capsys.readouterr().out


def test_a_failed_define_warns_and_continues(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: pathlib.Path,
) -> None:
    """One bad domain must not stop the remaining guests."""
    domain = tmp_path / "NixOS-domain.xml"
    domain.write_text("<domain/>")
    monkeypatch.setattr(sync.tools, "which", lambda name: True)
    monkeypatch.setattr(sync, "_start_default_network", lambda options: None)
    monkeypatch.setattr(sync, "_LIBVIRT_DIR", tmp_path)

    def fake_run(argv, **kwargs):
        """Return the failure a refused define produces."""
        return process.Completed(argv=tuple(argv), returncode=1, stdout="", stderr="")

    monkeypatch.setattr(sync.stream, "run", fake_run)
    vm = manifest.Vm(id="NixOS", type="NixOS", document={"enabled": True})
    sync._sync_libvirt(_resolved(vm), Options())
    captured = capsys.readouterr()
    assert "virsh define failed" in captured.err
    assert "NixOS VM sync complete" in captured.out


def test_vm_build_and_sync_stream_output(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The build probe and sync child announce and stream before exit."""
    monkeypatch.setenv("NUCLEUS_TEST_SECRET", "must-not-appear")
    real_run = stream.run

    def phase(marker: str, invoke):
        """Run one real child behind the VM stream and return its result."""
        ready = tmp_path / f"{marker}-ready"
        gate = tmp_path / f"{marker}-gate"
        output_lines = (
            ""
            if marker == "build-marker"
            else 'print("sync-error", file=sys.stderr, flush=True)\n'
        )
        if marker == "build-marker":
            output_lines = 'print("Name State")\nprint("macOS running")\n'
        script = (
            "import pathlib, sys, time\n"
            f"sys.stdout.write({marker!r} + '\\n')\n"
            "sys.stdout.flush()\n"
            f"pathlib.Path({str(ready)!r}).touch()\n"
            f"while not pathlib.Path({str(gate)!r}).exists():\n"
            "    time.sleep(0.02)\n"
            "import sys\n" + output_lines + "raise SystemExit(0)\n"
        )
        observed: list[tuple[tuple[str, ...], dict[str, object]]] = []

        def fake_run(command, **options):
            """Record the VM stream options and run a real child process."""
            observed.append((tuple(command), dict(options)))
            if options.get("out") is None:
                return real_run(
                    (sys.executable, "-c", script),
                    display=options["display"],
                    label=options["label"],
                    shown_argv=tuple(command),
                    check=False,
                )
            return real_run(
                (sys.executable, "-c", script),
                display=options["display"],
                label=options["label"],
                shown_argv=tuple(command),
                check=False,
                out=options.get("out"),
                err=options.get("err"),
            )

        monkeypatch.setattr(stream, "run", fake_run)
        results: list[object] = []
        errors: list[BaseException] = []

        def run() -> None:
            """Run the production call and record its result or error."""
            try:
                results.append(invoke())
            except BaseException as error:  # noqa: BLE001 -- asserted below
                errors.append(error)

        thread = threading.Thread(target=run)
        thread.start()
        output = ""
        error = ""
        deadline = time.monotonic() + 5
        try:
            while time.monotonic() < deadline:
                captured = capsys.readouterr()
                output += captured.out
                error += captured.err
                if ready.exists() and marker in output + error:
                    break
                time.sleep(0.02)
            assert thread.is_alive()
            assert ready.exists()
            assert marker in output + error
            gate.write_text("release", encoding="utf-8")
        finally:
            if thread.is_alive():
                gate.write_text("release", encoding="utf-8")
            thread.join(timeout=5)
        captured = capsys.readouterr()
        output += captured.out
        error += captured.err
        assert not thread.is_alive()
        assert errors == []
        assert f"vm: {marker}" in output + error
        assert observed
        assert all(options["display"] is stream.Display.LIVE for _, options in observed)
        assert all(options["label"] == "vm" for _, options in observed)
        assert "must-not-appear" not in output
        assert "must-not-appear" not in error
        return results, output, error, observed

    monkeypatch.setattr(build.shutil, "which", lambda name: "/usr/bin/" + name)
    built, _, build_error, build_options = phase(
        "build-marker", lambda: build._tart_names()
    )
    assert built
    assert "vm: running tart list" in build_error
    assert build_options[0][0] == ("tart", "list")
    synced, _, sync_error, sync_options = phase(
        "sync-marker", lambda: sync._virsh("list")
    )
    assert synced == [True]
    assert "vm: running virsh list" in sync_error
    assert sync_options[0][0] == ("virsh", "list")
