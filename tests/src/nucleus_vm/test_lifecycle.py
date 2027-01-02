"""Tests for ``start``, ``stop``, and ``resize``, always through stubs."""

import json
import pathlib
import sys
import threading
import time
from collections.abc import Callable
from typing import NoReturn

import pytest

from nucleus import Invocation
from nucleus.core import process, stream
from nucleus_vm import cli, console, context, lifecycle, manifest, sizes

from .conftest import Tree, child, posix_double, running_probe

"""Public API of this test module (empty)."""
__all__ = ()


def _run(*arguments: str) -> int:
    """Run the command with ``arguments`` and return its status."""
    return cli.main(Invocation("vm", arguments, frozenset(), {}))


def _repo(tree: Tree) -> tuple[str, ...]:
    """Return the leading arguments that name ``tree``'s checkout."""
    return ("--repo-root", tree.repo.as_posix())


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("8GB", 8_000_000_000),
        ("8 GB", 8_000_000_000),
        ("1kB", 1_000),
        ("1MB", 1_000_000),
        ("1GB", 1_000_000_000),
        ("1TB", 1_000_000_000_000),
        ("1kiB", 1_024),
        ("1MiB", 1_048_576),
        ("1GiB", 1_073_741_824),
        ("1TiB", 1_099_511_627_776),
    ],
)
def test_size_grammar_accepts_every_suffix(
    text: str, expected: int, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each documented spelling parses to its exact byte count."""
    assert sizes.parse_size(text) == expected
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(
    "text",
    [
        "",
        "8KB",
        "8",
        "8gb",
        "8  GB",
        "8GB ",
        " 8GB",
        "GB",
        "-1GB",
        "1.5GB",
        "1KiB",
        "8Kb",
        "8KIB",
        "8XB",
    ],
)
def test_size_grammar_rejects_every_malformed_spelling(
    text: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """A malformed size abandons the run with the canonical message."""
    with pytest.raises(Exception, match="invalid size string"):
        sizes.parse_size(text)
    err = capsys.readouterr().err
    assert f"invalid size string '{text}'" in err
    assert (
        "expected a number, an optional space, "
        "and one of kB, MB, GB, TB, kiB, MiB, GiB, or TiB, case-sensitive"
    ) in err


@posix_double
def test_start_never_runs_the_generated_stub(tree: Tree) -> None:
    """The stub delegates here, so running it would start a second dispatch."""
    marker = tree.root / "started"
    script = tree.vm_dir / "scripts" / "start-NixOS.sh"
    script.write_text(f"#!/bin/sh\ntouch '{marker}'\n", encoding="utf-8")
    script.chmod(0o755)
    completed = child(tree).run(*_repo(tree), "start", "NixOS")
    expected = "utmctl" if sys.platform == "darwin" else "virsh"
    assert completed.returncode == 0
    assert (expected, "start NixOS") in tree.calls()
    assert not marker.exists()
    assert "via generated script" not in completed.stdout


@posix_double
def test_stop_never_runs_the_generated_stub(tree: Tree) -> None:
    """``stop`` owns the backend too, so a stale stub cannot run beside it."""
    marker = tree.root / "stopped"
    script = tree.vm_dir / "scripts" / "stop-NixOS.sh"
    script.write_text(f"#!/bin/sh\ntouch '{marker}'\n", encoding="utf-8")
    script.chmod(0o755)
    completed = child(tree).run(*_repo(tree), "stop", "NixOS")
    expected = "utmctl" if sys.platform == "darwin" else "virsh"
    assert completed.returncode == 0
    assert (expected, "shutdown NixOS" if expected == "virsh" else "stop NixOS") in (
        tree.calls()
    )
    assert not marker.exists()


@posix_double
def test_start_through_the_backend_starts_the_guest(tree: Tree) -> None:
    """Starting a guest requires no prior setup."""
    completed = child(tree).run(*_repo(tree), "start", "NixOS")
    expected = "utmctl" if sys.platform == "darwin" else "virsh"
    assert completed.returncode == 0
    assert (expected, "start NixOS") in tree.calls()


def test_start_refuses_an_unknown_vm(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """A VM absent from the manifest is named before any tool runs."""
    assert _run(*_repo(tree), "start", "Ghost") == 1
    assert capsys.readouterr().err == "VM: error: VM 'Ghost' not found in manifest\n"


def test_start_without_a_name_repeats_the_usage(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing name is a shared usage mistake and prints the contract."""
    assert _run(*_repo(tree), "start") == 2
    captured = capsys.readouterr()
    assert captured.err.startswith("vm: error: missing required argument 'vm'\n")
    assert "usage: nucleus vm start" in captured.err


@posix_double
def test_resize_grows_the_checked_disk(
    tree: Tree, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A grow passes the byte count to qemu-img and reports both sizes."""
    disk = tree.vm_dir / "data" / "NixOS.qcow2"
    disk.write_bytes(b"qcow2")
    monkeypatch.setenv("QEMU_SIZE", "1000")
    assert _run(*_repo(tree), "resize", "NixOS", "2kB") == 0
    assert ("qemu-img", f"resize {disk} 2000") in tree.calls()
    out = capsys.readouterr().out.splitlines()
    assert out == [
        "VM: resized 'NixOS' disk: 1000 -> 2000 bytes",
        "VM: done",
    ]


@posix_double
def test_resize_refuses_a_shrink_without_the_flag(
    tree: Tree, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A shrink can destroy data, so it stays opt-in."""
    disk = tree.vm_dir / "data" / "NixOS.qcow2"
    disk.write_bytes(b"qcow2")
    monkeypatch.setenv("QEMU_SIZE", "2000")
    assert _run(*_repo(tree), "resize", "NixOS", "1kB") == 1
    assert "shrink requires --allow-shrink" in capsys.readouterr().err
    assert ("qemu-img", f"resize {disk} 1000") not in tree.calls()


@posix_double
def test_resize_with_allow_shrink_passes_the_flag(
    tree: Tree, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The opt-in reaches qemu-img as ``--shrink``."""
    disk = tree.vm_dir / "data" / "NixOS.qcow2"
    disk.write_bytes(b"qcow2")
    monkeypatch.setenv("QEMU_SIZE", "2000")
    assert _run(*_repo(tree), "resize", "NixOS", "1kB", "--allow-shrink") == 0
    assert ("qemu-img", f"resize --shrink {disk} 1000") in tree.calls()


@running_probe
def test_resize_refuses_a_running_vm(
    tree: Tree, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Resizing a running guest corrupts it, so it is refused."""
    (tree.vm_dir / "data" / "NixOS.qcow2").write_bytes(b"qcow2")
    monkeypatch.setenv("QEMU_SIZE", "1000")
    monkeypatch.setenv("TART_JSON", json.dumps([{"Name": "NixOS", "Running": True}]))
    assert _run(*_repo(tree), "resize", "NixOS", "2kB") == 1
    assert "is running, stop it before resizing" in capsys.readouterr().err


@posix_double
def test_resize_requires_two_arguments(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """The size is mandatory and the shared parser names it."""
    assert _run(*_repo(tree), "resize", "NixOS") == 2
    captured = capsys.readouterr()
    assert "vm: error: missing required argument 'size'" in captured.err
    assert "usage: nucleus vm resize" in captured.err


@posix_double
def test_resize_refuses_a_missing_disk(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """No writable disk means setup has not run for this VM."""
    assert _run(*_repo(tree), "resize", "NixOS", "2kB") == 1
    assert "writable disk not found for 'NixOS'" in capsys.readouterr().err


def _manifest_entry(tmp_path: pathlib.Path, *, vm_id: str, name: str) -> manifest.Vm:
    """Return one manifest guest whose display name is not its id."""
    path = tmp_path / "VMs.json"
    path.write_text(
        json.dumps(
            {
                "VMs": [
                    {
                        "id": vm_id,
                        "name": name,
                        "type": "NixOS",
                        "enabled": True,
                        "hosts": ["MacBook"],
                        "cpus": 2,
                        "ram": "4GB",
                        "macAddressPrefix": "52",
                        "portForwards": [{"guestPort": 22, "hostPort": 22020}],
                    }
                ]
            }
        )
        + "\n"
    )
    return manifest.read(path)[0]


def _context(root: pathlib.Path, vm: manifest.Vm) -> context.Context:
    """Return the resolved context a dispatch reads, rooted at ``root``."""
    return context.Context(
        repo_root=root,
        host="MacBook",
        home=root,
        vm_dir=root / "vms",
        src_dir=root / "vms" / "src",
        manifest=root / "VMs.json",
        vms_dir=root,
        templates_dir=root,
        accelerator="",
        vms=(vm,),
    )


def _completed(argv: tuple[str, ...], *, returncode: int = 0) -> process.Completed:
    """Return the captured result a stub tool produces."""
    return process.Completed(argv=argv, returncode=returncode, stdout="", stderr="")


def _exec_stub(ran: list[tuple[str, ...]]) -> Callable[[tuple[str, ...]], NoReturn]:
    """Return a replacement for ``_exec`` that records the argv and stops.

    ``_exec`` never returns because it replaces the process, so the stub must
    not return either: the code below it would otherwise run in the test.
    """

    def record(argv: tuple[str, ...]) -> NoReturn:
        """Record one argv and abandon the run as ``exec`` would."""
        ran.append(argv)
        raise SystemExit(0)

    return record


def test_a_utm_guest_is_started_by_its_display_name(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """UTM registers a VM under its display name, while the bundle is the id."""
    vm = _manifest_entry(tmp_path, vm_id="nv", name="NixOS VM")
    ran: list[tuple[str, ...]] = []
    monkeypatch.setattr(lifecycle.tools, "which", lambda name: True)
    monkeypatch.setattr(
        lifecycle.stream,
        "run",
        lambda argv, **_: (ran.append(tuple(argv)), _completed(tuple(argv)))[1],
    )
    lifecycle._start_macos(_context(tmp_path, vm), vm)
    assert ran == [(manifest.utmctl_path(), "start", "NixOS VM")]
    assert capsys.readouterr().err == ""


def test_every_utm_caller_shares_the_one_manifest_locator(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The manifest locator owns the default and the override lifecycle runs."""
    monkeypatch.delenv("UTMCTL", raising=False)
    assert manifest.utmctl_path() == "/Applications/UTM.app/Contents/MacOS/utmctl"
    utmctl = tmp_path / "utmctl"
    utmctl.write_text("", encoding="utf-8")
    monkeypatch.setenv("UTMCTL", str(utmctl))
    vm = _manifest_entry(tmp_path, vm_id="nv", name="NixOS VM")
    ran: list[tuple[str, ...]] = []
    monkeypatch.setattr(lifecycle.tools, "which", lambda name: True)
    monkeypatch.setattr(
        lifecycle.stream,
        "run",
        lambda argv, **_: (ran.append(tuple(argv)), _completed(tuple(argv)))[1],
    )
    lifecycle._start_macos(_context(tmp_path, vm), vm)
    assert ran == [(str(utmctl), "start", "NixOS VM")]
    assert ran == [(manifest.utmctl_path(), "start", "NixOS VM")]
    assert capsys.readouterr().err == ""


def test_a_failed_utm_start_opens_the_bundle_instead(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The failure path names the failure and still starts the guest."""
    vm = _manifest_entry(tmp_path, vm_id="nv", name="NixOS VM")
    bundle = tmp_path / "vms" / "nv.utm"
    bundle.mkdir(parents=True)
    ran: list[tuple[str, ...]] = []
    monkeypatch.setattr(lifecycle.tools, "which", lambda name: True)
    monkeypatch.setattr(
        lifecycle.stream,
        "run",
        lambda argv, **_: _completed(tuple(argv), returncode=1),
    )
    monkeypatch.setattr(lifecycle, "_exec", _exec_stub(ran))
    with pytest.raises(SystemExit):
        lifecycle._start_macos(_context(tmp_path, vm), vm)
    assert ran == [("open", str(bundle))]
    assert "utmctl start failed for NixOS VM" in capsys.readouterr().err


def test_a_utm_start_without_utmctl_or_a_bundle_names_the_resolved_path(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The failure names the resolved utmctl path and the absent bundle."""
    monkeypatch.delenv("UTMCTL", raising=False)
    vm = _manifest_entry(tmp_path, vm_id="nv", name="NixOS VM")
    monkeypatch.setattr(lifecycle.tools, "which", lambda name: False)
    with pytest.raises(console.VmError) as failure:
        lifecycle._start_macos(_context(tmp_path, vm), vm)
    expected = (
        f"cannot start 'nv': utmctl is not available at {manifest.utmctl_path()} "
        f"and there is no UTM bundle at {tmp_path / 'vms' / 'nv.utm'}"
    )
    assert str(failure.value) == expected
    assert expected in capsys.readouterr().err


def test_a_libvirt_start_opens_a_console_when_virt_viewer_exists(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``virt-viewer`` owns the terminal when it is installed."""
    vm = _manifest_entry(tmp_path, vm_id="nv", name="NixOS VM")
    ran: list[tuple[str, ...]] = []
    monkeypatch.setattr(lifecycle.tools, "require", lambda name: None)
    monkeypatch.setattr(lifecycle.tools, "which", lambda name: True)
    monkeypatch.setattr(
        lifecycle.stream, "run", lambda argv, **_: _completed(tuple(argv))
    )
    monkeypatch.setattr(lifecycle, "_exec", _exec_stub(ran))
    with pytest.raises(SystemExit):
        lifecycle._start_linux(vm)
    assert ran == [("virt-viewer", "--connect", "qemu:///system", "nv")]


def test_a_libvirt_start_without_virt_viewer_prints_the_hint(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """No console program is not an error: the guest started."""
    vm = _manifest_entry(tmp_path, vm_id="nv", name="NixOS VM")
    monkeypatch.setattr(lifecycle.tools, "require", lambda name: None)
    monkeypatch.setattr(lifecycle.tools, "which", lambda name: False)
    monkeypatch.setattr(
        lifecycle.stream, "run", lambda argv, **_: _completed(tuple(argv))
    )
    lifecycle._start_linux(vm)
    assert "install virt-viewer to open a console automatically" in (
        capsys.readouterr().out
    )


def test_a_windows_stop_terminates_the_process_the_pipe_names(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The guest-agent pipe carries the id, so it is the match key, not the name."""
    vm = _manifest_entry(tmp_path, vm_id="nv", name="NixOS VM")
    ran: list[tuple[str, ...]] = []

    def fake_run(argv: tuple[str, ...], **_: object) -> process.Completed:
        """Answer the CIM scan with one matching and one unrelated row."""
        ran.append(tuple(argv))
        if "Stop-Process" in argv[-1]:
            return _completed(tuple(argv))
        return process.Completed(
            argv=tuple(argv),
            returncode=0,
            stdout=(
                "123 qemu-system-x86_64.exe -name 'NixOS VM' "
                "-chardev pipe,id=qga,path=\\\\.\\pipe\\qga-nv\n"
                "456 qemu-system-x86_64.exe -name 'Other VM'\n"
            ),
            stderr="",
        )

    monkeypatch.setattr(lifecycle.stream, "run", fake_run)
    lifecycle._stop_windows(vm)
    assert ran[1][-1] == "Stop-Process -Id 123 -Force"
    assert len(ran) == 2
    assert "stopping QEMU process for VM: nv" in capsys.readouterr().out


def test_a_windows_stop_without_a_qemu_process_warns(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Stopping a guest that is not running is reported, never a silent success."""
    vm = _manifest_entry(tmp_path, vm_id="nv", name="NixOS VM")
    monkeypatch.setattr(
        lifecycle.stream, "run", lambda argv, **_: _completed(tuple(argv))
    )
    lifecycle._stop_windows(vm)
    assert "no running QEMU process found for VM: nv" in capsys.readouterr().err


def test_the_windows_process_scan_is_hidden(monkeypatch: pytest.MonkeyPatch) -> None:
    """The CIM scan feeds pid matching, so its rows stay out of the console."""
    calls: list[dict[str, object]] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the scan options and answer with no process rows."""
        calls.append(dict(options))
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(lifecycle.stream, "run", run)
    assert lifecycle._windows_qemu_pids("NixOS") == ()
    assert calls[0]["display"] is stream.Display.HIDDEN
    assert calls[0]["reason"] is stream.HiddenReason.PROTOCOL
    assert "out" not in calls[0]
    assert "err" not in calls[0]


def test_vm_lifecycle_streams_child_output(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A lifecycle command streams its output before exit."""
    ready = tmp_path / "ready"
    gate = tmp_path / "gate"
    script = (
        "import pathlib, sys, time\n"
        'print("lifecycle-marker", flush=True)\n'
        f"pathlib.Path({str(ready)!r}).touch()\n"
        f"while not pathlib.Path({str(gate)!r}).exists():\n"
        "    time.sleep(0.02)\n"
        'print("lifecycle-error", file=sys.stderr, flush=True)\n'
        "raise SystemExit(0)\n"
    )
    observed: list[tuple[tuple[str, ...], dict[str, object]]] = []
    real_run = stream.run

    def fake_run(command, **options):
        """Record the lifecycle options and run a real child process."""
        observed.append((tuple(command), dict(options)))
        return real_run(
            (sys.executable, "-c", script),
            display=options["display"],
            label=options["label"],
            check=False,
        )

    monkeypatch.setattr(lifecycle.tools, "require", lambda name: None)
    monkeypatch.setattr(lifecycle.tools, "which", lambda name: False)
    monkeypatch.setattr(lifecycle.stream, "run", fake_run)
    monkeypatch.setenv("NUCLEUS_TEST_SECRET", "must-not-appear")
    vm = manifest.Vm(id="nv", type="NixOS", document={"enabled": True})
    errors: list[BaseException] = []

    def start() -> None:
        """Start the real libvirt guest and record any exception."""
        try:
            lifecycle._start_linux(vm)
        except BaseException as error:  # noqa: BLE001 -- asserted below
            errors.append(error)

    thread = threading.Thread(target=start)
    thread.start()
    output = ""
    error = ""
    deadline = time.monotonic() + 5
    try:
        while time.monotonic() < deadline:
            captured = capsys.readouterr()
            output += captured.out
            error += captured.err
            if ready.exists() and "lifecycle-marker" in output:
                break
            time.sleep(0.02)
        assert thread.is_alive()
        assert ready.exists()
        assert "lifecycle-marker" in output
        assert "VM: running" not in error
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
    assert "VM: lifecycle-marker" in output
    assert "VM: lifecycle-error" in error
    assert observed
    assert observed[0][0] == ("virsh", "start", "nv")
    assert observed[0][1]["display"] is stream.Display.LIVE
    assert observed[0][1]["label"] == "VM"
    assert "must-not-appear" not in output
    assert "must-not-appear" not in error
    assert "VM started: nv" in output
