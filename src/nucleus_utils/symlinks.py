"""``symlinks``: the activation-side symlink bookkeeping verbs.

``ensure-link-parents`` creates the directories a declared link needs before
anything links into them, and ``write-method1-manifest`` publishes the plain file
check step 13 reads back. ``finalize`` and ``provision`` are the two passes
around ``linkGeneration`` for the deployed manifest, ``manage`` applies the
out-of-store rows, ``ensure`` points one link at an absolute source, and
``seed-writable`` points a method-1 link at the live checkout. Every verb parses
its JSON argument here with :mod:`nucleus.core.jsonio`.
"""

import os
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from nucleus.core import cli as core_cli
from nucleus.core import fs, jsonio
from nucleus.core.cli import Parsed
from nucleus.core.jsonio import JSON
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
from nucleus_utils.console import error
from nucleus_utils.spec import require_action

"""Public API of this module."""
__all__ = ("run",)

"""The label the manifest refusal emits so an operator keeps matching the artifact."""
_MANIFEST_LABEL = "method1-manifest"


def run(parsed: Parsed) -> int:
    """Dispatch one symlinks verb from the parsed invocation."""
    verb = require_action(
        parsed,
        (
            "ensure",
            "ensure-link-parents",
            "finalize",
            "manage",
            "protect",
            "provision",
            "seed-writable",
            "unprotect",
            "write-method1-manifest",
        ),
    )
    try:
        if verb == "ensure":
            context = core_cli.value(parsed, "context")
            ensure_symlink(
                context,
                Path(core_cli.value(parsed, "source")),
                Path(core_cli.value(parsed, "link")),
            )
            return 0
        if verb == "ensure-link-parents":
            links = _paths(
                core_cli.value(parsed, "paths-json"), source="ensure-link-parents"
            )
            if links is None:
                return 1
            ensure_link_parents(Path(core_cli.value(parsed, "manifest")), links)
            return 0
        if verb == "finalize":
            links = _paths(core_cli.value(parsed, "links-json"), source="finalize")
            if links is None:
                return 1
            finalize_managed_links(
                Path(core_cli.value(parsed, "manifest")),
                links,
                core_cli.value(parsed, "document"),
            )
            return 0
        if verb == "manage":
            action_text = core_cli.value(parsed, "mode")
            context = core_cli.value(parsed, "context")
            action = ManageAction(action_text)
            rows = _rows(core_cli.value(parsed, "rows-json"), source="manage")
            if rows is None:
                return 1
            manage_paths(action, context, rows)
            return 0
        if verb in ("protect", "unprotect"):
            context = core_cli.value(parsed, "context")
            path = Path(core_cli.value(parsed, "path"))
            if verb == "protect":
                protect_symlink(context, path)
            else:
                unprotect_symlink(context, path)
            return 0
        if verb == "provision":
            manifest = Path(core_cli.value(parsed, "manifest"))
            links: list[str] = []
            if "links-json" in parsed.values:
                declared = _paths(
                    core_cli.value(parsed, "links-json"), source="provision"
                )
                if declared is None:
                    return 1
                links.extend(declared)
            if manifest.is_file():
                document = fs.read_text(manifest)
                published = _paths(document, source=str(manifest))
                if published is None:
                    return 1
                links.extend(published)
            unprotect_links(tuple(links))
            return 0
        if verb == "seed-writable":
            host = (
                core_cli.value(parsed, "host")
                if "host" in parsed.values
                else os.environ.get("NUCLEUS_HOST", "")
            )
            seed_writable_symlink(
                Path(core_cli.value(parsed, "target")),
                core_cli.value(parsed, "repo-rel-path"),
                host,
            )
            return 0
        if verb == "write-method1-manifest":
            entries = _paths(
                core_cli.value(parsed, "entries-json"),
                source="write-method1-manifest",
            )
            if entries is None:
                return 1
            write_method1_manifest(Path(core_cli.value(parsed, "path")), entries)
            return 0
    except (
        ManagedSymlinkError,
        SymlinkFlagError,
        Method1ManifestError,
        OSError,
    ) as cause:
        error(str(cause))
        return 1
    raise RuntimeError(f"unexpected symlinks command {verb}")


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
