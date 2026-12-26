"""Rotation and archive expiry, the one owner of this log tree's archive names.

Copy-truncate keeps the inode, so descriptors a service still holds stay valid.
Archives are ``<base>.<N>.log``, gzipped as ``<base>.<N>.log.gz`` when
compression is on, with ``.1`` newest and ``.<max-files>`` oldest.
:func:`rotate_file` rotates one file and :func:`rotate` every live log under a
directory, and ``nucleus apply``'s log health check calls the first, so the two
commands cannot disagree about a name.
"""

import os
import shutil
import stat
import time
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path

from nucleus.core import stream
from nucleus_logs import console, deletion, store

"""Public API of this module."""
__all__ = ("expire", "expiry_days", "rotate", "rotate_file")

"""The seconds one day holds."""
_DAY_SECONDS = 86400

"""The retention used when ``expiry`` carries no ``d`` or ``h`` suffix."""
_DEFAULT_DAYS = 7

"""The label every log command line carries."""
_LABEL = "logs"


def rotate(
    directory: Path,
    *,
    max_size: str,
    max_files: str,
    compress: str,
    dry_run: bool,
    report: stream.Report | None = None,
    stage: str = "post-apply",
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
        rotate_file(
            path,
            max_size=limit,
            max_files=keep,
            compress=compress == "true",
            report=report,
            stage=stage,
        )


def expire(
    directory: Path,
    *,
    expiry: str,
    dry_run: bool,
    report: stream.Report | None = None,
    stage: str = "post-apply",
) -> None:
    """Delete archives under ``directory`` older than ``expiry``."""
    if not directory.is_dir():
        return
    days = expiry_days(expiry)
    if dry_run:
        console.dry_run(f"would expire archives older than {expiry} in '{directory}'")
        return
    if days <= 0:
        return
    # WHY one extra day: whole days aged counts only complete days, so a file
    # reaches the threshold at N+1 days.
    cutoff = time.time() - (days + 1) * _DAY_SECONDS
    for path in _expiry_candidates(directory):
        if _inspect(path).st_mtime >= cutoff:
            continue
        if not deletion.remove(path, report=report, stage=stage):
            raise console.LogsError(f"failed to remove '{path}'")


def expiry_days(expiry: str) -> int:
    """Return ``expiry`` in whole days.

    Hours round up, a count that is not an integer reads as zero, and a value
    with neither a ``d`` nor an ``h`` suffix falls back to :data:`_DEFAULT_DAYS`.
    """
    if expiry.endswith("h"):
        return (_integer_or_zero(expiry.removesuffix("h")) + 23) // 24
    if expiry.endswith("d"):
        return _integer_or_zero(expiry.removesuffix("d"))
    return _DEFAULT_DAYS


def rotate_file(
    path: Path,
    *,
    max_size: int,
    max_files: int,
    compress: bool,
    warn: Callable[[str], None] = console.warn,
    report: stream.Report | None = None,
    stage: str = "post-apply",
) -> None:
    """Rotate ``path`` when it is larger than ``max_size`` bytes.

    ``warn`` reports a failed copy, truncate, or compression and lets the caller
    continue, so a command that rotates on someone's behalf keeps its own label
    on the line.

    A path that vanished between the candidate walk and here raises through
    :func:`_inspect` rather than returning quietly: ``nucleus logs`` reports it as
    one error line, and ``nucleus apply`` catches the same error and prints it with
    its own label.
    """
    size = _inspect(path).st_size
    if size <= max_size:
        return
    directory = path.parent
    if not os.access(path, os.W_OK) or not os.access(directory, os.W_OK):
        raise console.LogsError(
            f"log rotation requires write access to '{path}' and '{directory}'; "
            "run as root or with sudo"
        )
    if max_files > 0:
        _shift_archives(path.with_suffix(""), max_files, report=report, stage=stage)
        first = Path(f"{path.with_suffix('')}.1.log")
        try:
            shutil.copyfile(path, first)
        except OSError:
            warn(f"failed to rotate '{path}': archive copy failed")
            return
        try:
            _truncate(path)
        except OSError:
            warn(f"failed to rotate '{path}': truncate failed")
            return
        if compress:
            _compress(first, warn=warn, report=report, stage=stage)
        return
    _truncate(path)


def _shift_archives(
    base: Path,
    keep: int,
    *,
    report: stream.Report | None = None,
    stage: str = "post-apply",
) -> None:
    """Drop the oldest archive and renumber the rest, leaving ``.1`` free."""
    for doomed in (Path(f"{base}.{keep}.log"), Path(f"{base}.{keep}.log.gz")):
        if doomed.exists() and not deletion.remove(doomed, report=report, stage=stage):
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


def _compress(
    archive: Path,
    *,
    warn: Callable[[str], None],
    report: stream.Report | None = None,
    stage: str = "post-apply",
) -> None:
    """Compress ``archive`` with gzip, warning when the child cannot."""
    completed = stream.run(
        ("gzip", "-f", str(archive)),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
        report=report,
        stage=stage,
    )
    if not completed.ok:
        warn(f"failed to compress '{archive}': {completed.stderr.strip()}")


def _rotation_candidates(directory: Path) -> Iterator[Path]:
    """Yield the live logs, in a stable order."""
    for path in sorted(_walk(directory)):
        if not path.name.endswith(".log"):
            continue
        if store.is_archive_shaped(path.name.removesuffix(".log")):
            continue
        if _is_regular(path):
            yield path


def _expiry_candidates(directory: Path) -> Iterator[Path]:
    """Yield the archives, in a stable order."""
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
    """Return whether ``path`` is a regular file."""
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
    """Return ``value`` as an integer, or zero when it is not one."""
    try:
        return int(value)
    except ValueError:
        return 0
