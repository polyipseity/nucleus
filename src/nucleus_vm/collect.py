"""``gc``: removing artifacts no manifest entry still references.

The default keep-set is every manifest id, so only names absent from
``VMs.json`` are cleared; ``--gc-disabled`` narrows it to the enabled,
host-matched entries. Every removal goes through :mod:`nucleus_vm.deletion`, so
a mistaken GC stays recoverable, and a dry run removes nothing.
"""

import sys
from collections.abc import Sequence
from pathlib import Path

from nucleus.core import stream
from nucleus.core.identity import VM
from nucleus_vm import console, context, deletion, manifest, tools
from nucleus_vm.options import Options

"""Public API of this module."""
__all__ = ("run",)

"""The marker suffix a type image's config fingerprint carries."""
_TYPE_MARKER = "system image.vm-type-config-sha256"

"""The marker suffix a provisioned data disk's fingerprint carries."""
_PROVISION_MARKER = ".vm-provision-sha256"

"""Where UTM installs itself, the guard checked before scanning bundles."""
_UTM_APP = Path("/Applications/UTM.app")

"""The label every VM child line carries."""
_LABEL = VM.name


def run(options: Options) -> int:
    """Remove every VM artifact the expected set no longer names."""
    resolved = context.build(options)
    expected = _expected(resolved, narrow=options.gc_disabled)
    if options.gc_disabled:
        console.say("GC — including disabled VM entries, --gc-disabled...")
    console.say("GC — scanning for non-provisioned VM artifacts...")
    if options.dry_run:
        console.dry_run("GC mode enabled — inspecting artifacts...")
    if sys.platform == "darwin":
        _tart_vms(resolved, expected, dry_run=options.dry_run)
        _utm_bundles(resolved, expected, dry_run=options.dry_run)
    elif sys.platform == "linux" and Path("/etc/NIXOS").is_file():
        _libvirt_vms(expected, dry_run=options.dry_run)
    _orphan_disks(resolved, expected, dry_run=options.dry_run, data=options.gc_data)
    _orphan_markers(resolved, expected, dry_run=options.dry_run, data=options.gc_data)
    _orphan_descriptors(resolved, expected, dry_run=options.dry_run)
    console.say("GC — done")
    console.done()
    return 0


def _expected(resolved: context.Context, *, narrow: bool) -> tuple[str, ...]:
    """Return the ids GC preserves: every manifest id, or this host's enabled ones."""
    if not narrow:
        return tuple(vm.id for vm in resolved.vms)
    if not resolved.host:
        return ()
    return tuple(vm.id for vm in manifest.host_enabled(resolved.vms, resolved.host))


def _tart_vms(
    resolved: context.Context, expected: Sequence[str], *, dry_run: bool
) -> None:
    """Delete every Tart store entry the expected set does not name."""
    if not tools.which("tart"):
        return
    completed = stream.run(
        ("tart", "list"),
        display=stream.Display.HIDDEN,
        reason=stream.HiddenReason.PROTOCOL,
        label=_LABEL,
        check=False,
    )
    for name in _tart_names(completed.stdout):
        if name in expected:
            continue
        console.say(f"GC — removing non-provisioned Tart VM: {name}")
        if dry_run:
            continue
        deleted = stream.run(
            ("tart", "delete", name),
            display=stream.Display.LIVE,
            label=_LABEL,
            check=False,
        )
        if not deleted.ok:
            console.error_line(f"tart delete {name} exited {deleted.returncode}")


def _utm_bundles(
    resolved: context.Context, expected: Sequence[str], *, dry_run: bool
) -> None:
    """Delete every UTM bundle the expected set does not name."""
    if not _UTM_APP.is_dir():
        return
    for bundle in sorted(resolved.vm_dir.glob("*.utm")):
        if not bundle.is_dir():
            continue
        name = bundle.name.removesuffix(".utm")
        if name in expected:
            continue
        console.say(f"GC — removing non-provisioned UTM bundle: {bundle}")
        if dry_run:
            continue
        if not deletion.remove(bundle, recursive=True):
            console.error_line(f"failed to remove non-provisioned UTM bundle: {bundle}")


def _libvirt_vms(expected: Sequence[str], *, dry_run: bool) -> None:
    """Undefine every libvirt domain the expected set does not name."""
    if not tools.which("virsh"):
        return
    completed = stream.run(
        ("virsh", "list", "--all", "--name"),
        display=stream.Display.HIDDEN,
        reason=stream.HiddenReason.PROTOCOL,
        label=_LABEL,
        check=False,
    )
    for name in (line for line in completed.stdout.splitlines() if line):
        if name in expected:
            continue
        console.say(f"GC — removing non-provisioned libvirt domain: {name}")
        if dry_run:
            continue
        # WHY: a domain may have vanished between the listing and the undefine,
        # which is then a no-op.
        stream.run(
            ("virsh", "undefine", name),
            display=stream.Display.LIVE,
            label=_LABEL,
            check=False,
        )


def _orphan_disks(
    resolved: context.Context,
    expected: Sequence[str],
    *,
    dry_run: bool,
    data: bool,
) -> None:
    """Remove type disks no expected VM of that type still references."""
    for type_dir in _directories(resolved.src_dir):
        keep = _src_keep_set(resolved, type_dir.name, expected)
        for image in _images(type_dir):
            if image.name in keep:
                continue
            _remove_disk(image, dry_run=dry_run)
    if not data:
        return
    keep_data = _data_keep_set(resolved, expected)
    for image in _images(resolved.data_dir):
        if image.name in keep_data:
            continue
        _remove_disk(image, dry_run=dry_run)


def _orphan_markers(
    resolved: context.Context,
    expected: Sequence[str],
    *,
    dry_run: bool,
    data: bool,
) -> None:
    """Remove type markers whose type is unprovisioned and data markers whose disk is gone."""
    for type_dir in _directories(resolved.src_dir):
        marker = type_dir / _TYPE_MARKER
        if not marker.is_file():
            continue
        if _type_expected(resolved, type_dir.name, expected):
            continue
        console.say(f"GC — removing orphaned guest marker: {marker}")
        if not dry_run and not deletion.remove(marker):
            console.error_line(f"failed to remove orphaned guest marker: {marker}")
    if not data:
        return
    for marker_path in sorted(resolved.data_dir.glob(f"*{_PROVISION_MARKER}")):
        base = marker_path.with_name(marker_path.name.removesuffix(_PROVISION_MARKER))
        if base.is_file():
            continue
        console.say(f"GC — removing orphaned guest marker: {marker_path}")
        if not dry_run and not deletion.remove(marker_path):
            console.error_line(f"failed to remove orphaned guest marker: {marker_path}")


def _orphan_descriptors(
    resolved: context.Context, expected: Sequence[str], *, dry_run: bool
) -> None:
    """Remove descriptors whose guest the expected set does not name."""
    for descriptor in sorted(resolved.vm_dir.glob("*.vm.json")):
        if not descriptor.is_file():
            continue
        name = descriptor.name.removesuffix(".vm.json")
        if name in expected:
            continue
        console.say(f"GC — removing orphaned VM descriptor: {descriptor}")
        if not dry_run and not deletion.remove(descriptor):
            console.error_line(f"failed to remove orphaned VM descriptor: {descriptor}")


def _src_keep_set(
    resolved: context.Context, vm_type: str, expected: Sequence[str]
) -> frozenset[str]:
    """Return the type-disk basenames an expected VM of ``vm_type`` references."""
    keep: set[str] = set()
    for vm in resolved.vms:
        if vm.type != vm_type or vm.id not in expected:
            continue
        keep.add("system image.qcow2")
        block = vm.block
        if block is None:
            continue
        system = block.get("systemImage")
        if isinstance(system, str):
            keep.add(system)
        gsi = block.get("gsiImage")
        if isinstance(gsi, str) and block.get("gsiUrl") is not None:
            keep.add(gsi)
    return frozenset(keep)


def _data_keep_set(
    resolved: context.Context, expected: Sequence[str]
) -> frozenset[str]:
    """Return the writable-disk basenames an expected VM references."""
    keep = set()
    for vm in resolved.vms:
        if vm.id not in expected:
            continue
        keep.add(f"{vm.id}.qcow2")
        block = vm.block
        if block is None:
            continue
        userdata = block.get("userdataImage")
        if isinstance(userdata, str):
            keep.add(userdata)
    return frozenset(keep)


def _type_expected(
    resolved: context.Context, vm_type: str, expected: Sequence[str]
) -> bool:
    """Return whether an expected VM of ``vm_type`` exists."""
    return any(vm.type == vm_type and vm.id in expected for vm in resolved.vms)


def _directories(root: Path) -> tuple[Path, ...]:
    """Return the sorted immediate directories of ``root``."""
    if not root.is_dir():
        return ()
    return tuple(sorted(entry for entry in root.iterdir() if entry.is_dir()))


def _images(root: Path) -> tuple[Path, ...]:
    """Return the sorted ``*.qcow2`` files directly under ``root``."""
    if not root.is_dir():
        return ()
    return tuple(sorted(root.glob("*.qcow2")))


def _remove_disk(path: Path, *, dry_run: bool) -> None:
    """Report and remove one non-provisioned disk image."""
    console.say(f"GC — removing non-provisioned disk image: {path}")
    if not dry_run and not deletion.remove(path):
        console.error_line(f"failed to remove non-provisioned disk image: {path}")


def _tart_names(text: str) -> tuple[str, ...]:
    """Return the second column of every ``tart list`` row, header excluded."""
    names: list[str] = []
    for line in text.splitlines()[1:]:
        columns = line.split()
        if len(columns) >= 2:
            names.append(columns[1])
    return tuple(names)
