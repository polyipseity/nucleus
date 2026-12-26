"""Converge a set of managed symlinks onto their resolved sources.

Every ``Sync-*`` script that deploys links answers three questions the same way:
does the link already point at the right place, is the thing in the way ours to
replace, and what does the caller hear when it is not. This module holds that
answer once, so each script supplies a declaration instead of a loop.

A real file or directory at the destination is never overwritten. It is the one
case where converging would destroy something the user made, so it is reported
and left alone.
"""

import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import output, stream, user_overlay
from nucleus.core.output import Level
from nucleus_windows import small

"""Public API of this module."""
__all__ = ("Link", "LinkError", "converge_links", "direct")


class LinkError(RuntimeError):
    """A managed link could not be converged."""


@dataclass(frozen=True, slots=True)
class Link:
    """One destination and the source it should point at."""

    destination: Path
    """Where the link lives."""

    config: str
    """The per-user config directory the source is resolved from."""

    entry: str
    """The source inside that directory.

    An entry is always relative to the overlay, so a link to an absolute path
    uses :func:`direct` and leaves both fields empty.
    """

    source: Path | None = None
    """An absolute source, which bypasses the overlay resolver."""


def direct(destination: Path, source: Path) -> Link:
    """Return a link whose source is a literal path rather than an overlay entry."""
    return Link(destination=destination, config="", entry="", source=source)


def converge_links(
    links: Sequence[Link],
    *,
    user: str,
    repo_root: Path,
    label: str,
    enabled: bool,
    protect: bool = True,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> tuple[Path, ...]:
    """Converge ``links``, returning the destinations that changed.

    ``protect`` applies the delete-protection ACL to every link this call
    creates, which is what keeps a later delete from silently removing one.

    Raises:
        LinkError: When a source cannot be resolved, or when something that is
            not a managed symlink occupies a destination.
    """
    changed: list[Path] = []
    for link in links:
        if not enabled:
            if _unlink_managed(link.destination, label, report=report, stage=stage):
                changed.append(link.destination)
            continue
        source = _source(link, user, repo_root)
        if link.destination.is_symlink():
            if link.destination.resolve() == source:
                continue
            small.remove_delete_protection(
                label, link.destination, report=report, stage=stage
            )
            link.destination.unlink()
        elif link.destination.exists():
            raise LinkError(
                f"{link.destination} is not a managed symlink — merge any wanted "
                f"content into {source}, remove it, then re-run apply"
            )
        link.destination.parent.mkdir(parents=True, exist_ok=True)
        link.destination.symlink_to(source)
        if protect:
            small.set_delete_protection(
                label, link.destination, report=report, stage=stage
            )
        _report(label, None, f"linked {link.destination} -> {source}")
        changed.append(link.destination)
    return tuple(changed)


def _source(link: Link, user: str, repo_root: Path) -> Path:
    """Return the resolved source for ``link``.

    Raises:
        LinkError: When the overlay entry is missing, so a link is never created
            to a path that does not exist.
    """
    if link.source is not None:
        if not link.source.exists():
            raise LinkError(f"{link.destination}: {link.source} does not exist")
        return link.source.resolve()
    try:
        source = user_overlay.resolve_user_config_file(
            user, link.config, link.entry, repo_root
        )
    except user_overlay.ConfigResolveError as error:
        raise LinkError(f"{link.config}/{link.entry}: {error}") from error
    if not source.exists():
        raise LinkError(f"{link.config}/{link.entry}: {source} does not exist")
    return source.resolve()


def _unlink_managed(
    destination: Path,
    label: str,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> bool:
    """Remove ``destination`` when it is a managed symlink, and nothing else."""
    if not destination.is_symlink():
        return False
    small.remove_delete_protection(label, destination, report=report, stage=stage)
    destination.unlink()
    _report(label, None, f"removed managed link: {destination}")
    return True


def _report(command: str, level: Level | None, message: str) -> None:
    """Write one console line for ``message``."""
    output.emit(
        command,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )


def from_overlay(
    destinations: Mapping[Path, tuple[str, str]],
) -> tuple[Link, ...]:
    """Return links built from a ``destination`` to ``(config, entry)`` mapping."""
    return tuple(
        Link(destination=destination, config=config, entry=entry)
        for destination, (config, entry) in destinations.items()
    )
