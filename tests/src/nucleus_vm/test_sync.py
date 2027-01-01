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
from nucleus_vm import build, console, context, manifest, sync, utm
from nucleus_vm.options import Options

"""Public API of this module."""
__all__: tuple[str, ...] = ()

"""A realistic ``utmctl list`` table with a separator row and a spaced name."""
_UTM_LIST = """UUID                                    Status    Name
--------------------------------------  --------  ---------------
E6F0D7E0-0000-0000-0000-000000000000  stopped   Android
4A0C1D2E-1111-1111-1111-111111111111  started   NixOS VM
"""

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


def _install_utm_output(
    monkeypatch: pytest.MonkeyPatch, text: str
) -> list[tuple[tuple[str, ...], dict[str, object]]]:
    """Record every stream call and answer with ``text`` on stdout."""
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the call and return a successful result carrying ``text``."""
        calls.append((tuple(argv), dict(options)))
        return process.Completed(argv=tuple(argv), returncode=0, stdout=text, stderr="")

    monkeypatch.setattr(sync.stream, "run", run)
    return calls


def test_registered_names_reads_the_name_column(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The registered set holds guest names, not the UUID column."""
    _install_utm_output(monkeypatch, _UTM_LIST)
    assert sync._registered_names() == ("Android", "NixOS VM")


def test_the_utm_probe_is_hidden(monkeypatch: pytest.MonkeyPatch) -> None:
    """The listing probe is machine-read, so it stays out of the console."""
    calls = _install_utm_output(monkeypatch, _UTM_LIST)
    sync._registered_names()
    options = calls[0][1]
    assert options["display"] is stream.Display.HIDDEN
    assert options["reason"] is stream.HiddenReason.PROTOCOL
    assert "out" not in options
    assert "err" not in options


def test_a_registered_vm_syncs_without_waiting_or_printing_the_table(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A registered guest finishes on the first lookup with no table storm."""
    calls = _install_utm_output(monkeypatch, _UTM_LIST)
    vm = manifest.Vm(id="Android", type="Android", document={"enabled": True})
    vm_dir = tmp_path / "vms"
    data = vm_dir / "data"
    source = vm_dir / "src" / "Android"
    data.mkdir(parents=True)
    source.mkdir(parents=True)
    templates = tmp_path / "templates"
    templates.mkdir()
    template = templates / "Android-config.plist"
    template.write_text(
        "".join(f"<key>{key}</key>\n" for key in utm._REQUIRED_KEYS),
        encoding="utf-8",
    )
    bundle = vm_dir / "Android.utm"
    (bundle / "Data").mkdir(parents=True)
    (bundle / "config.plist").write_text(
        template.read_text(encoding="utf-8"), encoding="utf-8"
    )
    (data / "Android.qcow2").write_text("disk", encoding="utf-8")
    (source / "system image.qcow2").write_text("base", encoding="utf-8")
    waited: list[str] = []
    utm.sync_one(
        vm,
        bundle,
        data_dir=data,
        system_image=source / "system image.qcow2",
        template_dir=templates,
        registered=sync._registered_names,
        open_bundle=lambda path: False,
        deregister=lambda name: False,
        wait_registered=lambda name: waited.append(name) or True,
        dry_run=False,
    )
    out = capsys.readouterr().out
    assert waited == []
    assert "UTM VM already registered: Android" in out
    assert "UUID" not in out
    assert "stopped" not in out
    assert calls
    assert all(options["display"] is stream.Display.HIDDEN for _argv, options in calls)


def test_a_failed_utm_probe_reports_once_and_skips_registration_repair(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failed utmctl listing reports once and never opens or waits on a guest."""
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the probe and return the failure utmctl exiting 134 gives."""
        calls.append((tuple(argv), dict(options)))
        return process.Completed(argv=tuple(argv), returncode=134, stdout="", stderr="")

    monkeypatch.setattr(sync.stream, "run", run)
    opened: list[pathlib.Path] = []
    waited: list[str] = []
    deleted: list[str] = []
    monkeypatch.setattr(
        sync, "_open_bundle", lambda bundle: opened.append(bundle) or True
    )
    monkeypatch.setattr(
        sync, "_wait_registered", lambda name: waited.append(name) or True
    )
    monkeypatch.setattr(sync, "_deregister", lambda name: deleted.append(name) or True)
    vm = manifest.Vm(id="Android", type="Android", document={"enabled": True})
    vm_dir = tmp_path / "vms"
    data = vm_dir / "data"
    source = vm_dir / "src" / "Android"
    data.mkdir(parents=True)
    source.mkdir(parents=True)
    templates = tmp_path / "templates"
    templates.mkdir()
    template = templates / "Android-config.plist"
    template.write_text(
        "".join(f"<key>{key}</key>\n" for key in utm._REQUIRED_KEYS),
        encoding="utf-8",
    )
    bundle = vm_dir / "Android.utm"
    (bundle / "Data").mkdir(parents=True)
    (bundle / "config.plist").write_text(
        template.read_text(encoding="utf-8"), encoding="utf-8"
    )
    (data / "Android.qcow2").write_text("disk", encoding="utf-8")
    (source / "system image.qcow2").write_text("base", encoding="utf-8")
    with pytest.raises(console.VmError, match="status 134"):
        utm.sync_one(
            vm,
            bundle,
            data_dir=data,
            system_image=source / "system image.qcow2",
            template_dir=templates,
            registered=sync._registered_names,
            open_bundle=sync._open_bundle,
            deregister=sync._deregister,
            wait_registered=sync._wait_registered,
            dry_run=False,
        )
    assert capsys.readouterr().err.count("utmctl list failed with status 134") == 1
    assert len(calls) == 1
    assert opened == []
    assert waited == []
    assert deleted == []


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
    """The sync child streams live while the build probe stays hidden."""
    monkeypatch.setenv("NUCLEUS_TEST_SECRET", "must-not-appear")
    real_run = stream.run

    def phase(marker: str, invoke, *, streamed: bool):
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
            return real_run(
                (sys.executable, "-c", script),
                display=options["display"],
                reason=options.get("reason"),
                label=options["label"],
                check=False,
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
                if ready.exists() and (not streamed or marker in output + error):
                    break
                time.sleep(0.02)
            assert thread.is_alive()
            assert ready.exists()
            if streamed:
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
        if streamed:
            assert f"vm: {marker}" in output + error
        else:
            assert marker not in output + error
        assert observed
        expected = stream.Display.LIVE if streamed else stream.Display.HIDDEN
        assert all(options["display"] is expected for _, options in observed)
        if not streamed:
            assert all(
                options["reason"] is stream.HiddenReason.PROTOCOL
                for _, options in observed
            )
        assert all(options["label"] == "vm" for _, options in observed)
        assert "must-not-appear" not in output
        assert "must-not-appear" not in error
        return results, output, error, observed

    monkeypatch.setattr(build.shutil, "which", lambda name: "/usr/bin/" + name)
    built, _, build_error, build_options = phase(
        "build-marker", lambda: build._tart_names(), streamed=False
    )
    assert built
    assert "vm: running" not in build_error
    assert build_options[0][0] == ("tart", "list")
    synced, _, sync_error, sync_options = phase(
        "sync-marker", lambda: sync._virsh("list"), streamed=True
    )
    assert synced == [True]
    assert "vm: running" not in sync_error
    assert sync_options[0][0] == ("virsh", "list")
