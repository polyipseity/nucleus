"""Writing generated content only when it differs, and rendering token templates.

``vm_write_if_changed`` replaced a generated script by rename only when its
bytes changed, so an unchanged script kept its inode, mode, and mtime across an
apply. ``vm_write_descriptor`` and the template writers used the same property.
"""

import os
import tempfile
from collections.abc import Mapping
from pathlib import Path

from nucleus_vm import console

"""Public API of this module."""
__all__ = ("render", "write_if_changed")


def write_if_changed(path: Path, text: str, mode: int, *, dry_run: bool) -> None:
    """Replace ``path`` with ``text`` only when the bytes differ.

    ``mode`` is the octal permission the deployed file must carry. The buffer is
    dot-prefixed in the target directory and renamed into place, so a concurrent
    reader sees one whole version.

    Raises:
        VmError: When the target is a directory or the write fails.
    """
    if path.is_dir():
        console.error(f"guest script path is a directory: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file() and path.read_text(encoding="utf-8", errors="replace") == text:
        return
    if dry_run:
        console.dry_run(f"update guest script: {path}")
        return
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=".tmp.")
    buffer = Path(name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(text)
        buffer.chmod(mode)
        _replace(buffer, path)
    except OSError as error:
        _discard(buffer)
        raise console.VmError(f"failed to write {path}: {error}") from error


def render(text: str, replacements: Mapping[str, str]) -> str:
    """Return ``text`` with every ``__TOKEN__`` replaced by its value."""
    rendered = text
    for token, value in replacements.items():
        rendered = rendered.replace(token, value)
    return rendered


def _replace(buffer: Path, path: Path) -> None:
    """Rename ``buffer`` over ``path``, reporting a failure as one error line."""
    try:
        os.replace(buffer, path)
    except OSError as error:
        _discard(buffer)
        raise console.VmError(f"failed to replace {path}: {error}") from error


def _discard(path: Path) -> None:
    """Remove a temporary buffer the write left behind."""
    try:
        path.unlink()
    except FileNotFoundError:
        return
