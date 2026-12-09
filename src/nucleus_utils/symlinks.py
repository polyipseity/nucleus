"""``symlinks``: the activation-side symlink bookkeeping verbs.

``ensure-link-parents`` creates the directories a declared link needs before
anything links into them, and ``write-method1-manifest`` publishes the plain file
check step 13 reads back. Both were shell scripts; the JSON they took is parsed
here, so neither call site passes ``jq`` any more.
"""

import sys
from pathlib import Path

from nucleus.core import jsonio, output
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level
from nucleus.core.symlinks import (
    Method1ManifestError,
    ensure_link_parents,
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
    if verb == "ensure-link-parents":
        return _ensure_link_parents(rest)
    if verb == "write-method1-manifest":
        return _write_method1_manifest(rest)
    error(f"unknown verb: {verb}")
    sys.stderr.write(usage.SYMLINKS)
    return 1


def _ensure_link_parents(args: tuple[str, ...]) -> int:
    """Create the manifest directory and each link's parent directory."""
    if len(args) != 2:
        sys.stderr.write(usage.SYMLINKS)
        return 1
    links = _paths(args[1], verb="ensure-link-parents")
    if links is None:
        return 1
    ensure_link_parents(Path(args[0]), links)
    return 0


def _write_method1_manifest(args: tuple[str, ...]) -> int:
    """Publish the deployed method-1 manifest, or report why it cannot be written."""
    if len(args) != 2:
        sys.stderr.write(usage.SYMLINKS)
        return 1
    entries = _paths(args[1], verb="write-method1-manifest")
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


def _paths(document: str, *, verb: str) -> tuple[str, ...] | None:
    """Parse and narrow the JSON array argument, reporting anything else.

    An empty entry is kept: a directory run skips it, while a manifest entry is
    still refused as non-absolute.
    """
    try:
        parsed: JSON = jsonio.loads(document, source=verb)
    except ValueError as cause:
        error(str(cause))
        return None
    if not isinstance(parsed, list):
        error(f"{verb}: expected a JSON array of path strings")
        return None
    paths: list[str] = []
    for item in parsed:
        if not isinstance(item, str):
            error(f"{verb}: expected a JSON array of path strings")
            return None
        paths.append(item)
    return tuple(paths)
