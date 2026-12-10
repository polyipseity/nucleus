"""``symlinks``: the activation-side symlink bookkeeping verbs.

``ensure-link-parents`` creates the directories a declared link needs before
anything links into them, and ``write-method1-manifest`` publishes the plain file
check step 13 reads back. ``finalize`` and ``provision`` are the two passes
around ``linkGeneration`` for the deployed manifest, ``manage`` applies the
out-of-store rows, ``ensure`` points one link at an absolute source, and
``seed-writable`` points a method-1 link at the live checkout. The JSON every
verb takes is parsed here, so no call site passes ``jq`` any more.
"""

import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from nucleus.core import fs, jsonio, output
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level
from nucleus.core.symlinks import (
    ManageAction,
    ManagedPath,
    ManagedSymlinkError,
    Method1ManifestError,
    SymlinkFlagError,
    ensure_link_parents,
    ensure_symlink,
    finalize_managed_links,
    manage_paths,
    protect_symlink,
    seed_writable_symlink,
    unprotect_links,
    unprotect_symlink,
    write_method1_manifest,
)
from nucleus_utils import usage
from nucleus_utils.console import error

"""Public API of this module."""
__all__ = ("run",)

"""The label the manifest refusal keeps from the script this verb replaced."""
_MANIFEST_LABEL = "method1-manifest"


def run(args: tuple[str, ...]) -> int:
    """Dispatch one symlinks verb and return its exit code."""
    if not args or args[0] in ("-h", "--help"):
        sys.stdout.write(usage.SYMLINKS)
        return 0
    verb = args[0]
    rest = args[1:]
    if verb == "ensure":
        return _ensure(rest)
    if verb == "ensure-link-parents":
        return _ensure_link_parents(rest)
    if verb == "finalize":
        return _finalize(rest)
    if verb == "manage":
        return _manage(rest)
    if verb == "protect":
        return _flag(rest, protect=True)
    if verb == "provision":
        return _provision(rest)
    if verb == "seed-writable":
        return _seed_writable(rest)
    if verb == "unprotect":
        return _flag(rest, protect=False)
    if verb == "write-method1-manifest":
        return _write_method1_manifest(rest)
    error(f"unknown verb: {verb}")
    sys.stderr.write(usage.SYMLINKS)
    return 1


def _ensure(args: tuple[str, ...]) -> int:
    """Point one link at an absolute source and protect it on Darwin."""
    if len(args) != 3:
        sys.stderr.write(usage.SYMLINKS)
        return 1
    context, source, link = args
    try:
        ensure_symlink(context, Path(source), Path(link))
    except (ManagedSymlinkError, SymlinkFlagError) as cause:
        error(str(cause))
        return 1
    return 0


def _ensure_link_parents(args: tuple[str, ...]) -> int:
    """Create the manifest directory and each link's parent directory."""
    if len(args) != 2:
        sys.stderr.write(usage.SYMLINKS)
        return 1
    links = _paths(args[1], source="ensure-link-parents")
    if links is None:
        return 1
    ensure_link_parents(Path(args[0]), links)
    return 0


def _finalize(args: tuple[str, ...]) -> int:
    """Protect every declared link, then publish the deployed manifest."""
    if len(args) != 3:
        sys.stderr.write(usage.SYMLINKS)
        return 1
    links = _paths(args[1], source="finalize")
    if links is None:
        return 1
    try:
        finalize_managed_links(Path(args[0]), links, args[2])
    except (ManagedSymlinkError, SymlinkFlagError) as cause:
        error(str(cause))
        return 1
    return 0


def _manage(args: tuple[str, ...]) -> int:
    """Apply one protect, unprotect, or verify pass to the manifest rows."""
    if len(args) != 3:
        sys.stderr.write(usage.SYMLINKS)
        return 1
    action_text, context, document = args
    try:
        action = ManageAction(action_text)
    except ValueError:
        error(f"unknown action '{action_text}'; expected protect, unprotect or verify")
        return 1
    rows = _rows(document, source="manage")
    if rows is None:
        return 1
    try:
        manage_paths(action, context, rows)
    except (ManagedSymlinkError, SymlinkFlagError) as cause:
        error(str(cause))
        return 1
    return 0


def _flag(args: tuple[str, ...], *, protect: bool) -> int:
    """Apply or clear the Darwin immutable flag on one managed link."""
    if len(args) != 2:
        sys.stderr.write(usage.SYMLINKS)
        return 1
    context, path = args
    try:
        if protect:
            protect_symlink(context, Path(path))
        else:
            unprotect_symlink(context, Path(path))
    except SymlinkFlagError as cause:
        error(str(cause))
        return 1
    return 0


def _provision(args: tuple[str, ...]) -> int:
    """Clear the flag from the links this generation and the last manifest name."""
    if len(args) not in (1, 2):
        sys.stderr.write(usage.SYMLINKS)
        return 1
    manifest = Path(args[0])
    links: list[str] = []
    if len(args) == 2:
        declared = _paths(args[1], source="provision")
        if declared is None:
            return 1
        links.extend(declared)
    if manifest.is_file():
        try:
            document = fs.read_text(manifest)
        except OSError as cause:
            error(f"could not read {manifest}: {cause}")
            return 1
        published = _paths(document, source=str(manifest))
        if published is None:
            return 1
        links.extend(published)
    try:
        unprotect_links(tuple(links))
    except SymlinkFlagError as cause:
        error(str(cause))
        return 1
    return 0


def _seed_writable(args: tuple[str, ...]) -> int:
    """Point one method-1 link at the live checkout.

    An absent host argument falls back to ``NUCLEUS_HOST``, and an absent label
    falls back to ``nucleus``; the host only names the failure line.
    """
    if len(args) not in (2, 3):
        sys.stderr.write(usage.SYMLINKS)
        return 1
    host = args[2] if len(args) == 3 else os.environ.get("NUCLEUS_HOST", "")
    try:
        seed_writable_symlink(Path(args[0]), args[1], host)
    except (ManagedSymlinkError, SymlinkFlagError) as cause:
        error(str(cause))
        return 1
    return 0


def _write_method1_manifest(args: tuple[str, ...]) -> int:
    """Publish the deployed method-1 manifest, or report why it cannot be written."""
    if len(args) != 2:
        sys.stderr.write(usage.SYMLINKS)
        return 1
    entries = _paths(args[1], source="write-method1-manifest")
    if entries is None:
        return 1
    try:
        write_method1_manifest(Path(args[0]), entries)
    except Method1ManifestError as cause:
        # WHY the label differs from this command's: an operator greps the line
        # the deployed writer wrote before it moved here, so the refusal keeps
        # naming the artifact rather than the command that now owns it.
        output.emit(
            _MANIFEST_LABEL,
            str(cause),
            level=Level.ERROR,
            palette=output.palette(),
            stdout=sys.stdout,
            stderr=sys.stderr,
        )
        return 1
    return 0


def _paths(document: str, *, source: str) -> tuple[str, ...] | None:
    """Parse and narrow a JSON array of path strings, reporting anything else."""
    try:
        parsed: JSON = jsonio.loads(document, source=source)
    except ValueError as cause:
        error(str(cause))
        return None
    return _strings(parsed, source=source)


def _strings(parsed: JSON, *, source: str) -> tuple[str, ...] | None:
    """Narrow an already parsed document to its path strings.

    An empty entry is kept: a directory run skips it, while a manifest entry is
    still refused as non-absolute.
    """
    if not isinstance(parsed, list):
        error(f"{source}: expected a JSON array of path strings")
        return None
    paths: list[str] = []
    for item in parsed:
        if not isinstance(item, str):
            error(f"{source}: expected a JSON array of path strings")
            return None
        paths.append(item)
    return tuple(paths)


def _rows(document: str, *, source: str) -> tuple[ManagedPath, ...] | None:
    """Parse and narrow a JSON array of managed path rows, reporting anything else."""
    try:
        parsed: JSON = jsonio.loads(document, source=source)
    except ValueError as cause:
        error(str(cause))
        return None
    if not isinstance(parsed, list):
        error(f"{source}: expected a JSON array of objects")
        return None
    rows: list[ManagedPath] = []
    for item in parsed:
        if not isinstance(item, dict):
            error(f"{source}: expected a JSON array of objects")
            return None
        # WHY: isinstance proves the object is a dict, but the `JSON` alias loses
        # the key and value types through its other union members.
        row = cast("Mapping[str, JSON]", item)
        path = row.get("path")
        writable = row.get("writable", False)
        if not isinstance(path, str) or not isinstance(writable, bool):
            error(f"{source}: each row needs a string 'path' and a boolean 'writable'")
            return None
        rows.append(ManagedPath(path=path, writable=writable))
    return tuple(rows)
