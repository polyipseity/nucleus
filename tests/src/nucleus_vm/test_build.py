"""Tests for ``build``: which type images are built and with what argv.

Every external tool is the conftest stub, which records its argv and answers from
the environment, so the tests prove the arguments the implementation builds
rather than the state of this machine. Builders that would download or run a real
build are replaced through the module's own seams, ``platform`` is patched
wherever the implementation branches on the host, and ``PATH`` is filled with
executable stubs so no test depends on the machine it happens to run on.
"""

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from nucleus.core import jsonio, process, stream
from nucleus_vm import (
    build,
    console,
    context,
    manifest,
    provision_marker,
    sizes,
    windows_iso,
)
from nucleus_vm.credentials import Credentials
from nucleus_vm.options import Options

from .conftest import Tree, posix_double

"""Public API of this test module."""
__all__ = ()

"""The manifest fields every fixture document carries."""
_BASE: dict[str, jsonio.JSON] = {
    "portForwards": [],
    "macAddressPrefix": "52",
    "hostname": "Guest",
}

"""The manifest fields a synthetic guest needs for the cpu and size flags."""
_SIZED: dict[str, jsonio.JSON] = {"cpus": 4, "ram": "8GB", "diskSize": "64GB"}

"""A non-Darwin host, which cannot build the macOS guest."""
_LINUX = SimpleNamespace(system=lambda: "Linux", machine=lambda: "x86_64")

"""A Darwin host, the only one that can build the macOS guest."""
_DARWIN = SimpleNamespace(system=lambda: "Darwin", machine=lambda: "aarch64")

"""A Windows host, which resolves Windows installers through Fido only."""
_WINDOWS = SimpleNamespace(system=lambda: "Windows", machine=lambda: "x86_64")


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


def _type_marker(
    resolved: context.Context,
    vm: manifest.Vm,
    options: Options,
    *,
    with_credentials: bool,
) -> tuple[Path, str]:
    """Return ``vm.type``'s type marker and the fingerprint it must record."""
    marker = provision_marker.type_marker_for(resolved.src_dir / vm.type, vm.type)
    expected = provision_marker.type_fingerprint(
        resolved.vms_dir,
        vm.type,
        credentials=resolved.credentials if with_credentials else None,
        vm=vm,
        options=options,
    )
    return marker, expected


def _write_marker(marker: Path, expected: str) -> None:
    """Record ``expected`` in ``marker``, creating its directory."""
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(f"{expected}\n", encoding="utf-8")


def _fake_tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *names: str) -> None:
    """Put executable stubs named ``names`` on ``PATH`` and nothing else.

    The directory is the test's own, not the fixture's stub directory, so a call
    that names fewer tools than a previous one still hides every other tool.
    """
    bin_dir = tmp_path / "toolbox"
    bin_dir.mkdir(exist_ok=True)
    for existing in bin_dir.iterdir():
        existing.unlink()
    for name in names:
        stub = bin_dir / name
        stub.write_text("#!/bin/sh\n", encoding="utf-8")
        stub.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))


def _tagged(vm_id: str, vm_type: str, **document: jsonio.JSON) -> manifest.Vm:
    """Return a synthetic manifest entry for a guest the fixture does not hold."""
    fields: dict[str, jsonio.JSON] = {
        **_BASE,
        **_SIZED,
        "enabled": True,
        "name": vm_id,
        **document,
    }
    return manifest.Vm(id=vm_id, type=vm_type, document=fields)


def test_types_are_each_enabled_host_type_once(tree: Tree) -> None:
    """The type batch holds every enabled host-matched type, once and sorted."""
    resolved = _resolved(tree)

    assert build._types(resolved) == ("Android", "NixOS")


def test_first_returns_the_enabled_host_guest(tree: Tree) -> None:
    """The first host-matched guest of a type stands in for that type."""
    resolved = _resolved(tree)

    assert build._first(resolved, "NixOS").id == "NixOS"


def test_first_rejects_a_type_the_host_does_not_enable(tree: Tree) -> None:
    """A type no enabled host-matched guest carries cannot be built."""
    resolved = _resolved(tree)

    with pytest.raises(console.VmError, match="Ghost"):
        build._first(resolved, "Ghost")


def test_run_without_names_builds_each_type_and_each_android(
    tree: Tree, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """No name builds every non-Android type once and every Android guest."""
    resolved = _resolved(tree)
    built: list[str] = []
    android: list[str] = []
    monkeypatch.setattr(build, "_build_type", lambda r, o, t: built.append(t))
    monkeypatch.setattr(build, "_build_android", lambda r, o, vm: android.append(vm.id))
    expected = [
        vm.id
        for vm in manifest.host_enabled(resolved.vms, resolved.host)
        if vm.type == "Android"
    ]

    assert build.run(Options(repo_root=tree.repo.as_posix())) == 0

    assert built == ["NixOS"]
    assert android == expected
    assert capsys.readouterr().out.endswith("VM: done\n")


def test_run_with_names_builds_only_the_named_type(
    tree: Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A named type is the only type built."""
    built: list[str] = []
    android: list[str] = []
    monkeypatch.setattr(build, "_build_type", lambda r, o, t: built.append(t))
    monkeypatch.setattr(build, "_build_android", lambda r, o, vm: android.append(vm.id))

    options = Options(repo_root=tree.repo.as_posix(), arguments=("NixOS",))

    assert build.run(options) == 0
    assert built == ["NixOS"]
    assert android == []


def test_run_with_the_android_name_builds_every_android_guest(
    tree: Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Android type is downloaded per guest, so each id is built."""
    resolved = _resolved(tree)
    built: list[str] = []
    android: list[str] = []
    monkeypatch.setattr(build, "_build_type", lambda r, o, t: built.append(t))
    monkeypatch.setattr(build, "_build_android", lambda r, o, vm: android.append(vm.id))
    expected = [
        vm.id
        for vm in manifest.host_enabled(resolved.vms, resolved.host)
        if vm.type == "Android"
    ]

    options = Options(repo_root=tree.repo.as_posix(), arguments=("Android",))

    assert build.run(options) == 0
    assert built == []
    assert android == expected


def test_run_rejects_a_named_type_the_host_does_not_enable(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """A name that is not an enabled host-matched type abandons the run."""
    with pytest.raises(console.VmError, match="Ghost"):
        build.run(Options(repo_root=tree.repo.as_posix(), arguments=("Ghost",)))

    assert "no enabled VM of type 'Ghost'" in capsys.readouterr().err


def test_build_type_rejects_an_unsupported_type(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """A type with no builder is named and skipped."""
    resolved = _resolved(tree)

    with pytest.raises(console.VmError, match="Android"):
        build._build_type(resolved, Options(), "Android")

    assert "unsupported VM type for system build: Android" in capsys.readouterr().err


def test_build_type_reports_a_failing_builder_without_propagating(
    tree: Tree, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A builder failure skips only that type and is reported, never raised."""
    resolved = _resolved(tree)

    def failing(*arguments: object) -> None:
        """Stand in for a builder whose prerequisite is missing."""
        raise console.VmError("nix is unavailable")

    monkeypatch.setattr(build, "_build_nixos", failing)

    build._build_type(resolved, Options(), "NixOS")

    captured = capsys.readouterr()
    assert "NixOS image build skipped" in captured.out
    assert "nix is unavailable" in captured.err


def test_qcow2_in_returns_a_named_image(tmp_path: Path) -> None:
    """A path that is itself the image is returned unchanged."""
    image = tmp_path / "system.qcow2"
    image.write_bytes(b"qcow2")

    assert build._qcow2_in(image) == image


def test_qcow2_in_follows_the_result_symlink(tmp_path: Path) -> None:
    """The store directory a ``result`` symlink names is searched for the image."""
    store = tmp_path / "store"
    (store / "nixos").mkdir(parents=True)
    produced = store / "nixos" / "nixos.qcow2"
    produced.write_bytes(b"qcow2")
    link = tmp_path / "result"
    link.symlink_to(store)

    found = build._qcow2_in(link)
    assert found is not None
    assert found.resolve() == produced.resolve()


def test_qcow2_in_is_none_without_an_image(tmp_path: Path) -> None:
    """An empty or absent result directory produces nothing."""
    empty = tmp_path / "empty"
    empty.mkdir()

    assert build._qcow2_in(empty) is None
    assert build._qcow2_in(tmp_path / "missing") is None


def test_nixos_image_is_a_no_op_when_the_marker_matches(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """An image built from the current config is not rebuilt."""
    resolved = _resolved(tree)
    vm = _vm(resolved, "NixOS")
    image = resolved.system_image(vm.type)
    image.parent.mkdir(parents=True, exist_ok=True)
    image.write_bytes(b"qcow2")
    marker, expected = _type_marker(resolved, vm, Options(), with_credentials=False)
    _write_marker(marker, expected)

    build._build_nixos(resolved, Options(), vm)

    assert "NixOS image already built" in capsys.readouterr().out
    assert tree.calls() == ()


def test_nixos_dry_run_prints_the_nix_invocation_and_writes_nothing(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """A dry run names the nix invocation instead of running it."""
    resolved = _resolved(tree)
    vm = _vm(resolved, "NixOS")
    guest = resolved.vms_dir / "NixOS" / "base-guest.nix"
    guest.parent.mkdir(parents=True, exist_ok=True)
    guest.write_text("{}\n", encoding="utf-8")

    build._build_nixos(resolved, Options(dry_run=True), vm)

    out = capsys.readouterr().out
    assert "nix run" in out
    assert "--configuration" in out
    assert tree.calls() == ()
    assert not resolved.system_image(vm.type).exists()


def test_nixos_build_errors_without_the_guest_base_config(tree: Tree) -> None:
    """The NixOS guest base config is a hard prerequisite."""
    resolved = _resolved(tree)
    vm = _vm(resolved, "NixOS")

    with pytest.raises(console.VmError, match="base-guest.nix"):
        build._build_nixos(resolved, Options(dry_run=True), vm)


@posix_double
def test_resize_to_grows_the_image_and_records_the_marker(
    tree: Tree, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A too-small image is grown to the wanted size and fingerprinted."""
    image = tmp_path / "system image.qcow2"
    image.write_bytes(b"qcow2")
    marker = tmp_path / "build.marker"
    monkeypatch.setenv("QEMU_SIZE", "1000")

    build._resize_to(image, 2000, marker, "fingerprint")

    assert ("qemu-img", f"resize {image} 2000") in tree.calls()
    assert marker.read_text(encoding="utf-8") == "fingerprint\n"


def test_macos_build_skips_off_darwin(
    tree: Tree, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Tart needs Virtualization.framework, so a non-Darwin host builds nothing."""
    resolved = _resolved(tree)
    vm = _tagged("MacBook", "macOS")
    monkeypatch.setattr(build, "platform", _LINUX)

    build._build_macos(resolved, Options(), vm)

    assert "requires a macOS host" in capsys.readouterr().out
    assert tree.calls() == ()


@posix_double
def test_macos_build_errors_without_tart_or_packer(
    tree: Tree, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Tart and Packer are both required to build the macOS guest."""
    resolved = _resolved(tree)
    vm = _tagged("MacBook", "macOS")
    monkeypatch.setattr(build, "platform", _DARWIN)

    _fake_tools(tmp_path, monkeypatch)
    with pytest.raises(console.VmError) as failure:
        build._build_macos(resolved, Options(), vm)
    assert "tart" in str(failure.value)

    _fake_tools(tmp_path, monkeypatch, "tart")
    with pytest.raises(console.VmError) as failure:
        build._build_macos(resolved, Options(), vm)
    assert "packer" in str(failure.value)


@posix_double
def test_macos_build_is_a_no_op_for_a_matching_marker(
    tree: Tree,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A registered tart VM built from the current inputs is left alone."""
    credentials = _credentials()
    resolved = _resolved(tree, credentials=credentials)
    vm = _tagged("MacBook", "macOS")
    monkeypatch.setattr(build, "platform", _DARWIN)
    _fake_tools(tmp_path, monkeypatch, "tart", "packer")
    monkeypatch.setattr(build, "_tart_names", lambda: ("macOS",))
    marker, expected = _type_marker(resolved, vm, Options(), with_credentials=True)
    _write_marker(marker, expected)

    build._build_macos(resolved, Options(), vm)

    assert "already exists for the current guest config" in capsys.readouterr().out
    assert tree.calls() == ()


@posix_double
def test_macos_build_rebuilds_on_drift(
    tree: Tree,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A stale marker deletes the tart VM and builds it again, redacted."""
    credentials = _credentials()
    resolved = _resolved(tree, credentials=credentials)
    vm = _tagged("MacBook", "macOS")
    monkeypatch.setattr(build, "platform", _DARWIN)
    _fake_tools(tmp_path, monkeypatch, "tart", "packer")
    monkeypatch.setattr(build, "_tart_names", lambda: ("macOS",))
    marker, _expected = _type_marker(
        resolved, vm, Options(dry_run=True), with_credentials=True
    )
    _write_marker(marker, "stale")

    build._build_macos(resolved, Options(dry_run=True), vm)

    out = capsys.readouterr().out
    assert "drift detected, rebuilding" in out
    assert "tart delete macOS" in out
    assert "packer build" in out
    assert "guest_password=<redacted>" in out
    assert "guest_password=secret" not in out
    assert marker.read_text(encoding="utf-8") == "stale\n"


def test_windows_image_is_a_no_op_when_the_marker_matches(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """An image built from the current config and credentials is not rebuilt."""
    credentials = _credentials()
    resolved = _resolved(tree, credentials=credentials)
    vm = _vm(resolved, "Windows")
    image = resolved.system_image(vm.type)
    image.parent.mkdir(parents=True, exist_ok=True)
    image.write_bytes(b"qcow2")
    marker, expected = _type_marker(resolved, vm, Options(), with_credentials=True)
    _write_marker(marker, expected)

    build._build_windows(resolved, Options(), vm)

    assert "Windows image already built" in capsys.readouterr().out
    assert tree.calls() == ()


def test_windows_build_url_source_requires_an_iso_url(
    tree: Tree,
) -> None:
    """The ``url`` source with a null ``Windows.isoUrl`` is a source error."""
    credentials = _credentials()
    resolved = _resolved(tree, credentials=credentials)
    vm = _vm(resolved, "Windows")

    with pytest.raises(console.VmError, match="Windows.isoUrl"):
        build._build_windows(
            resolved, Options(windows_iso_source="url", dry_run=True), vm
        )


def test_windows_build_auto_without_a_url_or_backend_is_a_clear_error(
    tree: Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Auto resolution on POSIX with no URL or backend names both options."""
    credentials = _credentials()
    resolved = _resolved(tree, credentials=credentials)
    vm = _vm(resolved, "Windows")
    monkeypatch.setattr(windows_iso, "platform", _LINUX)

    with pytest.raises(console.VmError, match="Mido or Fido") as failure:
        build._build_windows(resolved, Options(dry_run=True), vm)

    assert "--windows-iso" in str(failure.value)


def test_windows_build_auto_on_windows_without_fido_is_a_clear_error(
    tree: Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Auto resolution on Windows with no Fido names the requirement."""
    credentials = _credentials()
    resolved = _resolved(tree, credentials=credentials)
    vm = _vm(resolved, "Windows")
    monkeypatch.setattr(windows_iso, "platform", _WINDOWS)

    with pytest.raises(console.VmError, match="Fido is unavailable") as failure:
        build._build_windows(resolved, Options(dry_run=True), vm)

    assert "--windows-iso" in str(failure.value)


@posix_double
def test_windows_build_passes_an_explicit_iso_to_packer_without_network(
    tree: Tree,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A supplied ISO reaches Packer unchanged and no download runs."""
    credentials = _credentials()
    resolved = _resolved(tree, credentials=credentials)
    vm = _vm(resolved, "Windows")
    iso = tmp_path / "Win11.iso"
    iso.write_bytes(b"iso")
    _fake_tools(tmp_path, monkeypatch, "packer")

    build._build_windows(resolved, Options(windows_iso=str(iso), dry_run=True), vm)

    out = capsys.readouterr().out
    assert f"using Windows installer: {iso}" in out
    assert "packer build" in out
    assert f"windows_iso={iso}" in out
    assert "guest_password=<redacted>" in out
    assert tree.calls() == ()
    assert not resolved.system_image(vm.type).exists()


@posix_double
def test_windows_build_passes_a_relative_iso_as_an_absolute_path(
    tree: Tree,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A relative ISO is made absolute before Packer runs in the template cwd."""
    credentials = _credentials()
    resolved = _resolved(tree, credentials=credentials)
    vm = _vm(resolved, "Windows")
    caller = tmp_path / "caller"
    caller.mkdir()
    monkeypatch.chdir(caller)
    iso = Path("Win11.iso")
    iso.write_bytes(b"iso")
    expected = iso.absolute()
    _fake_tools(tmp_path, monkeypatch, "packer")

    build._build_windows(resolved, Options(windows_iso=str(iso), dry_run=True), vm)

    out = capsys.readouterr().out
    packer_dir = resolved.vms_dir / "Windows"
    assert packer_dir != caller
    assert f"using Windows installer: {iso}" in out
    assert f"cd {packer_dir} && packer build" in out
    assert f"windows_iso={expected}" in out
    assert "guest_password=<redacted>" in out
    assert tree.calls() == ()
    assert not resolved.system_image(vm.type).exists()


@posix_double
def test_windows_build_uses_a_cached_installer_without_network(
    tree: Tree,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A cached installer is used and nothing is downloaded."""
    credentials = _credentials()
    resolved = _resolved(tree, credentials=credentials)
    vm = _vm(resolved, "Windows")
    cached = resolved.src_dir / "Windows" / "installer.iso"
    cached.parent.mkdir(parents=True, exist_ok=True)
    cached.write_bytes(b"iso")
    _fake_tools(tmp_path, monkeypatch, "packer")

    build._build_windows(resolved, Options(dry_run=True), vm)

    out = capsys.readouterr().out
    assert f"using cached Windows installer: {cached}" in out
    assert "packer build" in out
    assert "guest_password=<redacted>" in out
    assert not any(call[0] == "curl" for call in tree.calls())
    assert not resolved.system_image(vm.type).exists()


def test_android_build_rejects_share_dev_dir(tree: Tree) -> None:
    """Android has no host filesystem sharing, so the flag is refused."""
    resolved = _resolved(tree)
    vm = _tagged("Android", "Android", shareDevDir=True)

    with pytest.raises(console.VmError, match="shareDevDir"):
        build._build_android(resolved, Options(), vm)


@posix_double
def test_android_build_creates_the_userdata_disk(
    tree: Tree,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The missing userdata disk is created at the manifest size.

    The run happens in ``tmp_path`` because the ``qemu-img`` stub writes the
    file its last argv names, which is the size here.
    """
    monkeypatch.chdir(tmp_path)
    resolved = _resolved(tree)
    vm = _vm(resolved, "Android")
    monkeypatch.setattr(build, "_android_system", lambda *arguments: None)
    monkeypatch.setattr(build, "_android_gsi", lambda *arguments: None)
    monkeypatch.setattr(build.disk, "validate", lambda *arguments: True)
    userdata = resolved.disk(vm.id)
    wanted = sizes.parse_size(vm.disk_size)

    build._build_android(resolved, Options(), vm)

    assert ("qemu-img", f"create -f qcow2 {userdata} {wanted}") in tree.calls()
    out = capsys.readouterr().out
    assert f"creating userdata disk, {wanted} bytes..." in out
    assert "Android image build complete for 'Android'" in out


def test_android_build_is_a_dry_run_without_downloads(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """A dry run names the work it would do and touches nothing."""
    resolved = _resolved(tree)
    vm = _vm(resolved, "Android")
    userdata = resolved.disk(vm.id)

    build._build_android(resolved, Options(dry_run=True), vm)

    assert (
        f"[dry-run] download LineageOS base when absent, create userdata {userdata}"
        in (capsys.readouterr().out)
    )
    assert tree.calls() == ()
    assert not userdata.exists()


def test_android_gsi_is_skipped_without_a_url(tree: Tree) -> None:
    """No ``Android.gsiUrl`` means the Lineage-only image is complete."""
    resolved = _resolved(tree)
    vm = _tagged("Android", "Android")

    build._android_gsi(Options(), vm, resolved.src_dir / "Android")

    assert tree.calls() == ()


def test_android_gsi_is_refused_without_the_licence(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """A ``gsiUrl`` is only downloaded once the licence is accepted."""
    resolved = _resolved(tree)
    vm = _tagged("Android", "Android", Android={"gsiUrl": "https://example.test/g.zip"})
    type_src = resolved.src_dir / "Android"
    type_src.mkdir(parents=True, exist_ok=True)

    with pytest.raises(console.VmError, match="license"):
        build._android_gsi(Options(), vm, type_src)

    assert not (type_src / "GSI image.qcow2").exists()
    assert tree.calls() == ()


def test_redacted_masks_only_the_guest_password() -> None:
    """Every other argument is rendered as it was passed."""
    argv = [
        "packer",
        "build",
        "-var",
        "guest_password=secret",
        "-var",
        "guest_username=user",
    ]

    assert build._redacted(argv) == (
        "packer build -var guest_password=<redacted> -var guest_username=user"
    )


def test_the_tart_and_release_probes_are_hidden(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The Tart listing and the GitHub redirect feed parsing, so neither prints."""
    calls: list[dict[str, object]] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the probe options and answer with an empty or redirect body."""
        calls.append(dict(options))
        body = (
            "location: https://github.com/jqssun/android-lineage-qemu/releases/download/"
            "tag/boot.img\n"
            if "-fsI" in argv
            else ""
        )
        return process.Completed(argv=tuple(argv), returncode=0, stdout=body, stderr="")

    monkeypatch.setattr(build.shutil, "which", lambda name: "/usr/bin/tart")
    monkeypatch.setattr(build.stream, "run", run)
    assert build._tart_names() == ()
    assert build._release_tag("boot.img") == "tag"
    assert len(calls) == 2
    for options in calls:
        assert options["display"] is stream.Display.HIDDEN
        assert options["reason"] is stream.HiddenReason.PROTOCOL
        assert "out" not in options
        assert "err" not in options


def test_tart_names_are_empty_without_tart(
    tree: Tree, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An absent Tart registers no guests, which is not an error."""
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))

    assert build._tart_names() == ()
    assert tree.calls() == ()


@posix_double
def test_tart_names_parse_the_listing(
    tree: Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second column of every row after the header is a registered name."""
    monkeypatch.setenv("TART_TABLE", "local  Guest\nlocal  Second\n")

    assert build._tart_names() == ("Guest", "Second")
    assert ("tart", "list") in tree.calls()


@posix_double
def test_tart_names_are_empty_when_the_listing_fails(
    tree: Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A listing Tart refuses leaves the registration set empty."""
    monkeypatch.setenv("TART_LIST_FAIL", "1")

    assert build._tart_names() == ()
