"""Hermes archives: write a backup, or restore the newest full one.

Full archives go under ``data/hermes-agent/backups`` with a generated name and
upstream retention of three. Quick backups stay in ``HERMES_HOME/state-snapshots``
under upstream keep 20 and receive no output path or retention flag.

The restore is the guard a person runs by hand after provisioning a host: the
newest full archive is imported unless live ``state.db`` is newer, because
importing over newer state loses it. The POSIX activation calls it too, but only
when a ``hermes`` CLI already exists and an archive is present.
"""

import os
import shutil
import sys
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

from nucleus.core import stream

"""Public API of this module."""
__all__ = ("run", "run_restore")

"""The label every line from this command carries."""
_LABEL = "hermes-backup"

"""The two modes the backup accepts."""
_MODES = ("full", "quick")

"""The usage line reported for anything else."""
_USAGE = "usage: hermes-backup {full|quick}"

"""The usage line the restore reports for anything else."""
_RESTORE_USAGE = "usage: nucleus utils hermes-restore [--force]"

"""The archive name upstream writes a full backup under."""
_ARCHIVE_GLOB = "hermes-backup-full-*.zip"

"""The label every restore line carries."""
_RESTORE_LABEL = "hermes-restore"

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
        argv = (hermes, "backup", "--quick")
    else:
        backup_dir = Path.home() / "data" / "hermes-agent" / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        archive = backup_dir / f"hermes-backup-full-{_now():%Y%m%d-%H%M%S}.zip"
        argv = (hermes, "backup", "-o", str(archive), "-k", _RETENTION)
    completed = stream.run(
        argv,
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
    )
    return completed.returncode


def run_restore(argv: Sequence[str]) -> int:
    """Import the newest full archive unless live state is newer.

    ``--force`` overrides that guard. The import itself always receives
    ``--force`` so an existing profile does not refuse the newer archive a second
    time.
    """
    force = False
    for argument in tuple(argv):
        if argument == "--force":
            force = True
        elif argument in ("-h", "--help"):
            sys.stdout.write(f"{_RESTORE_USAGE}\n")
            return 0
        else:
            sys.stderr.write(f"{_RESTORE_USAGE}\n")
            return 2
    backup_dir = Path.home() / "data" / "hermes-agent" / "backups"
    archives = sorted(
        backup_dir.glob(_ARCHIVE_GLOB), key=lambda path: path.stat().st_mtime_ns
    )
    if not archives:
        sys.stderr.write(f"{_RESTORE_LABEL}: no full archive in {backup_dir}\n")
        return 1
    newest = archives[-1]
    state_db = _hermes_home() / "state.db"
    if (
        not force
        and state_db.is_file()
        and state_db.stat().st_mtime_ns > newest.stat().st_mtime_ns
    ):
        sys.stderr.write(
            f"{_RESTORE_LABEL}: refusing to import {newest} because live "
            "state.db is newer than the archive; rerun with --force\n"
        )
        return 1
    hermes = shutil.which("hermes")
    if hermes is None:
        sys.stderr.write(f"{_RESTORE_LABEL}: hermes is not on PATH\n")
        return 1
    # WHY not execv: the caller is an activation step as well as a person, and a
    # step must return so the rest of the activation continues. stream.run keeps
    # hermes's own output streamed live and returns its exit status.
    completed = stream.run(
        (hermes, "import", str(newest), "--force"),
        display=stream.Display.LIVE,
        label=_RESTORE_LABEL,
        check=False,
    )
    return completed.returncode


def _hermes_home() -> Path:
    """Return ``HERMES_HOME``, or ``~/.hermes`` when it is unset or empty.

    WHY an empty value counts as unset: a profile export must not turn the home
    into the working directory.
    """
    configured = os.environ.get("HERMES_HOME")
    return Path(configured) if bool(configured) else Path.home() / ".hermes"


def _now() -> datetime:
    """Return the local time the archive name is stamped with."""
    return datetime.now()
