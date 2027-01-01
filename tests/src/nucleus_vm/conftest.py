"""Shared fixtures: a checkout-shaped tree, a VM directory, and stub tools.

No test reaches a hypervisor, a disk image, or a network. Every external tool the
command calls is a script in a temporary ``PATH`` directory that records its
argv and prints a fixture answer, so a test proves the argv the command built
rather than the state of the machine.
"""

import json
import os
import stat
import sys
from collections.abc import Iterator, Mapping
from pathlib import Path

import pytest

from nucleus.core import process, stream

"""Public API of this test module."""
__all__ = ("Child", "Tree", "child", "posix_double", "running_probe")

"""A test that drives a tool through a POSIX shell script.

WHY: every double this suite puts on ``PATH`` is a ``#!/bin/sh`` script, which is
how the MacBook and NixOS hosts run their tools. Windows cannot execute one, so
the command reports the tool as missing and the assertion fails on the absence
rather than on the argv it was written to prove. The doubles need a Windows form
before these tests can run on that host.
"""
posix_double = pytest.mark.skipif(
    sys.platform == "win32",
    reason="the tool doubles are POSIX shell scripts, which Windows cannot run",
)

"""A test that asserts on the live running state of a guest.

WHY macOS only: ``nucleus_vm.manifest.running_ids`` asks Tart and then UTM on
macOS, libvirt on Linux, and nothing on Windows. Every caller here seeds
``TART_JSON``, ``TART_TABLE``, or ``UTM_ROWS``, which only the macOS probe reads,
so on Linux every guest would read as stopped and the assertion would prove
nothing. The libvirt probe is covered by ``test_inject``.
"""
running_probe = pytest.mark.skipif(
    sys.platform != "darwin",
    reason="the live running probe asks tart and utmctl, which only macOS has",
)

"""The manifest both fixtures render: one VM per backend plus a disabled guest."""
_MANIFEST = {
    "VMs": [
        {
            "id": "Android",
            "name": "Android",
            "type": "Android",
            "enabled": True,
            "hosts": ["MacBook", "NixOS", "Windows"],
            "cpus": 4,
            "ram": "8GB",
            "diskSize": "64GB",
            "minImageSize": "4GB",
            "macAddressPrefix": "52",
            "hostname": "Android",
            "shareDevDir": False,
            "sound": "none",
            "portForwards": [
                {"guestPort": 5555, "hostPort": 22040},
                {"guestPort": 5554, "hostPort": 22041},
            ],
            "Android": {
                "systemImage": "system image.qcow2",
                "userdataImage": "Android.qcow2",
                "gsiImage": "GSI.img",
                "gsiUrl": None,
                "gappsUrl": "https://example.invalid/gapps.zip",
                "magiskUrl": "https://example.invalid/magisk.apk",
            },
        },
        {
            "id": "NixOS",
            "name": "NixOS",
            "type": "NixOS",
            "enabled": True,
            "hosts": ["MacBook", "NixOS"],
            "cpus": 4,
            "ram": "8GB",
            "diskSize": "64GB",
            "minImageSize": "10GB",
            "macAddressPrefix": "52",
            "hostname": "NixOS",
            "shareDevDir": True,
            "sound": "intel-hda",
            "portForwards": [{"guestPort": 22, "hostPort": 22020}],
        },
        {
            "id": "Windows",
            "name": "Windows",
            "type": "Windows",
            "enabled": False,
            "hosts": ["MacBook", "NixOS", "Windows"],
            "cpus": 4,
            "ram": "8GB",
            "diskSize": "128GB",
            "minImageSize": "10GB",
            "macAddressPrefix": "52",
            "hostname": "Windows",
            "shareDevDir": True,
            "sound": "intel-hda",
            "portForwards": [{"guestPort": 22, "hostPort": 22030}],
            "Windows": {"edition": "pro", "isoUrl": None},
        },
    ]
}


class Tree:
    """A checkout-shaped tree, a VM directory, and the argv log of every stub."""

    def __init__(self, root: Path) -> None:
        """Hold the temporary root the fixture built."""
        self.root = root
        self.repo = root / "repo"
        self.home = root / "home"
        self.vm_dir = self.home / "virtual machines"
        self.bin = root / "bin"
        self.trash = root / "trash"
        self.log = root / "tools.log"

    def environment(self) -> dict[str, str]:
        """Return the child environment the stubs and the command both read."""
        environment = dict(os.environ)
        environment["HOME"] = str(self.home)
        # WHY both names: ``Path.home`` and ``expanduser`` read HOME on POSIX and
        # USERPROFILE on Windows, so each names the fixture home on its own host.
        environment["USERPROFILE"] = str(self.home)
        environment["PATH"] = f"{self.bin}{os.pathsep}{environment['PATH']}"
        environment["NUCLEUS_HOST"] = "MacBook"
        environment["UTMCTL"] = str(self.bin / "utmctl")
        environment["TRASH_DIR"] = str(self.trash)
        environment["NUCLEUS_TOOL_LOG"] = str(self.log)
        environment.pop("NUCLEUS_VM_SECRET_OWNER", None)
        return environment

    def calls(self) -> tuple[tuple[str, ...], ...]:
        """Return every recorded stub invocation, one argv per line."""
        if not self.log.is_file():
            return ()
        return tuple(
            tuple(line.split("\t"))
            for line in self.log.read_text(encoding="utf-8").splitlines()
            if line
        )


class Child:
    """Running the command in a child process, so ``exec`` can replace it safely."""

    def __init__(self, tree: Tree) -> None:
        """Hold the fixture whose paths and environment the child reads."""
        self.tree = tree

    def run(self, *arguments: str) -> process.Completed:
        """Run ``nucleus vm`` with ``arguments`` in a fresh interpreter."""
        program = (
            "import sys\n"
            "from nucleus import Invocation\n"
            "from nucleus_vm import main\n"
            "raise SystemExit(main(Invocation('vm', tuple(sys.argv[1:]), "
            "frozenset(), {})))\n"
        )
        environment = self.tree.environment()
        environment["PYTHONPATH"] = str(Path(__file__).resolve().parents[3] / "src")
        return stream.run(
            (sys.executable, "-c", program, *arguments),
            display=stream.Display.HIDDEN,
            reason=stream.HiddenReason.BACKGROUND,
            label="vm",
            env=environment,
            check=False,
        )


@pytest.fixture
def tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Tree]:
    """Build the checkout, the VM directory, and the stub ``PATH``."""
    built = Tree(tmp_path)
    built.repo.mkdir(parents=True)
    (built.repo / "src" / "nucleus_vm" / "manifests").mkdir(parents=True)
    (built.repo / "src" / "flake.nix").write_text("", encoding="utf-8")
    (built.repo / "src" / "nucleus_vm" / "manifests" / "VMs.json").write_text(
        json.dumps(_MANIFEST, indent=2) + "\n", encoding="utf-8"
    )
    built.home.mkdir()
    built.vm_dir.mkdir(parents=True)
    (built.vm_dir / "data").mkdir()
    (built.vm_dir / "scripts").mkdir()
    (built.vm_dir / "src" / "NixOS").mkdir(parents=True)
    (built.vm_dir / "src" / "Android").mkdir(parents=True)
    built.bin.mkdir()
    for name, body in _STUBS.items():
        _write_stub(built.bin / name, body)
    built.log.write_text("", encoding="utf-8")
    for name, value in built.environment().items():
        monkeypatch.setenv(name, value)
    yield built


def child(tree: Tree) -> Child:
    """Return the child runner for ``tree``, which can safely observe ``exec``."""
    return Child(tree)


"""A stub per external tool: record argv, then print the fixture answer."""
_STUBS: Mapping[str, str] = {
    "tart": """#!/bin/sh
printf 'tart\t%s\n' "$*" >>"$NUCLEUS_TOOL_LOG"
case "$*" in
"list")
  printf 'NAME  Running\n'
  printf '%s' "${TART_TABLE:-}"
  ;;
"delete "*) exit "${TART_DELETE_STATUS:-0}" ;;
"list --format json")
  if [ -n "${TART_LIST_FAIL:-}" ]; then printf 'broken\n' >&2; exit 1; fi
  printf '%s\n' "${TART_JSON:-[]}"
  ;;
"stop "*) exit "${TART_STOP_STATUS:-0}" ;;
*) printf '{"Name":"%s","Running":true}\n' "$*" ;;
esac
""",
    "utmctl": """#!/bin/sh
printf 'utmctl\t%s\n' "$*" >>"$NUCLEUS_TOOL_LOG"
if [ -n "${UTMCTL_STATUS:-}" ]; then exit "$UTMCTL_STATUS"; fi
printf 'UUID                              Status   Name\n'
printf '%s\n' "${UTM_ROWS:-}"
""",
    "virsh": """#!/bin/sh
printf 'virsh\t%s\n' "$*" >>"$NUCLEUS_TOOL_LOG"
case "$*" in
"list --name") printf '%s' "${VIRSH_RUNNING:-}" ;;
"shutdown "*) exit "${VIRSH_SHUTDOWN_STATUS:-0}" ;;
esac
exit 0
""",
    "safe-rm": """#!/bin/sh
for last do :; done
printf 'safe-rm\t%s\n' "$last" >>"$NUCLEUS_TOOL_LOG"
mkdir -p "$TRASH_DIR"
mv "$last" "$TRASH_DIR/"
""",
    "qemu-img": """#!/bin/sh
printf 'qemu-img\t%s\n' "$*" >>"$NUCLEUS_TOOL_LOG"
case "$1" in
info)
  [ -n "${QEMU_INFO_FAIL:-}" ] && exit 1
  printf '{"format":"%s","virtual-size":%s}\n' "${QEMU_FORMAT:-qcow2}" "${QEMU_SIZE:-0}"
  ;;
resize)
  exit "${QEMU_RESIZE_STATUS:-0}"
  ;;
create)
  # WHY: the target is the last argument whether or not `-f qcow2` is passed.
  for _arg in "$@"; do :; done
  : >"$_arg"
  ;;
esac
exit 0
""",
}


def _write_stub(path: Path, body: str) -> None:
    """Write one executable stub script."""
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
