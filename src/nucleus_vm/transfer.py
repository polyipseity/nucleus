"""``pack`` and ``unpack``: stripping and regenerating the portable wrappers.

Setup regenerates the UTM bundles and the start/stop scripts from the manifest,
so ``pack`` may strip them for transfer while the data, the type images, the
descriptors, and the Tart store stay payload. ``unpack`` is the reverse on the
target host: it re-renders every wrapper from the descriptors, then rebuilds the
bundles or domains the host owns.
"""

import filecmp
import json
import os
import platform
import shutil
import stat
import sys
from collections.abc import Mapping
from pathlib import Path

from nucleus.core import jsonio, process
from nucleus_vm import console, context, deletion, disk, files, manifest, scripts
from nucleus_vm.options import Options

"""Public API of this module."""
__all__ = ("pack", "unpack")

"""The Packer build directory a type may leave behind."""
_PACKER = "Packer"

"""The descriptor file name pattern, which each guest owns one of."""
_DESCRIPTOR_GLOB = "*.vm.json"

"""The ``uname -s`` word for a macOS host."""
_DARWIN = "Darwin"

"""The ``uname -s`` word for a NixOS host."""
_LINUX = "Linux"

"""The manifest type whose guests Tart manages without a UTM bundle."""
_MACOS_TYPE = "macOS"

"""The manifest type whose guests carry a system overlay and a userdata disk."""
_ANDROID_TYPE = "Android"

"""Where UTM keeps its own command line client."""
_UTMCTL = Path("/Applications/UTM.app/Contents/MacOS/utmctl")

"""Where the macOS config task writes one rendered plist per guest."""
_UTM_TEMPLATE_DIR = Path.home() / "Library" / "Application Support" / "nucleus" / "vms"

"""Where the NixOS module writes one domain XML per guest."""
_LIBVIRT_DIR = Path("/var/lib/nucleus/vms")

"""The suffix of the domain XML the NixOS module installs."""
_DOMAIN_SUFFIX = "-domain.xml"

"""How long ``_wait_registered`` polls before giving up, in seconds."""
_REGISTRATION_TIMEOUT = 120.0

"""The bundle-local directory UTM exposes to QEMUHelper."""
_BUNDLE_DATA = "Data"

"""The plist UTM imports a bundle from."""
_BUNDLE_CONFIG = "config.plist"

"""The bundle-local name of the disk a guest boots its system from."""
_BUNDLE_SYSTEM_DISK = "system disk.qcow2"

"""The bundle-local name of an Android guest's userdata disk."""
_BUNDLE_USERDATA_DISK = "user data.qcow2"

"""The bundle-local name of an Android guest's GSI disk."""
_BUNDLE_GSI_DISK = "GSI disk.qcow2"

"""The bundle-local hard link of the pristine base a macOS overlay backs onto."""
_BUNDLE_SYSTEM_BASE = "system base.qcow2"

"""The bundle-local NVRAM file name, which UTM generates on first import."""
_NVRAM = "efi_vars.fd"

"""The canonical NVRAM name, which sits in ``data/`` beside the other disks."""
_NVRAM_CANONICAL = "{id} (nvram).fd"


def pack(options: Options) -> int:
    """Strip trivially regenerable artifacts so the tree can be copied.

    The shell defaulted to a dry run and performed only with ``--force``, and it
    refused while any VM was running.
    """
    resolved = context.build(options)
    running = manifest.running_ids(resolved.host, platform=sys.platform)
    if running:
        console.error(f"cannot pack while a VM is running: {' '.join(running)} ")
    dry_run = options.dry_run or not options.force
    if dry_run:
        console.dry_run(
            "pack mode enabled — printing planned removals (pass --force to perform)"
        )
    for bundle in sorted(resolved.vm_dir.glob("*.utm")):
        if not bundle.is_dir():
            continue
        console.say(f"pack — removing regenerable UTM bundle: {bundle}")
        if not dry_run and not deletion.remove(bundle, recursive=True):
            console.error_line(f"failed to remove UTM bundle: {bundle}")
    _pack_scripts(resolved.scripts_dir, dry_run=dry_run)
    for type_dir in _directories(resolved.src_dir):
        transient = type_dir / _PACKER
        if transient.is_dir():
            console.say(f"pack — removing transient Packer directory: {transient}")
            if not dry_run and not deletion.remove(transient, recursive=True):
                console.error_line(f"failed to remove Packer directory: {transient}")
        for stale in _dot_directories(type_dir):
            console.say(f"pack — removing transient build directory: {stale}")
            if not dry_run and not deletion.remove(stale, recursive=True):
                console.error_line(f"failed to remove build directory: {stale}")
    console.say(
        "pack — summary: stripped regenerable wrappers; payload retained "
        "(src, data, descriptors, tart/, README)"
    )
    console.say(
        "pack — next: copy the packed tree to the target host, then run "
        "'nucleus-vm unpack' or 'nucleus-vm setup' there"
    )
    if dry_run:
        console.say("pack — dry-run: nothing was removed; pass --force to perform")
    console.done()
    return 0


def unpack(options: Options) -> int:
    """Regenerate the wrappers and the bundles a packed tree on this host needs.

    Every descriptor is read from the VM directory and its start and stop
    helpers are rewritten from the descriptor fields, enabled or not; the bundle
    or domain work that follows happens only for an enabled guest.
    """
    resolved = context.build(options)
    if options.dry_run:
        console.dry_run("unpack — previewing the planned regeneration")
    descriptors = _descriptors(resolved.vm_dir)
    if not descriptors:
        console.notice(
            f"unpack — no descriptors found in {resolved.vm_dir}; "
            "run 'nucleus-vm setup' to write them"
        )
        return 0
    system = platform.system()
    machine = platform.machine()
    for path, document in descriptors:
        _unpack_descriptor(
            resolved, options, path, document, system=system, machine=machine
        )
    scripts.write_pack_unpack(resolved.scripts_dir, dry_run=options.dry_run)
    console.say(
        f"unpack — summary: regenerated wrappers for {len(descriptors)} "
        f"descriptor(s) in {resolved.vm_dir}"
    )
    if options.dry_run:
        console.say("unpack — dry-run: nothing was regenerated")
    console.done()
    return 0


def _unpack_descriptor(
    resolved: context.Context,
    options: Options,
    path: Path,
    document: Mapping[str, jsonio.JSON],
    *,
    system: str,
    machine: str,
) -> None:
    """Re-render one descriptor's helpers, then its bundle or domain when enabled."""
    vm_id = _text(document, "id")
    if not vm_id:
        console.warn(f"unpack — descriptor without an id, skipping: {path}")
        return
    vm_type = _text(document, "type")
    vm = manifest.Vm(id=vm_id, type=vm_type, document=document)
    host_kind = scripts.host_kind(vm_type, system)
    render = scripts.start_documents(
        vm,
        resolved.vm_dir,
        resolved.templates_dir,
        resolved.repo_root,
        host_kind=host_kind,
        machine=machine,
        qemu_system=scripts.qemu_system(machine),
        softnet_expose="",
    ) + scripts.stop_documents(
        vm, resolved.vm_dir, resolved.templates_dir, host_kind=host_kind
    )
    for document_path, text, mode in render:
        files.write_if_changed(document_path, text, mode, dry_run=options.dry_run)
    if not vm.enabled:
        console.say(
            f"unpack — descriptor {vm_id!r} is disabled; scripts rendered, "
            "no bundle/domain"
        )
        return
    if system == _DARWIN:
        _unpack_utm(resolved, options, vm)
    elif system == _LINUX:
        _unpack_libvirt(resolved, options, vm)
    else:
        console.say(
            "unpack — Windows host: start/stop scripts re-rendered above; "
            f"no bundle/domain to regenerate for {vm_id!r}"
        )


def _unpack_utm(
    resolved: context.Context, options: Options, vm: manifest.Vm
) -> None:
    """Recreate one UTM bundle from the plist template and the canonical disks."""
    if vm.type == _MACOS_TYPE:
        console.say(
            f"unpack — macOS/tart guest {vm.id!r} is managed by Tart; "
            "nothing else to regenerate"
        )
        return
    bundle = resolved.vm_dir / f"{vm.id}.utm"
    template = _UTM_TEMPLATE_DIR / f"{vm.id}-config.plist"
    if not template.is_file():
        console.warn(
            f"unpack — UTM config template not found: {template} "
            "(apply the macOS config on this host first)"
        )
        return
    console.say(f"unpack — recreating UTM bundle from descriptor: {bundle}")
    if options.dry_run:
        console.dry_run(
            f"recreate UTM bundle {bundle} (cp plist template + link disks "
            "into Data/ + adopt NVRAM + open)"
        )
        return
    if bundle.exists():
        console.say(f"unpack — removing stale UTM bundle: {bundle}")
        if not deletion.remove(bundle, recursive=True):
            console.error_line(f"failed to remove stale UTM bundle: {bundle}")
            return
    data = bundle / _BUNDLE_DATA
    data.mkdir(parents=True, exist_ok=True)
    if vm.type == _ANDROID_TYPE:
        if not _link_android_disks(resolved, vm, data):
            return
    else:
        if not _ensure_data_disk(resolved, vm, bundle=bundle):
            return
        if not _hard_link(resolved.disk(vm.id), data / _BUNDLE_SYSTEM_DISK):
            return
    config = bundle / _BUNDLE_CONFIG
    shutil.copyfile(template, config)
    config.chmod(config.stat().st_mode | stat.S_IWUSR)
    _open_utm_bundle(bundle, vm.id)
    _adopt_nvram(
        data / _NVRAM, resolved.data_dir / _NVRAM_CANONICAL.format(id=vm.id)
    )


def _unpack_libvirt(
    resolved: context.Context, options: Options, vm: manifest.Vm
) -> None:
    """Define one guest from the domain XML the NixOS module installed."""
    domain = _LIBVIRT_DIR / f"{vm.id}{_DOMAIN_SUFFIX}"
    if not domain.is_file():
        console.warn(
            f"unpack — libvirt domain XML not found: {domain} "
            "(apply the NixOS config on this host first)"
        )
        return
    console.say(f"unpack — defining libvirt domain from descriptor: {vm.id}")
    if options.dry_run:
        console.dry_run(f"define libvirt domain from {domain}")
        return
    if vm.type == _ANDROID_TYPE:
        block = manifest.as_object(vm.document.get("Android"))
        if block is None:
            console.warn(
                f"unpack — descriptor {vm.id!r} declares no Android block; "
                "skipping domain"
            )
            return
        system_image = resolved.src_dir / vm.type / _text(block, "systemImage")
        userdata = resolved.data_dir / _text(block, "userdataImage")
        if not system_image.is_file() or not userdata.is_file():
            console.warn(
                f"unpack — Android images missing for {vm.id!r}: "
                f"{system_image}, {userdata}"
            )
            return
        gsi = resolved.src_dir / vm.type / _text(block, "gsiImage")
        if _text(block, "gsiUrl") and gsi.is_file():
            console.say(f"unpack — Android GSI present: {gsi}")
    elif not _ensure_data_disk(resolved, vm, bundle=None):
        return
    if not _virsh("define", str(domain)):
        console.warn(f"virsh define failed for {vm.id!r}; check libvirtd status")


def _descriptors(
    vm_dir: Path,
) -> tuple[tuple[Path, Mapping[str, jsonio.JSON]], ...]:
    """Return every descriptor ``vm_dir`` holds, in file name order.

    A file that does not hold a JSON object is reported and skipped, because a
    packed tree that lost one cannot say which guest it described.
    """
    found: list[tuple[Path, Mapping[str, jsonio.JSON]]] = []
    for path in sorted(vm_dir.glob(_DESCRIPTOR_GLOB)):
        if not path.is_file():
            continue
        try:
            document = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError) as error:
            console.warn(f"unpack — unreadable descriptor {path}: {error}")
            continue
        if not isinstance(document, Mapping):
            console.warn(
                f"unpack — descriptor is not a JSON object, skipping: {path}"
            )
            continue
        found.append((path, document))
    return tuple(found)


def _link_android_disks(
    resolved: context.Context, vm: manifest.Vm, data: Path
) -> bool:
    """Hard-link an Android guest's canonical disks into a fresh ``Data/``.

    A missing userdata disk or system overlay reports itself and skips the
    bundle, because ``unpack`` links what the packed tree carried; ``setup``
    recreates the overlay.
    """
    block = manifest.as_object(vm.document.get("Android"))
    if block is None:
        console.warn(
            f"unpack — descriptor {vm.id!r} declares no Android block; "
            "skipping bundle"
        )
        return False
    userdata = resolved.data_dir / _text(block, "userdataImage")
    if not userdata.is_file():
        console.warn(
            f"unpack — Android userdata missing: {userdata}; "
            f"skipping bundle for {vm.id!r}"
        )
        return False
    overlay = resolved.data_dir / f"{vm.id} (system).qcow2"
    if not overlay.is_file():
        console.warn(
            f"unpack — Android system overlay missing: {overlay}; "
            "run 'nucleus-vm setup' then retry"
        )
        return False
    links = (
        (overlay, data / _BUNDLE_SYSTEM_DISK),
        (userdata, data / _BUNDLE_USERDATA_DISK),
    )
    gsi = resolved.src_dir / vm.type / _text(block, "gsiImage")
    if _text(block, "gsiUrl") and gsi.is_file():
        links += ((gsi, data / _BUNDLE_GSI_DISK),)
    return all(_hard_link(source, target) for source, target in links)


def _ensure_data_disk(
    resolved: context.Context, vm: manifest.Vm, *, bundle: Path | None
) -> bool:
    """Keep a present data disk, or recreate an absent one from the system image.

    ``bundle`` is the UTM bundle whose ``Data/`` the overlay must back onto, so
    that QEMUHelper can open the backing inside its sandbox; ``None`` is a host
    that reads the pristine base directly.
    """
    system_image = resolved.system_image(vm.type)
    if not system_image.is_file():
        console.warn(
            f"unpack — system image missing: {system_image} "
            "(re-provision or copy it back)"
        )
        return False
    data_disk = resolved.disk(vm.id)
    resolved.data_dir.mkdir(parents=True, exist_ok=True)
    if data_disk.is_file():
        console.say(f"unpack — keeping existing data disk: {data_disk}")
        return True
    backing = system_image
    if bundle is not None:
        backing = bundle / _BUNDLE_DATA / _BUNDLE_SYSTEM_BASE
        if not _hard_link(system_image, backing):
            return False
    console.say(f"unpack — recreating absent data disk: {data_disk}")
    try:
        disk.create(data_disk, backing)
    except console.VmError:
        return False
    return True


def _hard_link(source: Path, target: Path) -> bool:
    """Replace ``target`` with a hard link to ``source``, as ``ln -f`` did."""
    target.unlink(missing_ok=True)
    try:
        os.link(source, target)
    except OSError as error:
        console.warn(f"unpack — failed to link {target} -> {source}: {error}")
        return False
    return True


def _open_utm_bundle(bundle: Path, vm_id: str) -> None:
    """Open ``bundle`` in UTM unless UTM already lists the guest."""
    if vm_id in _registered_names():
        console.say(f"UTM VM already registered: {vm_id}")
        return
    console.say(f"opening UTM bundle in place: {bundle}")
    if not _open_bundle(bundle):
        console.warn(
            f"opening {bundle} failed; ensure UTM can access the managed VM "
            "directory and retry"
        )
        return
    if not _wait_registered(vm_id):
        console.warn(
            f"UTM did not register VM {vm_id!r} within timeout; "
            "open UTM and retry vm-unpack"
        )
        return
    console.say(f"UTM VM opened and registered: {vm_id}")


def _adopt_nvram(bundle_nvram: Path, canonical: Path) -> None:
    """Adopt UTM's generated firmware variables into ``data/`` and re-link them.

    UEFI variables are per-guest writable state, so the canonical copy lives in
    ``data/`` next to every other writable disk and the bundle links to it.
    """
    if not bundle_nvram.is_file():
        return
    canonical.parent.mkdir(parents=True, exist_ok=True)
    if not canonical.is_file() or not filecmp.cmp(
        bundle_nvram, canonical, shallow=False
    ):
        shutil.copyfile(bundle_nvram, canonical)
        console.say(f"adopted UTM NVRAM vars into data/: {canonical}")
    else:
        console.say(f"NVRAM vars already canonical: {canonical}")
    if _hard_link(canonical, bundle_nvram):
        console.say(f"linked NVRAM vars into UTM bundle: {bundle_nvram}")


def _registered_names() -> tuple[str, ...]:
    """Return the guest names UTM currently knows about."""
    try:
        listed = process.run((str(_UTMCTL), "list")).stdout
    except process.CommandFailed:
        return ()
    names: list[str] = []
    for line in listed.splitlines()[1:]:
        fields = line.split()
        if fields:
            names.append(fields[0])
    return tuple(names)


def _open_bundle(bundle: Path) -> bool:
    """Ask UTM to adopt ``bundle``, reporting whether the request was sent."""
    try:
        process.run(("open", str(bundle)))
    except process.CommandFailed:
        return False
    return True


def _wait_registered(name: str) -> bool:
    """Poll until UTM lists ``name``, within the timeout the shell used."""
    deadline = _REGISTRATION_TIMEOUT
    while deadline > 0:
        if name in _registered_names():
            return True
        process.run(("/bin/sleep", "1"), check=False)
        deadline -= 1
    return False


def _virsh(*arguments: str) -> bool:
    """Run one ``virsh`` command, reporting whether it succeeded."""
    try:
        process.run(("virsh", *arguments))
    except process.CommandFailed:
        return False
    return True


def _text(document: Mapping[str, jsonio.JSON], key: str) -> str:
    """Return ``document[key]`` when it is a string, as ``jq -r`` printed it."""
    value = document.get(key)
    return value if isinstance(value, str) else ""


def _pack_scripts(scripts: Path, *, dry_run: bool) -> None:
    """Strip every generated start/stop script in ``scripts``."""
    if not scripts.is_dir():
        return
    for pattern in ("start-*.sh", "start-*.ps1", "stop-*.sh", "stop-*.ps1"):
        for script in sorted(scripts.glob(pattern)):
            if not script.is_file():
                continue
            console.say(f"pack — removing regenerable start/stop script: {script}")
            if not dry_run and not deletion.remove(script):
                console.error_line(f"failed to remove start/stop script: {script}")


def _directories(root: Path) -> tuple[Path, ...]:
    """Return the sorted immediate directories of ``root``."""
    if not root.is_dir():
        return ()
    return tuple(sorted(entry for entry in root.iterdir() if entry.is_dir()))


def _dot_directories(root: Path) -> tuple[Path, ...]:
    """Return the sorted dot-prefixed directories of ``root``, as ``.[!.]*`` did."""
    if not root.is_dir():
        return ()
    return tuple(
        sorted(
            entry
            for entry in root.iterdir()
            if entry.name.startswith(".")
            and not entry.name.startswith("..")
            and entry.is_dir()
        )
    )
