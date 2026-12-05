"""``pack`` and ``unpack``: stripping and regenerating the portable wrappers.

Setup regenerates the UTM bundles and the start/stop scripts from the manifest,
so ``pack`` may strip them for transfer while the data, the type images, the
descriptors, and the Tart store stay payload. ``unpack`` is the reverse on the
target host; it is not yet ported in this slice.
"""

import sys
from pathlib import Path

from nucleus_vm import console, context, deletion, manifest
from nucleus_vm.options import Options

"""Public API of this module."""
__all__ = ("pack", "unpack")

"""The Packer build directory a type may leave behind."""
_PACKER = "Packer"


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
    """Regenerate per-platform artifacts from the descriptors.

    Raises:
        VmError: Always in this slice; the renderers are not ported yet.
    """
    raise console.VmError("unpack is not ported yet")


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
