"""The per-user symlink manifest, and the stale links it remembers.

The step converges each user's declared ``symlinks`` entries, then writes the
set of link paths it made into ``symlinks.json`` beside the USER root. The
manifest is what makes the next apply able to clean up a link the registry has
since dropped: without it, a stale link is indistinguishable from a path the user
made.

Removal is driven by the manifest rather than by scanning, so only a link this
step recorded is ever taken away.
"""

import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, output, stream
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level
from nucleus_windows import small

"""Public API of this module."""
__all__ = ("Entry", "SymlinkManifestError", "converge")

"""The command every reported line carries."""
_LABEL = "symlink-manifest"

"""The manifest's name, beside the USER root the activation creates."""
_MANIFEST = "symlinks.json"

"""The host key the Windows target is read from."""
_WINDOWS = "Windows"


class SymlinkManifestError(RuntimeError):
    """A declared link could not be created, so the apply step stops."""


@dataclass(frozen=True, slots=True)
class Entry:
    """One declared link: where it lives and what it points at."""

    link: Path
    """The absolute path the link occupies."""

    target: Path
    """The absolute path the link points at."""

    create_target_directory: bool = False
    """Whether the target's directory is created before the link is made."""


@dataclass(frozen=True, slots=True)
class _Effects:
    """Every side effect the convergence needs, named once."""

    exists: Callable[[Path], bool]
    """Answer whether a path exists."""

    link: Callable[[Path, Path], None]
    """Create the symlink at the first path pointing at the second."""

    remove: Callable[[Path], None]
    """Remove the path."""

    remove_protection: Callable[[str, Path], None]
    """Clear the delete protection before a managed link is replaced."""

    set_protection: Callable[[str, Path], None]
    """Apply the delete protection after a managed link is created."""

    target: Callable[[Path], Path | None]
    """Answer the path a symlink points at, or ``None`` for anything else."""


def converge(
    home: Path,
    user_root: Path,
    declared: Sequence[Entry],
    *,
    enabled: bool,
    effects: _Effects | None = None,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Converge ``declared`` for one user and record the links in ``user_root``.

    ``user_root`` is where the manifest lives, ``AppData\\Local\\nucleus`` below
    the profile.

    ``enabled`` false removes every link the manifest records and the manifest
    itself, leaving an unmanaged path alone.

    Raises:
        SymlinkManifestError: When a link cannot be created, because a missing
            link would silently leave the projection incomplete.
    """
    applied = (
        _default_effects(report=report, stage=stage) if effects is None else effects
    )
    manifest = user_root / _MANIFEST
    previous = _read_manifest(manifest)
    for path in previous:
        if applied.target(path) is not None:
            applied.remove_protection(_LABEL, path)
    if not enabled:
        for path in previous:
            if applied.target(path) is not None:
                applied.remove(path)
        if applied.exists(manifest):
            applied.remove(manifest)
        return

    user_root.mkdir(parents=True, exist_ok=True)
    desired = tuple(entry.link for entry in declared)
    for stale in previous:
        if stale in desired:
            continue
        if applied.target(stale) is not None:
            applied.remove(stale)
    for entry in declared:
        _converge_entry(entry, applied)
    _write_manifest(manifest, desired)


def _converge_entry(entry: Entry, effects: _Effects) -> None:
    """Create or replace one link, leaving an unmanaged path in place.

    Raises:
        SymlinkManifestError: When the link cannot be created.
    """
    entry.link.parent.mkdir(parents=True, exist_ok=True)
    if entry.create_target_directory:
        entry.target.mkdir(parents=True, exist_ok=True)
    if effects.exists(entry.link):
        current = effects.target(entry.link)
        if current is None:
            _report(
                Level.WARNING,
                f"keeping unmanaged path {entry.link} because it is not a symlink",
            )
            return
        if current == entry.target:
            effects.set_protection(_LABEL, entry.link)
            return
        effects.remove(entry.link)
    try:
        effects.link(entry.link, entry.target)
    except OSError as error:
        raise SymlinkManifestError(
            f"failed to create symlink {entry.link} -> {entry.target}: {error}"
        ) from error
    effects.set_protection(_LABEL, entry.link)


def _read_manifest(path: Path) -> tuple[Path, ...]:
    """Return the link paths the manifest records, or none when it is unreadable.

    An unreadable manifest is reported and treated as empty, so apply rebuilds
    it rather than failing.
    """
    if not path.is_file():
        return ()
    try:
        loaded = jsonio.read(path)
    except ValueError:
        _report(Level.WARNING, f"manifest at {path} was unreadable and will be rebuilt")
        return ()
    if not isinstance(loaded, list):
        _report(Level.WARNING, f"manifest at {path} was unreadable and will be rebuilt")
        return ()
    return tuple(
        Path(item) for item in loaded if isinstance(item, str) and item.strip()
    )


def _write_manifest(path: Path, links: Sequence[Path]) -> None:
    """Write ``links`` to ``path`` as the record the next apply reads back."""
    jsonio.write_atomic(path, [str(link) for link in links])


def entries(records: Sequence[Mapping[str, JSON]], home: Path) -> tuple[Entry, ...]:
    """Return the declared links of one user record.

    An entry with no ``path``, no ``targets``, or no Windows target is skipped:
    the registry carries one record for every host, and only the Windows target
    applies here.
    """
    declared: list[Entry] = []
    raw = records
    for record in raw:
        path = record.get("path")
        targets = record.get("targets")
        if not isinstance(path, str) or not path.strip():
            continue
        if not isinstance(targets, Mapping):
            continue
        windows = cast("Mapping[str, JSON]", targets).get(_WINDOWS)
        if not isinstance(windows, str) or not windows.strip():
            continue
        declared.append(
            Entry(
                link=_resolve(home, path),
                target=_resolve(home, windows),
                create_target_directory=record.get("createTargetDirectory") is True,
            )
        )
    return tuple(declared)


def _resolve(home: Path, value: str) -> Path:
    """Return ``value`` as an absolute path, relative to ``home`` when it is not.

    ``~`` alone names the profile, and ``~/`` names a path below it.
    """
    if value == "~":
        return home
    if value.startswith("~/"):
        return home / value[2:]
    path = Path(value)
    return path if path.is_absolute() else home / path


def _default_effects(
    *, report: stream.Report | None = None, stage: str = "rebuild"
) -> _Effects:
    """Return the effects bound to the real filesystem and the delete-protection pair."""
    return _Effects(
        exists=lambda path: path.exists() or path.is_symlink(),
        link=lambda target, source: target.symlink_to(source),
        remove=_remove,
        remove_protection=lambda *args, **kwargs: small.remove_delete_protection(
            *args, **kwargs, report=report, stage=stage
        ),
        set_protection=lambda *args, **kwargs: small.set_delete_protection(
            *args, **kwargs, report=report, stage=stage
        ),
        target=lambda path: path.resolve() if path.is_symlink() else None,
    )


def _remove(path: Path) -> None:
    """Remove ``path``, which a link always is here."""
    path.unlink()


def _report(level: Level | None, message: str) -> None:
    """Write one console line for ``message``."""
    output.emit(
        _LABEL,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
