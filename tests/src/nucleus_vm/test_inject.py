"""Tests for the offline guest-identity injection.

Every external command is recorded rather than run, so a test proves the argv
the module built and the cleanup it owes, without a hypervisor, an NBD device,
or a disk image.
"""

import json
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from nucleus.core import process, stream
from nucleus_vm import context, inject, manifest
from nucleus_vm.credentials import Credentials
from nucleus_vm.options import Options
from tests.scripts_support import REPO_ROOT, capture, require_tool

"""Public API of this test module."""
__all__ = ()

"""A test that injects through the Linux network block device.

WHY win32: ``inject._free_nbd`` reads ``/sys/class/block/nbd<n>/pid`` and the
NixOS path mounts ``/dev/nbd<n>``, so both the device path and the sysfs probe
exist only on Linux.
"""
nixos_device = pytest.mark.skipif(
    sys.platform == "win32",
    reason="the NixOS path mounts /dev/nbd and reads /sys/class/block",
)

"""A test that evaluates a Nix expression, which Windows cannot run.

WHY win32: Nix is unavailable on Windows.
"""
requires_nix = pytest.mark.skipif(
    sys.platform == "win32",
    reason="Nix is unavailable on Windows",
)

"""The manifest fields every fixture document carries."""
_BASE = {"portForwards": [], "macAddressPrefix": "52", "hostname": "Guest"}


def _vm(
    vm_id: str, vm_type: str, *, enabled: bool = True, hostname: str = "Guest"
) -> manifest.Vm:
    """Return a manifest entry for one fixture guest."""
    return manifest.Vm(
        id=vm_id,
        type=vm_type,
        document={**_BASE, "enabled": enabled, "hostname": hostname},
    )


def _credentials(*, ssh_public_key: str | None = None) -> Credentials:
    """Return a fixture credential set."""
    return Credentials(
        owner="owner",
        username="user",
        password="secret",
        ssh_public_key=ssh_public_key,
    )


def _resolved(
    tmp_path: Path, *vms: manifest.Vm, credentials: Credentials | None = None
) -> context.Context:
    """Return a context rooted in ``tmp_path`` holding ``vms``."""
    return context.Context(
        repo_root=tmp_path,
        host="NixOS",
        home=tmp_path,
        vm_dir=tmp_path / "vm",
        src_dir=tmp_path / "vm" / "src",
        manifest=tmp_path / "VMs.json",
        vms_dir=tmp_path / "vms",
        templates_dir=tmp_path / "vms" / "templates",
        accelerator="kvm",
        vms=vms,
        credentials=_credentials() if credentials is None else credentials,
    )


def _data_disk(resolved: context.Context, vm_id: str) -> Path:
    """Create and return the writable disk ``vm_id`` names."""
    target = resolved.disk(vm_id)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("disk")
    return target


def _record(
    monkeypatch: pytest.MonkeyPatch,
    *,
    failing: tuple[str, ...] = (),
    listing: str = "",
) -> list[list[str]]:
    """Replace ``_execute`` with a recorder, failing any argv naming ``failing``."""
    ran: list[list[str]] = []

    def fake_execute(argv: list[str], **_options: object) -> process.Completed:
        """Record ``argv`` and answer as a child that exits zero."""
        ran.append(list(argv))
        code = 1 if failing and failing[0] in argv else 0
        return process.Completed(tuple(argv), code, listing, "")

    monkeypatch.setattr(inject, "_execute", fake_execute)
    monkeypatch.setattr(inject, "_probe", fake_execute)
    return ran


def _record_create(created: list[tuple[Path, Path]]) -> Callable[[Path, Path], None]:
    """Return a ``disk.create`` stand-in that records the call and writes a stub."""

    def fake_create(path: Path, backing: Path) -> None:
        """Record the create call and leave a stub image behind."""
        created.append((path, backing))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("disk")

    return fake_create


def _allow_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pretend every external tool the injection needs is installed."""
    monkeypatch.setattr(inject.tools, "require", lambda name: None)


"""The guest-module fields the evaluation projects from the staged tree."""
_GUEST_PROJECTION = """
let
  module = import ./src/nucleus_vm/guests/NixOS/guest.nix {
    lib = {
      mkForce = value: value;
      optionalAttrs = condition: attrs: if condition then attrs else { };
    };
  };
  user = builtins.getAttr module._module.args.username module.users.users;
in {
  hostname = module.networking.hostName;
  hostNameArg = module._module.args.hostName;
  usernameArg = module._module.args.username;
  userNames = builtins.attrNames module.users.users;
  initialPassword = user.initialPassword;
  extraGroups = user.extraGroups;
  hasAuthorizedKeys = user ? openssh;
  authorizedKeys = user.openssh.authorizedKeys.keys or [ ];
}
"""


def _guest_tree(tmp_path: Path, identity: str | None) -> Path:
    """Stage guest.nix with its relative base stub and optional identity file."""
    guest_dir = tmp_path / "src" / "nucleus_vm" / "guests" / "NixOS"
    guest_dir.mkdir(parents=True)
    source = REPO_ROOT / "src" / "nucleus_vm" / "guests" / "NixOS" / "guest.nix"
    (guest_dir / "guest.nix").write_text(
        source.read_text(encoding="utf-8"), encoding="utf-8"
    )
    base = tmp_path / "src" / "nucleus_vm" / "NixOS" / "base-guest.nix"
    base.parent.mkdir(parents=True)
    base.write_text("{ }\n", encoding="utf-8")
    if identity is not None:
        (guest_dir / "guest-identity.nix").write_text(identity, encoding="utf-8")
    return tmp_path


def _evaluate_guest(
    tmp_path: Path, identity: str | None
) -> subprocess.CompletedProcess[str]:
    """Evaluate the staged guest module with nix-instantiate."""
    tree = _guest_tree(tmp_path, identity)
    return capture(
        (
            require_tool("nix-instantiate"),
            "--eval",
            "--strict",
            "--json",
            "--expr",
            _GUEST_PROJECTION,
        ),
        cwd=tree,
    )


def test_an_unknown_id_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A named guest the manifest does not hold stops the run."""
    monkeypatch.setattr(inject.context, "build", lambda options: _resolved(tmp_path))

    with pytest.raises(inject.console.VmError):
        inject.run(Options(arguments=("Ghost",)))


def test_an_android_guest_reports_and_stops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Android userdata is created empty, so there is no disk to edit."""
    resolved = _resolved(tmp_path, _vm("Android", "Android"))
    monkeypatch.setattr(inject.context, "build", lambda options: resolved)
    monkeypatch.setattr(inject, "_running_ids", lambda resolved: ())
    ran = _record(monkeypatch)

    assert inject.run(Options()) == 0

    assert "no disk injection for Android" in capsys.readouterr().out
    assert ran == []


def test_a_running_guest_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An attached disk is never rewritten underneath its hypervisor."""
    resolved = _resolved(tmp_path, _vm("NixOS", "NixOS"))
    monkeypatch.setattr(inject.context, "build", lambda options: resolved)
    monkeypatch.setattr(inject, "_running_ids", lambda resolved: ("NixOS",))
    ran = _record(monkeypatch)

    inject.run(Options())

    assert "is running, skipping in-place injection" in capsys.readouterr().out
    assert ran == []


def test_a_disabled_guest_is_not_injected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without a named id only enabled guests are targets."""
    resolved = _resolved(tmp_path, _vm("Windows", "Windows", enabled=False))
    monkeypatch.setattr(inject.context, "build", lambda options: resolved)
    monkeypatch.setattr(inject, "_running_ids", lambda resolved: ())
    ran = _record(monkeypatch)

    inject.run(Options())

    assert ran == []


def test_a_named_disabled_guest_is_injected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Naming a disabled guest makes it a target anyway."""
    resolved = _resolved(tmp_path, _vm("Windows", "Windows", enabled=False))
    _data_disk(resolved, "Windows")
    monkeypatch.setattr(inject.context, "build", lambda options: resolved)
    monkeypatch.setattr(inject, "_running_ids", lambda resolved: ())
    _allow_tools(monkeypatch)
    ran = _record(monkeypatch)

    inject.run(Options(arguments=("Windows",)))

    assert ran[0][0] == "virt-customize"
    assert "injected Windows guest identity" in capsys.readouterr().out


def test_a_missing_disk_without_force_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An operator who never ran setup is told which command to run."""
    resolved = _resolved(tmp_path, _vm("Windows", "Windows"))
    monkeypatch.setattr(inject.context, "build", lambda options: resolved)
    monkeypatch.setattr(inject, "_running_ids", lambda resolved: ())

    with pytest.raises(inject.console.VmError):
        inject.run(Options())


def test_a_missing_disk_with_force_is_created(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--force`` creates the disk the injection then edits."""
    resolved = _resolved(tmp_path, _vm("Windows", "Windows"))
    created: list[tuple[Path, Path]] = []
    monkeypatch.setattr(inject.context, "build", lambda options: resolved)
    monkeypatch.setattr(inject, "_running_ids", lambda resolved: ())
    monkeypatch.setattr(inject.disk, "create", _record_create(created))
    _allow_tools(monkeypatch)
    _record(monkeypatch)

    inject.run(Options(force=True))

    assert created == [(resolved.disk("Windows"), resolved.system_image("Windows"))]


def test_force_on_an_existing_disk_recreates_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--force`` destroys the old disk and its marker before injecting."""
    resolved = _resolved(tmp_path, _vm("Windows", "Windows"))
    target = _data_disk(resolved, "Windows")
    marker = Path(f"{target}.vm-provision-sha256")
    marker.write_text("stale\n")
    monkeypatch.setattr(inject.context, "build", lambda options: resolved)
    monkeypatch.setattr(inject, "_running_ids", lambda resolved: ())
    recreated: list[tuple[Path, Path]] = []
    monkeypatch.setattr(inject.disk, "create", _record_create(recreated))
    _allow_tools(monkeypatch)
    _record(monkeypatch)

    inject.run(Options(force=True))

    captured = capsys.readouterr()
    assert "destroys existing data" in captured.err
    assert recreated == [(target, resolved.system_image("Windows"))]
    assert target.read_text() == "disk"


@nixos_device
def test_nixos_writes_the_identity_and_cleans_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The guest identity and the entry configuration carry the resolved values."""
    resolved = _resolved(
        tmp_path,
        _vm("NixOS", "NixOS", hostname="guest-host"),
        credentials=_credentials(ssh_public_key="ssh-ed25519 AAAA user"),
    )
    _data_disk(resolved, "NixOS")
    guest_dir = resolved.vms_dir / "guests" / "NixOS"
    guest_dir.mkdir(parents=True)
    (guest_dir / "guest.nix").write_text("{}\n")
    (resolved.repo_root / "src" / "nucleus_vm").mkdir(parents=True)
    mount_dir = tmp_path / "mnt"
    mount_dir.mkdir()
    monkeypatch.setattr(inject.context, "build", lambda options: resolved)
    monkeypatch.setattr(inject, "_running_ids", lambda resolved: ())
    monkeypatch.setattr(inject, "_free_nbd", lambda: Path("/dev/nbd3"))
    monkeypatch.setattr(inject, "_wait_for_partition", lambda partition: True)
    monkeypatch.setattr(inject.tempfile, "mkdtemp", lambda: str(mount_dir))
    _allow_tools(monkeypatch)
    written: dict[str, str] = {}
    ran: list[list[str]] = []

    def fake_execute(argv: list[str]) -> process.Completed:
        """Record ``argv`` and answer as a child that exits zero."""
        ran.append(list(argv))
        if argv[0] == "nixos-enter":
            identity = mount_dir / "etc" / "nucleus-src" / "src" / "nucleus_vm"
            identity = identity / "guests" / "NixOS" / "guest-identity.nix"
            written["identity"] = identity.read_text()
            configuration = mount_dir / "etc" / "nixos" / "configuration.nix"
            written["configuration"] = configuration.read_text()
        return process.Completed(tuple(argv), 0, "", "")

    monkeypatch.setattr(inject, "_execute", fake_execute)

    inject.run(Options())

    text = written["identity"]
    assert text.startswith("# Generated by vm_inject_nixos")
    assert '  username = "user";' in text
    assert '  password = "secret";' in text
    assert '  hostname = "guest-host";' in text
    assert '  sshPublicKey = "ssh-ed25519 AAAA user";' in text
    assert written["configuration"] == (
        "{ imports = [ /etc/nucleus-src/src/nucleus_vm/guests/NixOS/guest.nix ]; }\n"
    )
    assert [
        "nixos-enter",
        "--root",
        str(mount_dir),
        "--command",
        "nixos-rebuild switch",
    ] in ran
    assert ["umount", str(mount_dir)] in ran
    assert ["qemu-nbd", "--disconnect", "/dev/nbd3"] in ran
    assert not mount_dir.exists()


@nixos_device
def test_nixos_cleans_up_when_the_mount_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed mount still detaches the device and removes the mount point."""
    resolved = _resolved(tmp_path, _vm("NixOS", "NixOS"))
    _data_disk(resolved, "NixOS")
    guest_dir = resolved.vms_dir / "guests" / "NixOS"
    guest_dir.mkdir(parents=True)
    (guest_dir / "guest.nix").write_text("{}\n")
    mount_dir = tmp_path / "mnt"
    mount_dir.mkdir()
    monkeypatch.setattr(inject.context, "build", lambda options: resolved)
    monkeypatch.setattr(inject, "_running_ids", lambda resolved: ())
    monkeypatch.setattr(inject, "_free_nbd", lambda: Path("/dev/nbd7"))
    monkeypatch.setattr(inject, "_wait_for_partition", lambda partition: True)
    monkeypatch.setattr(inject.tempfile, "mkdtemp", lambda: str(mount_dir))
    _allow_tools(monkeypatch)
    ran = _record(monkeypatch, failing=("mount",))

    with pytest.raises(inject.console.VmError):
        inject.run(Options())

    assert ["umount", str(mount_dir)] in ran
    assert ["qemu-nbd", "--disconnect", "/dev/nbd7"] in ran
    assert not mount_dir.exists()


@requires_nix
def test_the_nixos_guest_evaluates_with_an_ssh_key(tmp_path: Path) -> None:
    """The generated identity reaches the guest user and its authorized key."""
    vm = _vm("NixOS", "NixOS", hostname="guest-host")
    identity = inject._identity_nix(
        vm, _credentials(ssh_public_key="ssh-ed25519 AAAA user")
    )

    completed = _evaluate_guest(tmp_path, identity)

    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == {
        "hostname": "guest-host",
        "hostNameArg": "guest-host",
        "usernameArg": "user",
        "userNames": ["user"],
        "initialPassword": "secret",
        "extraGroups": ["wheel"],
        "hasAuthorizedKeys": True,
        "authorizedKeys": ["ssh-ed25519 AAAA user"],
    }


@requires_nix
def test_the_nixos_guest_evaluates_without_an_ssh_key(tmp_path: Path) -> None:
    """An empty ssh key leaves the guest user without authorized keys."""
    vm = _vm("NixOS", "NixOS", hostname="guest-host")
    identity = inject._identity_nix(vm, _credentials(ssh_public_key=None))

    completed = _evaluate_guest(tmp_path, identity)

    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == {
        "hostname": "guest-host",
        "hostNameArg": "guest-host",
        "usernameArg": "user",
        "userNames": ["user"],
        "initialPassword": "secret",
        "extraGroups": ["wheel"],
        "hasAuthorizedKeys": False,
        "authorizedKeys": [],
    }


@requires_nix
def test_the_nixos_guest_requires_the_identity_file(tmp_path: Path) -> None:
    """Without guest-identity.nix the module fails naming the missing import."""
    completed = _evaluate_guest(tmp_path, None)

    assert completed.returncode != 0
    assert "guest-identity.nix" in completed.stderr


def test_windows_builds_the_argv_without_a_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without an SSH key only the hostname and the password reach virt-customize."""
    resolved = _resolved(tmp_path, _vm("Windows", "Windows", hostname="win-host"))
    target = _data_disk(resolved, "Windows")
    monkeypatch.setattr(inject.context, "build", lambda options: resolved)
    monkeypatch.setattr(inject, "_running_ids", lambda resolved: ())
    _allow_tools(monkeypatch)
    ran = _record(monkeypatch)

    inject.run(Options())

    assert ran[0] == [
        "virt-customize",
        "--in-place",
        "-a",
        str(target),
        "--hostname",
        "win-host",
        "--password",
        "user:user:password:secret",
    ]


def test_windows_injects_the_key_and_removes_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A provided key reaches virt-customize through a file that is then removed."""
    resolved = _resolved(
        tmp_path,
        _vm("Windows", "Windows"),
        credentials=_credentials(ssh_public_key="ssh-ed25519 AAAA user"),
    )
    _data_disk(resolved, "Windows")
    key_file = tmp_path / "key.pub"
    monkeypatch.setattr(inject.context, "build", lambda options: resolved)
    monkeypatch.setattr(inject, "_running_ids", lambda resolved: ())
    monkeypatch.setattr(inject.tempfile, "mkstemp", lambda: (0, str(key_file)))
    monkeypatch.setattr(inject.os, "close", lambda handle: None)
    _allow_tools(monkeypatch)
    ran = _record(monkeypatch)

    inject.run(Options())

    assert ["--ssh-inject", f"user:user:file:{key_file}"] == ran[0][-2:]
    assert not key_file.exists()


def test_the_marker_is_refreshed_after_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A completed injection records what the disk now contains."""
    credentials = _credentials()
    resolved = _resolved(tmp_path, _vm("Windows", "Windows"), credentials=credentials)
    target = _data_disk(resolved, "Windows")
    monkeypatch.setattr(inject.context, "build", lambda options: resolved)
    monkeypatch.setattr(inject, "_running_ids", lambda resolved: ())
    _allow_tools(monkeypatch)
    _record(monkeypatch)

    inject.run(Options())

    marker = Path(f"{target}.vm-provision-sha256")
    assert marker.read_text().strip() == inject.provision_marker.fingerprint(
        resolved.vms[0], resolved.vms_dir, credentials
    )


def test_a_dry_run_only_prints_the_marker_refresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A dry run writes no marker file and names the refresh instead."""
    resolved = _resolved(tmp_path, _vm("Windows", "Windows"))
    target = _data_disk(resolved, "Windows")
    monkeypatch.setattr(inject.context, "build", lambda options: resolved)
    monkeypatch.setattr(inject, "_running_ids", lambda resolved: ())
    _allow_tools(monkeypatch)
    ran = _record(monkeypatch)

    inject.run(Options(dry_run=True))

    assert "refresh provision marker for Windows" in capsys.readouterr().out
    assert not Path(f"{target}.vm-provision-sha256").exists()
    assert ran == []


def test_macos_refuses_an_existing_clone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An existing Tart clone is kept unless the operator asks for a re-clone."""
    resolved = _resolved(tmp_path, _vm("MacBook", "macOS"))
    monkeypatch.setattr(inject.context, "build", lambda options: resolved)
    monkeypatch.setattr(inject, "_running_ids", lambda resolved: ())
    monkeypatch.setattr(inject, "_tart_names", lambda: ("MacBook", "macOS"))
    _allow_tools(monkeypatch)
    ran = _record(monkeypatch)

    inject.run(Options())

    assert "already cloned from type base" in capsys.readouterr().out
    assert ran == []


def test_macos_reclones_with_force(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--force`` deletes the stale clone and clones it again."""
    resolved = _resolved(tmp_path, _vm("MacBook", "macOS"))
    monkeypatch.setattr(inject.context, "build", lambda options: resolved)
    monkeypatch.setattr(inject, "_running_ids", lambda resolved: ())
    monkeypatch.setattr(inject, "_tart_names", lambda: ("MacBook", "macOS"))
    _allow_tools(monkeypatch)
    ran = _record(monkeypatch)

    inject.run(Options(force=True))

    assert ["tart", "delete", "MacBook"] in ran
    assert ["tart", "clone", "macOS", "MacBook"] in ran


def test_macos_errors_without_a_type_base(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A clone needs the type base the build-system command produces."""
    resolved = _resolved(tmp_path, _vm("MacBook", "macOS"))
    monkeypatch.setattr(inject.context, "build", lambda options: resolved)
    monkeypatch.setattr(inject, "_running_ids", lambda resolved: ())
    monkeypatch.setattr(inject, "_tart_names", lambda: ("Other",))
    _allow_tools(monkeypatch)
    _record(monkeypatch)

    with pytest.raises(inject.console.VmError):
        inject.run(Options())


def test_the_probe_commands_are_hidden(monkeypatch: pytest.MonkeyPatch) -> None:
    """The registered and running listings feed parsing, so neither prints."""
    calls: list[dict[str, object]] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the probe options and answer with no output."""
        calls.append(dict(options))
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(inject.stream, "run", run)
    assert inject._probe(["tart", "list"]).ok
    assert calls[0]["display"] is stream.Display.HIDDEN
    assert calls[0]["reason"] is stream.HiddenReason.PROTOCOL
    assert "out" not in calls[0]
    assert "err" not in calls[0]


def test_the_running_probe_reads_the_libvirt_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On Linux the probe matches ``virsh list --name`` output against the manifest."""
    resolved = _resolved(tmp_path, _vm("NixOS", "NixOS"))
    monkeypatch.setattr(sys, "platform", "linux")
    _record(monkeypatch, listing="NixOS\nOther\n")

    assert inject._running_ids(resolved) == ("NixOS",)


def test_a_stopped_android_utm_row_is_not_treated_as_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stopped UTM row for Android does not block offline injection."""
    resolved = _resolved(tmp_path, _vm("Android", "Android"))
    monkeypatch.setattr(sys, "platform", "darwin")
    table = (
        "UUID                                    Status    Name\n"
        "--------------------------------------  --------  ---------\n"
        "E6F0D7E0-0000-0000-0000-000000000000 stopped  Android\n"
    )

    def fake_probe(argv: list[str]) -> process.Completed:
        """Answer the UTM probe with a stopped row and Tart with nothing."""
        output = table if Path(argv[0]).name == "utmctl" else ""
        return process.Completed(tuple(argv), 0, output, "")

    monkeypatch.setattr(inject, "_probe", fake_probe)

    assert inject._running_ids(resolved) == ()


def test_tart_running_state_parses_the_json_listing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Tart's JSON ``Running`` flag alone decides which names block injection."""
    resolved = _resolved(tmp_path, _vm("MacBook", "macOS"))
    monkeypatch.setattr(sys, "platform", "darwin")
    probes: list[tuple[str, ...]] = []

    def fake_probe(argv: Sequence[str]) -> process.Completed:
        """Answer Tart with one stopped and one running entry."""
        probes.append(tuple(argv))
        if Path(argv[0]).name == "tart":
            return process.Completed(
                tuple(argv),
                0,
                json.dumps(
                    [
                        {"Name": "MacBook", "Running": False},
                        {"Name": "Other", "Running": True},
                    ]
                ),
                "",
            )
        return process.Completed(tuple(argv), 0, "", "")

    monkeypatch.setattr(inject, "_probe", fake_probe)

    assert inject._running_ids(resolved) == ()
    assert ("tart", "list", "--format", "json") in probes


def test_a_running_tart_guest_blocks_injection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Tart entry whose JSON ``Running`` is true blocks injection."""
    resolved = _resolved(tmp_path, _vm("MacBook", "macOS"))
    monkeypatch.setattr(sys, "platform", "darwin")

    def fake_probe(argv: Sequence[str]) -> process.Completed:
        """Answer Tart with the named guest running."""
        output = (
            json.dumps([{"Name": "MacBook", "Running": True}])
            if Path(argv[0]).name == "tart"
            else ""
        )
        return process.Completed(tuple(argv), 0, output, "")

    monkeypatch.setattr(inject, "_probe", fake_probe)

    assert inject._running_ids(resolved) == ("MacBook",)
