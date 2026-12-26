"""``build-system``: building each type's shared, identity-free system image.

One image per type serves every guest of that type, so the per-type builders
here only bake in the config and, for Windows and macOS, the guest credentials.
Per-VM identity is injected onto the data disk later, which is why a NixOS image
fingerprints its config alone.
"""

import platform
import re
import shutil
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, stream
from nucleus_vm import (
    console,
    context,
    disk,
    identity,
    manifest,
    provision_marker,
    sizes,
    tools,
    windows_iso,
)
from nucleus_vm.options import Options

"""Public API of this module."""
__all__ = ("run",)

"""The guest type that is downloaded per VM rather than built once per type."""
_ANDROID_TYPE = "Android"

"""The directory name that holds a type's Packer or format sources."""
_PACKER_BUILD_DIR = "Packer"

"""The type image file name every builder writes."""
_SYSTEM_IMAGE = "system image.qcow2"

"""The Android artifacts each live beside the type image."""
_ANDROID_LINEAGE_ZIP = "Lineage download.zip"

"""Where the LineageOS zip is unpacked before the image is taken from it."""
_ANDROID_LINEAGE_EXTRACT = "Lineage extract"

"""The Android GSI download, kept only long enough to extract ``system.img``."""
_ANDROID_GSI_ZIP = "GSI download.zip"

"""The GSI payload name, which the guest sees as a read-only disk."""
_ANDROID_GSI_IMAGE = "GSI image.qcow2"

"""The architecture names the guest build treats as ARM."""
_ARM64 = ("aarch64", "arm64")

"""Where the LineageOS QEMU images are published."""
_JQSSUN = "https://github.com/jqssun/android-lineage-qemu"

"""The label every VM child line carries."""
_LABEL = "vm"


def run(options: Options) -> int:
    """Build every distinct host-matched type, then each Android guest's image."""
    resolved = context.build(options)
    types = _types(resolved)
    if not options.arguments:
        for vm_type in types:
            if vm_type == _ANDROID_TYPE:
                continue
            _build_type(resolved, options, vm_type)
        for vm in manifest.host_enabled(resolved.vms, resolved.host):
            if vm.type == _ANDROID_TYPE:
                _build_android(resolved, options, vm)
    else:
        for vm_type in options.arguments:
            if vm_type not in types:
                console.error(
                    f"no enabled VM of type {vm_type!r} configured for host "
                    f"{resolved.host!r}"
                )
            if vm_type == _ANDROID_TYPE:
                for vm in manifest.host_enabled(resolved.vms, resolved.host):
                    if vm.type == _ANDROID_TYPE:
                        _build_android(resolved, options, vm)
                continue
            _build_type(resolved, options, vm_type)
    console.done()
    return 0


def _types(resolved: context.Context) -> tuple[str, ...]:
    """Return every distinct enabled, host-matched type, sorted."""
    return tuple(
        sorted({vm.type for vm in manifest.host_enabled(resolved.vms, resolved.host)})
    )


def _first(resolved: context.Context, vm_type: str) -> manifest.Vm:
    """Return the first enabled host-matched VM of ``vm_type``."""
    for vm in manifest.host_enabled(resolved.vms, resolved.host):
        if vm.type == vm_type:
            return vm
    raise console.VmError(
        f"no enabled VM of type {vm_type!r} configured for host {resolved.host!r}"
    )


def _build_type(resolved: context.Context, options: Options, vm_type: str) -> None:
    """Build one type's image, reporting a failure without aborting the batch."""
    vm = _first(resolved, vm_type)
    builders = {
        "NixOS": _build_nixos,
        "Windows": _build_windows,
        "macOS": _build_macos,
    }
    builder = builders.get(vm_type)
    if builder is None:
        console.error(f"unsupported VM type for system build: {vm_type}")
        return
    try:
        builder(resolved, options, vm)
    except console.VmError as failure:
        console.say(
            f"{vm_type} image build skipped for type {vm_type!r} "
            f"(prerequisite missing or build failed; see above)"
        )
        console.warn(str(failure))


def _type_marker(
    resolved: context.Context,
    vm: manifest.Vm,
    options: Options,
    *,
    with_credentials: bool,
) -> tuple[Path, str]:
    """Return the type marker and the fingerprint its image must record."""
    type_src = resolved.src_dir / vm.type
    marker = provision_marker.type_marker_for(type_src, vm.type)
    expected = provision_marker.type_fingerprint(
        resolved.vms_dir,
        vm.type,
        credentials=resolved.credentials if with_credentials else None,
        vm=vm,
        options=options,
    )
    return marker, expected


def _resize_to(image: Path, wanted: int, marker: Path, expected: str) -> None:
    """Grow ``image`` to ``wanted`` bytes, then record what it was built from."""
    current = disk.virtual_size(image)
    if current < wanted:
        disk.resize(image, wanted, shrink=False)
    provision_marker.refresh(marker, expected)


def _build_nixos(resolved: context.Context, options: Options, vm: manifest.Vm) -> None:
    """Build the identity-free NixOS image with nixos-generators."""
    image = resolved.system_image(vm.type)
    marker, expected = _type_marker(resolved, vm, options, with_credentials=False)
    if image.is_file() and provision_marker.matches(marker, expected):
        console.say(f"NixOS image already built for the current guest config: {image}")
        return
    arch = platform.machine()
    arm = arch in _ARM64
    system = "aarch64-linux" if arm else "x86_64-linux"
    format_name = "qcow-efi-btrfs.nix" if arm else "qcow-btrfs.nix"
    format_path = resolved.vms_dir / "NixOS" / "formats" / format_name
    guest_nix = resolved.vms_dir / "NixOS" / "base-guest.nix"
    if not guest_nix.is_file():
        raise console.VmError(f"nixos guest base config not found: {guest_nix}")
    if options.dry_run:
        console.dry_run(
            f"nix run {resolved.repo_root}/src#nixos-generators -- "
            f"--format-path {format_path} --system {system} "
            f"--configuration {guest_nix} -o <tmpdir>"
        )
        return
    console.say(f"building NixOS image (system={system}, format={format_path.stem})...")
    with tempfile.TemporaryDirectory() as tmp:
        out_link = Path(tmp) / "result"
        stream.run(
            [
                "nix",
                "run",
                f"{resolved.repo_root}/src#nixos-generators",
                "--",
                "--format-path",
                str(format_path),
                "--system",
                system,
                "--configuration",
                str(guest_nix),
                "-o",
                str(out_link),
            ],
            display=stream.Display.LIVE,
            label=_LABEL,
            check=True,
        )
        produced = _qcow2_in(out_link)
        if produced is None:
            raise console.VmError(f"nixos-generators produced no .qcow2 via {out_link}")
        image.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(produced, image)
    image.chmod(image.stat().st_mode | 0o200)
    _resize_to(image, sizes.parse_size(vm.disk_size), marker, expected)
    console.say(f"NixOS image ready: {image}")


def _qcow2_in(root: Path) -> Path | None:
    """Return the single QCOW2 behind ``root``, following the result symlink."""
    if root.is_file() and root.suffix == ".qcow2":
        return root
    if not root.exists():
        return None
    found = sorted(p for p in root.rglob("*.qcow2") if p.is_file())
    return found[0] if found else None


def _build_macos(resolved: context.Context, options: Options, vm: manifest.Vm) -> None:
    """Build the macOS type VM with the Packer Tart template."""
    if platform.system() != "Darwin":
        console.say(
            "macOS guest build requires a macOS host (Tart uses "
            "Virtualization.framework); skipping"
        )
        return
    tools.require("tart")
    tools.require("packer")
    marker, expected = _type_marker(resolved, vm, options, with_credentials=True)
    if vm.type in _tart_names():
        if provision_marker.matches(marker, expected):
            console.say(
                f"tart VM {vm.type!r} already exists for the current guest "
                "config and credentials"
            )
            return
        console.say(
            f"macOS guest config/credential drift detected; rebuilding tart VM "
            f"{vm.type!r}"
        )
        if options.dry_run:
            console.dry_run(f"tart delete {vm.type}")
        else:
            stream.run(
                ["tart", "delete", vm.type],
                display=stream.Display.LIVE,
                label=_LABEL,
                check=True,
            )
            marker.unlink(missing_ok=True)
    packer_dir = resolved.vms_dir / "macOS"
    disk_gib = -(-sizes.parse_size(vm.disk_size) // 1_000_000_000)
    mem_gib = -(-sizes.parse_size(vm.ram) // 1_073_741_824)
    credentials = _credentials(resolved)
    argv = [
        "packer",
        "build",
        "-var",
        f"vm_name={vm.type}",
        "-var",
        f"macos_version={_document_text(vm, 'macOS', 'version')}",
        "-var",
        f"guest_username={credentials.username}",
        "-var",
        f"guest_password={credentials.password}",
        "-var",
        f"vm_hostname={vm.type.lower()}",
        "-var",
        f"disk_size_gib={disk_gib}",
        "-var",
        f"memory_gib={mem_gib}",
        "-var",
        f"cpus={vm.cpus}",
        ".",
    ]
    console.say(
        f"building macOS {_document_text(vm, 'macOS', 'version')} VM via Packer "
        f"Tart (disk={disk_gib} GiB, mem={mem_gib} GiB, cpus={vm.cpus})..."
    )
    if options.dry_run:
        console.dry_run(f"cd {packer_dir} && {_redacted(argv)}")
        return
    stream.run(
        ["packer", "init", "."],
        display=stream.Display.LIVE,
        label=_LABEL,
        cwd=packer_dir,
        check=True,
    )
    stream.run(
        argv,
        display=stream.Display.LIVE,
        label=_LABEL,
        shown_argv=_shown(argv),
        cwd=packer_dir,
        check=True,
    )
    provision_marker.refresh(marker, expected)
    console.say(f"macOS VM {vm.type!r} built and registered in tart")


def _build_windows(
    resolved: context.Context, options: Options, vm: manifest.Vm
) -> None:
    """Build the Windows type image with the Packer QEMU template."""
    type_src = resolved.src_dir / vm.type
    image = resolved.system_image(vm.type)
    marker, expected = _type_marker(resolved, vm, options, with_credentials=True)
    if image.is_file():
        if provision_marker.matches(marker, expected):
            console.say(
                "Windows image already built for the current guest config and "
                f"credentials: {image}"
            )
            return
        console.say(
            f"Windows image guest config/credential drift detected; rebuilding: {image}"
        )
        if options.dry_run:
            console.dry_run(f"rm -f {image} {marker}")
            return
        image.unlink(missing_ok=True)
        marker.unlink(missing_ok=True)
    iso = windows_iso.resolve(resolved, options, vm, type_src)
    if iso is None:
        return
    tools.require("packer")
    packer_dir = resolved.vms_dir / "Windows"
    credentials = _credentials(resolved)
    argv = [
        "packer",
        "build",
        "-var",
        f"disk_size={sizes.parse_size(vm.disk_size)}",
        "-var",
        f"guest_username={credentials.username}",
        "-var",
        f"guest_password={credentials.password}",
        "-var",
        f"vm_hostname={vm.type.lower()}",
        "-var",
        f"windows_iso={iso.absolute()}",
        ".",
    ]
    console.say(
        f"building Windows 11 image (disk={sizes.parse_size(vm.disk_size)} bytes, "
        f"accelerator={resolved.accelerator})..."
    )
    if options.dry_run:
        console.dry_run(f"cd {packer_dir} && {_redacted(argv)}")
        return
    stream.run(
        ["packer", "init", "."],
        display=stream.Display.LIVE,
        label=_LABEL,
        cwd=packer_dir,
        check=True,
    )
    stream.run(
        argv,
        display=stream.Display.LIVE,
        label=_LABEL,
        shown_argv=_shown(argv),
        cwd=packer_dir,
        check=True,
    )
    _resize_to(image, sizes.parse_size(vm.disk_size), marker, expected)
    console.say(f"Windows image ready: {image}")


def _build_android(
    resolved: context.Context, options: Options, vm: manifest.Vm
) -> None:
    """Prepare one Android guest's system, userdata, and optional GSI images."""
    if vm.share_dev_dir:
        raise console.VmError(
            f"shareDevDir is not supported for Android VM {vm.id!r}; Android does "
            "not support host filesystem sharing via QEMU"
        )
    type_src = resolved.src_dir / _ANDROID_TYPE
    system_image = type_src / _android_name(vm, "systemImage")
    userdata = resolved.disk(vm.id)
    console.say(f"preparing Android images for {vm.id!r}...")
    if options.dry_run:
        console.dry_run(
            f"download LineageOS base when absent, create userdata {userdata}, "
            f"fetch the GSI when gsiUrl is set"
        )
        return
    type_src.mkdir(parents=True, exist_ok=True)
    _android_system(resolved, vm, system_image, type_src)
    _android_userdata(vm, userdata, options)
    _android_gsi(options, vm, type_src)
    console.say(f"Android image build complete for {vm.id!r}")


def _lineage_url(vm: manifest.Vm) -> str:
    """Resolve the newest LineageOS QEMU zip for ``vm``'s architecture.

    The project publishes rolling releases, so the tag is read from the redirect
    of a known asset and the zip is then found on that release's asset page.

    Raises:
        VmError: When either lookup returns nothing usable.
    """
    suffix = identity.arch_suffix(vm)
    asset = f"boot_{suffix}.img"
    tag = _release_tag(asset)
    page = stream.run(
        [
            "curl",
            "-fsSL",
            f"{_JQSSUN}/releases/expanded_assets/{tag}",
        ],
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
        out=sys.stderr,
        err=sys.stderr,
    )
    if not page.ok:
        raise console.VmError(f"failed to fetch jqssun release asset list for {tag}")
    pattern = re.compile(
        rf'href="(/jqssun/android-lineage-qemu/releases/download/[^"]*'
        rf'UTM-VM-lineage-.*virtio_{suffix}[^"]*)"'
    )
    found = pattern.search(page.stdout)
    if found is None:
        raise console.VmError(
            f"no LineageOS UTM zip found in jqssun release {tag} for {suffix}"
        )
    return f"https://github.com{found.group(1)}"


def _release_tag(asset: str) -> str:
    """Read the release tag from the redirect of one known asset name."""
    resolved = stream.run(
        ["curl", "-fsI", f"{_JQSSUN}/releases/latest/download/{asset}"],
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
        out=sys.stderr,
        err=sys.stderr,
    )
    if not resolved.ok:
        raise console.VmError(f"failed to resolve jqssun release redirect for {asset}")
    for line in resolved.stdout.splitlines():
        if line.lower().startswith("location:"):
            location = line.split(":", 1)[1].strip()
            found = re.search(r"/releases/download/([^/]+)/", location)
            if found is not None:
                return cast("str", found.group(1))
    raise console.VmError(
        f"failed to resolve jqssun release tag for {asset} (no Location header)"
    )


def _android_name(vm: manifest.Vm, field: str) -> str:
    """Return an ``Android.<field>`` name from the manifest document."""
    return _document_text(vm, "Android", field)


def _android_system(
    resolved: context.Context, vm: manifest.Vm, image: Path, type_src: Path
) -> None:
    """Fetch the LineageOS base image when it is missing."""
    if image.is_file():
        console.say(f"system image already exists: {image}")
        return
    zip_path = type_src / _ANDROID_LINEAGE_ZIP
    console.say(f"downloading LineageOS base image for {vm.id!r}...")
    url = _lineage_url(vm)
    if not stream.run(
        ["curl", "-fL", "-o", str(zip_path), url],
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
    ).ok:
        raise console.VmError("failed to download LineageOS zip")
    extract = type_src / _ANDROID_LINEAGE_EXTRACT
    if extract.is_dir():
        shutil.rmtree(extract)
    extract.mkdir(parents=True)
    stream.run(
        ["unzip", "-q", str(zip_path), "-d", str(extract)],
        display=stream.Display.LIVE,
        label=_LABEL,
        check=True,
    )
    candidates = sorted(
        (p for p in extract.rglob("*.qcow2") if p.is_file()),
        key=lambda p: p.stat().st_size,
        reverse=True,
    )
    if not candidates:
        raise console.VmError(
            "no qcow2 system image found inside extracted LineageOS bundle"
        )
    shutil.copyfile(candidates[0], image)
    shutil.rmtree(extract)
    zip_path.unlink(missing_ok=True)
    if not disk.validate(
        image, f"Android system image for {vm.id}", sizes.parse_size(vm.min_image_size)
    ):
        raise console.VmError(f"Android system image is invalid: {image}")
    console.say(f"system image ready: {image}")


def _android_userdata(vm: manifest.Vm, userdata: Path, options: Options) -> None:
    """Create the userdata disk when absent; never reset it here."""
    wanted = sizes.parse_size(vm.disk_size)
    userdata.parent.mkdir(parents=True, exist_ok=True)
    if userdata.is_file():
        console.say(f"userdata disk already exists: {userdata}")
        return
    console.say(f"creating userdata disk ({wanted} bytes)...")
    stream.run(
        ["qemu-img", "create", "-f", "qcow2", str(userdata), str(wanted)],
        display=stream.Display.LIVE,
        label=_LABEL,
        check=True,
    )
    if not disk.validate(
        userdata,
        f"Android userdata disk for {vm.id}",
        sizes.parse_size(vm.min_image_size),
    ):
        raise console.VmError(f"Android userdata disk is invalid: {userdata}")
    console.say(f"userdata disk ready: {userdata}")


def _android_gsi(options: Options, vm: manifest.Vm, type_src: Path) -> None:
    """Extract the GSI payload when the manifest names one."""
    url = _document_text(vm, "Android", "gsiUrl")
    if not url:
        console.say("no GSI URL set; skipping GSI download (Lineage-only)")
        return
    target = type_src / _ANDROID_GSI_IMAGE
    if target.is_file():
        console.say(f"GSI system image already exists: {target}")
        return
    if not options.accept_gsi_license:
        raise console.VmError(
            f"GSI license not accepted for {vm.id!r}; see "
            "https://developer.android.com/license"
        )
    console.say("GSI license: https://developer.android.com/license")
    zip_path = type_src / _ANDROID_GSI_ZIP
    console.say("downloading GSI system image...")
    if not stream.run(
        ["curl", "-fL", "-o", str(zip_path), url],
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
    ).ok:
        raise console.VmError(f"failed to download GSI zip from {url}")
    stream.run(
        ["unzip", "-q", "-o", str(zip_path), "system.img", "-d", str(type_src)],
        display=stream.Display.LIVE,
        label=_LABEL,
        check=True,
    )
    extracted = type_src / "system.img"
    if not extracted.is_file():
        raise console.VmError("GSI system.img not found after extraction")
    extracted.replace(target)
    zip_path.unlink(missing_ok=True)
    console.say(f"GSI system image ready: {target}")


def _credentials(resolved: context.Context):
    """Return the guest credentials, which every identity-baking build needs."""
    if resolved.credentials is None:
        raise console.VmError(
            "guest credentials not resolved; cannot build an image that bakes "
            "guest identity"
        )
    return resolved.credentials


def _document_text(vm: manifest.Vm, section: str, field: str) -> str:
    """Return one nested manifest string field, or the empty string."""
    block = vm.document.get(section)
    if not isinstance(block, Mapping):
        return ""
    # WHY: the runtime check above proves the mapping, but the document type
    # leaves the key and value types open.
    narrowed = cast("Mapping[str, jsonio.JSON]", block)
    value = narrowed.get(field)
    return value if isinstance(value, str) else ""


def _shown(argv: Sequence[str]) -> tuple[str, ...]:
    """Return ``argv`` with the guest password masked for the announcement."""
    return tuple(
        "guest_password=<redacted>"
        if argument.startswith("guest_password=")
        else argument
        for argument in argv
    )


def _redacted(argv: list[str]) -> str:
    """Render an argv for a dry-run line with the guest password masked."""
    return " ".join(_shown(argv))


def _tart_names() -> tuple[str, ...]:
    """Return the guests Tart has registered, or none when Tart is unavailable."""
    if shutil.which("tart") is None:
        return ()
    completed = stream.run(
        ["tart", "list"],
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
        out=sys.stderr,
        err=sys.stderr,
    )
    if not completed.ok:
        return ()
    lines = completed.stdout.splitlines()[1:]
    return tuple(parts[1] for line in lines if len(parts := line.split()) > 1)
