"""Removing stale Nix build result symlinks and leftover VM build directories."""

import os
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, stream
from nucleus.core.command import command_argv
from nucleus_gc import console, context, deletion

"""Public API of this module."""
__all__ = ("nix_build_symlinks", "vm_artifacts")

"""The repo-root directories the result scan prunes."""
_PRUNED = frozenset({".git", ".direnv", "vendor"})

"""The exact name a Nix build result symlink carries."""
_RESULT = "result"

"""The prefix ``nix build -o`` and the generators put on a result symlink."""
_RESULT_PREFIX = "result-"

"""How the dry-run explains where a result symlink came from."""
_ORIGIN = (
    "  how it was created: 'nix build' or 'nix build -o result' at the repo root. "
    "Run 'nucleus gc cleanup-nix' or 'rm {path}' to remove."
)


def nix_build_symlinks(root: Path, *, dry_run: bool) -> None:
    """Remove every ``result``/``result-*`` symlink under ``root``.

    Real files and directories keep their names: they cannot be build artifacts,
    so each one is reported and left alone.
    """
    found = False
    for candidate in _result_candidates(root):
        if not candidate.is_symlink():
            console.warn(
                f"found non-symlink at {candidate} — skipping, not a Nix build artifact"
            )
            continue
        found = True
        target = os.readlink(candidate)
        if dry_run:
            console.dry_run(
                f"would remove stale Nix build symlink: {candidate} -> {target}"
            )
            console.dry_run(_ORIGIN.format(path=candidate))
            continue
        if not deletion.remove(candidate):
            console.error(f"failed to remove stale Nix build symlink: {candidate}")
        console.say(f"removed stale Nix build symlink: {candidate} -> {target}")
    if dry_run and not found:
        console.say("no stale Nix build artifacts found.")


def vm_artifacts(root: Path, *, dry_run: bool, data: bool) -> int:
    """Remove VM build leftovers and delegate the rest to ``nucleus vm gc``.

    Returns the delegated command's status; every earlier refusal is reported and
    fails the step, so a manifest that cannot be read never deletes anything.
    """
    vm_dir = Path.home() / "virtual machines"
    src_dir = vm_dir / "src"
    manifest = root / "src" / "nucleus_vm" / "manifests" / "VMs.json"
    if not vm_dir.is_dir():
        return 0
    if not src_dir.is_dir():
        return 0
    if not manifest.is_file():
        console.error_line(f"manifest '{manifest}' not found, skipping VM artifact gc")
        return 1
    if _vm_count(manifest) == 0:
        return 0
    types = tuple(entry for entry in src_dir.iterdir() if entry.is_dir())
    for type_dir in types:
        packer = type_dir / "Packer"
        if not packer.is_dir():
            continue
        label = f"{type_dir.name}/Packer"
        if dry_run:
            console.dry_run(f"would remove temporary VM Packer directory '{label}'")
        elif deletion.remove(packer, recursive=True):
            console.say(f"removed temporary VM Packer directory '{label}'")
        else:
            console.warn(f"failed to remove temporary VM Packer directory '{packer}'")
    for type_dir in types:
        for stale in type_dir.iterdir():
            if not stale.is_dir() or not _packer_temp_name(stale.name):
                continue
            label = f"{type_dir.name}/{stale.name}"
            if dry_run:
                console.dry_run(
                    f"would remove stale Packer temporary build directory: {label}"
                )
                continue
            console.warn(f"removing stale Packer temporary build directory: {label}")
            if not deletion.remove(stale, recursive=True):
                console.error(
                    f"failed to remove stale Packer temporary build directory: {label}"
                )
    arguments = ["gc"]
    if dry_run:
        arguments.append("--dry-run")
    if data:
        arguments.append("--gc-data")
    return context.child(
        command_argv(root / "src", "vm", *arguments),
        display=stream.Display.LIVE,
        label="",
        check=False,
    ).returncode


def _result_candidates(root: Path) -> Iterator[Path]:
    """Yield every ``result``-named entry under ``root``, in name order.

    WHY the sort: ``os.walk`` yields directory order, which differs between
    filesystems, so an unsorted scan printed the same tree in a different order on
    each host. Sorting the entries, and the directories it descends into, keeps one
    report per tree.

    WHY the prune is top-level only: only the three literal repo-root paths are
    pruned, so a nested ``.git`` or ``vendor`` stays in scope.
    """
    for directory, children, files in os.walk(root):
        if Path(directory) == root:
            children[:] = [name for name in children if name not in _PRUNED]
        children.sort()
        for name in (*children, *sorted(files)):
            if name == _RESULT or name.startswith(_RESULT_PREFIX):
                yield Path(directory) / name


def _vm_count(manifest: Path) -> int:
    """Return how many entries the VM manifest declares.

    Returns zero only for an empty ``VMs`` array; a document without one is
    refused rather than read as an empty keep-set that would delete every VM.
    """
    document = jsonio.read(manifest)
    if not isinstance(document, Mapping):
        console.error(f"{manifest}: the VM manifest is not a JSON object")
    # WHY the cast: the recursive `JSON` alias loses its type arguments here.
    entries = cast("Mapping[str, jsonio.JSON]", document).get("VMs")
    if not isinstance(entries, list):
        console.error(f"{manifest}: the VM manifest has no 'VMs' array")
    return len(entries)


def _packer_temp_name(name: str) -> bool:
    """Return whether ``name`` matches the ``.??*`` Packer temp glob."""
    return name.startswith(".") and len(name) >= 3
