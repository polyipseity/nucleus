"""Run one full or quick Hermes backup archive.

Full archives go under ``data/hermes-agent/backups`` with a generated name and
upstream retention of three. Quick backups stay in ``HERMES_HOME/state-snapshots``
under upstream keep 20 and receive no output path or retention flag.
"""

import os
import shutil
import sys
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

"""Public API of this module."""
__all__ = ("run",)

"""The label every line from this command carries."""
_LABEL = "hermes-backup"

"""The two modes the backup accepts."""
_MODES = ("full", "quick")

"""The usage line reported for anything else."""
_USAGE = "usage: hermes-backup {full|quick}"

"""How many full archives upstream keeps."""
_RETENTION = "3"


def run(argv: Sequence[str]) -> int:
    """Run the requested backup, or report the usage for another argument."""
    arguments = tuple(argv)
    if len(arguments) != 1 or arguments[0] not in _MODES:
        sys.stderr.write(f"{_USAGE}\n")
        return 2
    hermes = shutil.which("hermes")
    if hermes is None:
        sys.stderr.write(f"{_LABEL}: hermes is not on PATH\n")
        return 1
    if arguments[0] == "quick":
        return _replace((hermes, "backup", "--quick"))
    backup_dir = Path.home() / "data" / "hermes-agent" / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    archive = backup_dir / f"hermes-backup-full-{_now():%Y%m%d-%H%M%S}.zip"
    return _replace((hermes, "backup", "-o", str(archive), "-k", _RETENTION))


def _now() -> datetime:
    """Return the local time the archive name is stamped with."""
    return datetime.now()


def _replace(argv: tuple[str, ...]) -> int:
    """Replace this process with ``argv`` so its exit status is the command's.

    WHY exec: the backup wrapper is a scheduled one-shot, so the task's status
    must be hermes's own, not a Python wrapper's reinterpretation of it.
    """
    try:
        os.execv(argv[0], list(argv))
    except OSError as error:
        sys.stderr.write(f"{_LABEL}: {argv[0]} could not be started ({error})\n")
        return 1
    return 1
