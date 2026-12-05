"""Rotation and archive expiry, owned here as ``lib.sh`` owned them before.

Copy-truncate keeps the inode, so descriptors a service still holds stay valid.
Archives are ``<base>.<N>.log``, gzipped as ``<base>.<N>.log.gz`` when
compression is on, with ``.1`` newest and ``.<max-files>`` oldest.
"""

import os
import shutil
import stat
import time
from collections.abc import Iterable, Iterator
from pathlib import Path

from nucleus.core import process
from nucleus_logs import console, deletion, store

"""Public API of this module."""
__all__ = ("expire", "expiry_days", "rotate")

"""The seconds one day holds, as the shell's ``find -mtime`` counts them."""
_DAY_SECONDS = 86400

"""The retention the shell's ``parse_expiry_days`` fell back to."""
_DEFAULT_DAYS = 7


def rotate(
    directory: Path,
    *,
    max_size: str,
    max_files: str,
    compress: str,
    dry_run: bool,
) -> None:
    """Rotate every live log under ``directory`` larger than ``max_size`` bytes."""
    if not directory.is_dir():
        return
    # WHY before the dry-run branch: a flag the command refuses has to fail in
    # both forms, so a dry run cannot report settings a real run would reject.
    limit = _integer(max_size, "--max-size")
    keep = _integer(max_files, "--max-files")
    if dry_run:
        console.dry_run(
            f"would rotate logs in '{directory}' larger than {max_size} bytes "
            f"(keeping {max_files} archives, compress={compress})"
        )
        return
    for path in _rotation_candidates(directory):
        _rotate_file(path, limit=limit, keep=keep, compress=compress == "true")


def expire(directory: Path, *, expiry: str, dry_run: bool) -> None:
    """Delete archives under ``directory`` older than ``expiry``."""
    if not directory.is_dir():
        return
    days = expiry_days(expiry)
    if dry_run:
        console.dry_run(f"would expire archives older than {expiry} in '{directory}'")
        return
    if days <= 0:
        return
    # WHY one extra day: `find -mtime +N` compares the whole days the file has
    # aged against N, so it matches only once the age reaches N+1 days.
    cutoff = time.time() - (days + 1) * _DAY_SECONDS
    for path in _expiry_candidates(directory):
        if _inspect(path).st_mtime >= cutoff:
            continue
        if not deletion.remove(path):
            raise console.LogsError(f"failed to remove '{path}'")


def expiry_days(expiry: str) -> int:
    """Return ``expiry`` in whole days, as ``parse_expiry_days`` resolved it.

    A duration the shell could not read as a number expired nothing, so this
    answers zero for the same input rather than inventing a retention window.
    """
    if expiry.endswith("h"):
        return (_integer_or_zero(expiry.removesuffix("h")) + 23) // 24
    if expiry.endswith("d"):
        return _integer_or_zero(expiry.removesuffix("d"))
    return _DEFAULT_DAYS


def _rotate_file(path: Path, *, limit: int, keep: int, compress: bool) -> None:
    """Rotate one live log through copy, truncate, and optional compression."""
    size = _inspect(path).st_size
    if size <= limit:
        return
    directory = path.parent
    if not os.access(path, os.W_OK) or not os.access(directory, os.W_OK):
        raise console.LogsError(
            f"log rotation requires write access to '{path}' and '{directory}'; "
            "run as root or with sudo"
        )
    if keep > 0:
        _shift_archives(path.with_suffix(""), keep)
        first = Path(f"{path.with_suffix('')}.1.log")
        try:
            shutil.copyfile(path, first)
        except OSError:
            console.warn(f"failed to rotate '{path}': archive copy failed")
            return
        try:
            _truncate(path)
        except OSError:
            console.warn(f"failed to rotate '{path}': truncate failed")
            return
        if compress:
            _compress(first)
        return
    _truncate(path)


def _shift_archives(base: Path, keep: int) -> None:
    """Drop the oldest archive and renumber the rest, leaving ``.1`` free."""
    for doomed in (Path(f"{base}.{keep}.log"), Path(f"{base}.{keep}.log.gz")):
        if doomed.exists() and not deletion.remove(doomed):
            raise console.LogsError(f"failed to remove '{doomed}'")
    for index in range(keep - 1, 0, -1):
        for source, target in (
            (Path(f"{base}.{index}.log"), Path(f"{base}.{index + 1}.log")),
            (Path(f"{base}.{index}.log.gz"), Path(f"{base}.{index + 1}.log.gz")),
        ):
            if not source.is_file():
                continue
            try:
                source.replace(target)
            except OSError as error:
                raise console.LogsError(
                    f"failed to rotate '{source}': {error}"
                ) from error


def _truncate(path: Path) -> None:
    """Empty ``path`` in place, keeping its inode and mode."""
    with path.open("r+b") as handle:
        handle.truncate(0)


def _compress(archive: Path) -> None:
    """Compress ``archive`` with gzip, warning when the child cannot."""
    completed = process.run(("gzip", "-f", str(archive)), check=False)
    if not completed.ok:
        console.warn(f"failed to compress '{archive}': {completed.stderr.strip()}")


def _rotation_candidates(directory: Path) -> Iterator[Path]:
    """Yield the live logs ``find`` handed the rotator, in a stable order."""
    for path in sorted(_walk(directory)):
        if not path.name.endswith(".log"):
            continue
        if store.is_archive_shaped(path.name.removesuffix(".log")):
            continue
        if _is_regular(path):
            yield path


def _expiry_candidates(directory: Path) -> Iterator[Path]:
    """Yield the archives ``find`` handed the expiry, in a stable order."""
    for path in sorted(_walk(directory)):
        if not _is_expired_name(path.name):
            continue
        if _is_regular(path):
            yield path


def _is_expired_name(filename: str) -> bool:
    """Return whether ``filename`` is written by rotation rather than being a log."""
    if filename.endswith(".log.gz"):
        return True
    if filename.endswith(".log"):
        return store.is_archive_shaped(filename.removesuffix(".log"))
    return False


def _walk(directory: Path) -> Iterable[Path]:
    """Yield every file under ``directory`` without following a symlinked directory."""
    for root, _directories, files in os.walk(directory):
        for filename in files:
            yield Path(root, filename)


def _inspect(path: Path) -> os.stat_result:
    """Stat ``path``, reporting one that vanished between the walk and here."""
    try:
        return path.stat()
    except OSError as error:
        raise console.LogsError(f"failed to inspect '{path}': {error}") from error


def _is_regular(path: Path) -> bool:
    """Return whether ``path`` is a regular file, as ``find -type f`` asks."""
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except OSError:
        return False


def _integer(value: str, flag: str) -> int:
    """Return ``value`` as an integer, naming ``flag`` when it is not one."""
    try:
        return int(value)
    except ValueError:
        raise console.LogsError(f"{flag} takes an integer, not '{value}'") from None


def _integer_or_zero(value: str) -> int:
    """Return ``value`` as an integer, or zero when the shell could not read it."""
    try:
        return int(value)
    except ValueError:
        return 0
