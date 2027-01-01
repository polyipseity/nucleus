"""Tests for the Android guest access layer.

The external tools are stubs on ``PATH``, so each test proves the argv the
implementation built and the state it read, not the state of a hypervisor.
"""

import os
import pathlib
import stat
from collections.abc import Iterator

import pytest

from nucleus.core import process, stream
from nucleus_vm import android, console, identity, manifest

from .conftest import posix_double

"""Public API of this module."""
__all__: tuple[str, ...] = ()


def _path(*directories: pathlib.Path) -> str:
    """Join ``directories`` onto the host's ``PATH``, POSIX ``:`` or Windows ``;``.

    WHY: the separator is an ``os.pathsep`` decision, and only the POSIX one is a
    colon, so a hard-coded colon makes the whole ``PATH`` one directory on Windows.
    """
    return os.pathsep.join(str(directory) for directory in directories)


def _manifest(path: pathlib.Path, *, forwards: str | None = None) -> manifest.Vm:
    """Write one Android manifest and return its only entry."""
    forwards = forwards or (
        '[{"guestPort": 5555, "hostPort": 22040},'
        ' {"guestPort": 5554, "hostPort": 22041}]'
    )
    path.write_text(
        '{"VMs": [{"id": "Android", "type": "Android", "enabled": true,'
        f' "portForwards": {forwards}}}]}}'
    )
    return manifest.read(path)[0]


def _stub(directory: pathlib.Path, name: str, body: str) -> pathlib.Path:
    """Write an executable stub and return its path."""
    path = directory / name
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path


@pytest.fixture
def guest(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[android.Android]:
    """Return an Android guest over a manifest with the usual forwards."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    monkeypatch.setenv("PATH", _path(bin_dir, pathlib.Path("/usr/bin")))
    vm = _manifest(tmp_path / "VMs.json")
    yield android.as_android(vm, timeout=4, interval=1, poll=lambda _s: None)


def test_the_guest_probe_commands_are_hidden(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADB and fastboot probes answer machine-read status, so they stay hidden."""
    calls: list[dict[str, object]] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the probe options and answer with an empty result."""
        calls.append(dict(options))
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(android.stream, "run", run)
    assert android._run(("adb", "devices"), timeout=5) == (0, "")
    assert calls[0]["display"] is stream.Display.HIDDEN
    assert calls[0]["reason"] is stream.HiddenReason.PROTOCOL
    assert "out" not in calls[0]
    assert "err" not in calls[0]


def test_the_ports_come_from_the_manifest(tmp_path: pathlib.Path) -> None:
    """Nothing guesses an address: both serials name a forwarded port."""
    vm = _manifest(tmp_path / "VMs.json")
    assert android.adb_host_port(vm) == 22040
    assert android.fastboot_host_port(vm) == 22041
    assert android.adb_serial(vm) == "localhost:22040"
    assert android.fastboot_serial(vm) == "tcp:localhost:22041"


def test_a_missing_forward_is_an_error(tmp_path: pathlib.Path) -> None:
    """An undeclared port is named, not silently treated as unreachable."""
    vm = _manifest(tmp_path / "VMs.json", forwards="[]")
    with pytest.raises(console.VmError, match="no port forward for guest port 5555"):
        android.adb_serial(vm)


def test_a_poll_interval_must_be_positive(guest: android.Android) -> None:
    """A zero interval would spin, so it is refused."""
    bad = android.as_android(guest.vm, timeout=4, interval=0)
    with pytest.raises(console.VmError, match="must be a positive number"):
        bad.tick()


def test_the_poll_interval_reads_the_environment(
    tmp_path: pathlib.Path,
) -> None:
    """The override is honoured, so a test can make a wait short."""
    vm = _manifest(tmp_path / "VMs.json")
    overridden = android.as_android(
        vm, environ={"NUCLEUS_VM_ANDROID_POLL_INTERVAL": "0.5"}
    )
    assert overridden.tick() == 0.5


@posix_double
def test_fastboot_waits_for_a_getvar_answer(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """TCP fastboot never lists, so the answer to a getvar is the evidence."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "fastboot.log"
    _stub(
        bin_dir,
        "fastboot",
        "#!/bin/sh\n"
        f"printf '%s\\n' \"$*\" >>'{calls}'\n"
        'case "$*" in\n'
        '*getvar*) printf "is-userspace: yes\\n" ;;\n'
        "esac\n",
    )
    monkeypatch.setenv("PATH", _path(bin_dir))
    vm = _manifest(tmp_path / "VMs.json")
    android.wait_fastboot(android.as_android(vm, timeout=2, poll=lambda _s: None))
    assert calls.read_text().splitlines()[0] == (
        "-s tcp:localhost:22041 getvar is-userspace"
    )


@posix_double
def test_fastboot_times_out_when_nothing_answers(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unreachable guest ends with a manual instruction, not a hang."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _stub(bin_dir, "fastboot", "#!/bin/sh\nexit 1\n")
    monkeypatch.setenv("PATH", _path(bin_dir))
    vm = _manifest(tmp_path / "VMs.json")
    with pytest.raises(android.NotReady, match="timed out waiting for fastboot"):
        android.wait_fastboot(
            android.as_android(vm, timeout=1, interval=1, poll=lambda _s: None)
        )


def _adb_stub(bin_dir: pathlib.Path, state: str, *, boot: str = "1") -> None:
    """Write an ``adb`` stub that reports ``state`` and ``boot``."""
    _stub(
        bin_dir,
        "adb",
        "#!/bin/sh\n"
        'case "$*" in\n'
        '"disconnect "*) exit 0 ;;\n'
        '"connect "*) exit 0 ;;\n'
        '"devices")\n'
        f'  printf "List of devices attached\\nlocalhost:22040\\t{state}\\n"\n'
        "  ;;\n"
        '*"get-state"*) echo offline ;;\n'
        '*"getprop sys.boot_completed"*) echo ' + boot + " ;;\n"
        '*"getprop "*) echo userdebug ;;\n'
        '*"id -u"*) echo 0 ;;\n'
        "*) exit 0 ;;\n"
        "esac\n",
    )


@posix_double
def test_authorized_returns_once_the_device_is_listed(
    guest: android.Android, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A listed device is authorized, and no wait follows."""
    bin_dir = pathlib.Path(os.environ["PATH"].split(os.pathsep)[0])
    _adb_stub(bin_dir, "device")
    waited: list[float] = []
    ready = android.as_android(guest.vm, timeout=4, interval=1, poll=waited.append)
    android.wait_authorized(ready, timeout=4)
    assert waited == []


@posix_double
def test_unauthorized_times_out_with_the_instruction(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unauthorized guest is told what to do, and then gives up."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _adb_stub(bin_dir, "unauthorized")
    monkeypatch.setenv("PATH", _path(bin_dir))
    vm = _manifest(tmp_path / "VMs.json")
    with pytest.raises(android.NotReady, match="state: unauthorized"):
        android.wait_authorized(
            android.as_android(vm, timeout=1, interval=1, poll=lambda _s: None)
        )


@posix_double
def test_a_booted_guest_returns(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Boot completion needs both authorization and the property."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _adb_stub(bin_dir, "device", boot="1")
    monkeypatch.setenv("PATH", _path(bin_dir))
    vm = _manifest(tmp_path / "VMs.json")
    android.wait_boot_completed(
        android.as_android(vm, timeout=2, interval=1, poll=lambda _s: None)
    )


@posix_double
def test_an_authorized_guest_still_booting_times_out(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Authorized is not booted: the property gates package installation."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _adb_stub(bin_dir, "device", boot="0")
    monkeypatch.setenv("PATH", _path(bin_dir))
    vm = _manifest(tmp_path / "VMs.json")
    with pytest.raises(android.NotReady, match="boot completion"):
        android.wait_boot_completed(
            android.as_android(vm, timeout=2, interval=1, poll=lambda _s: None)
        )


def test_minimum_width_is_not_invented(tmp_path: pathlib.Path) -> None:
    """The asset suffix follows the architecture the type names."""
    vm = _manifest(tmp_path / "a.json")
    assert identity.arch_suffix(vm) == "arm64only"
    assert identity.derive_arch("AndroidArm64") == "aarch64"
    assert identity.derive_arch("Android") == "aarch64"
    assert android.adb_host_port(vm) == 22040
