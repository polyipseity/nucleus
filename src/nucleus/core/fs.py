"""Filesystem primitives: directory creation and UTF-8 text read and write."""

import os
import tempfile
from pathlib import Path

"""Public API of this module."""
__all__ = ("ensure_dir", "read_text", "write_text", "write_text_atomic")

"""Mode every written file carries. Activation writes into SYSTEM roots that
services read as another user, so neither the umask nor the temporary file's own
mode may narrow it."""
_FILE_MODE = 0o644


def ensure_dir(path: Path) -> None:
    """Create ``path`` and any missing parent directories."""
    path.mkdir(parents=True, exist_ok=True)


def read_text(path: Path) -> str:
    """Return the UTF-8 text stored at ``path``."""
    return path.read_text(encoding="utf-8")


def write_text(path: Path, text: str) -> None:
    """Write UTF-8 ``text`` to ``path``, creating missing parents.

    ``path`` is left at mode ``0o644`` whatever the umask and whatever mode an
    existing file had.
    """
    ensure_dir(path.parent)
    path.write_text(text, encoding="utf-8")
    path.chmod(_FILE_MODE)


def write_text_atomic(path: Path, text: str) -> None:
    """Write UTF-8 ``text`` to ``path`` through a sibling temporary file.

    The temporary file is renamed onto ``path``, so a crash leaves either the
    previous contents or the complete new contents, never a partial file. It
    carries mode ``0o644`` before the rename, so the target never appears at the
    ``0o600`` a private temporary file is created with.
    """
    ensure_dir(path.parent)
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temp_path = Path(handle.name)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_path, _FILE_MODE)
        os.replace(temp_path, path)
    except BaseException:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
        raise
