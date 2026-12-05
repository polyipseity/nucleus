"""The per-instance health record ``nucleus svc`` reads and clears.

The record lands in ``<USER root>/state/service-stats/<instance>.json`` and has
two writers, the watchdog and the cloud-mount runner; this command only reads
the fields it reports and clears them on ``unblock``. The field names, the
``unknown`` boot sentinel, and the loop thresholds mirror
``src/scripts/lib/service-health.sh``, which stays in place for the watchdog
until the supervision slice ports it too.
"""

import json
import time
from collections.abc import Mapping
from pathlib import Path

from nucleus.core import fs, jsonio
from nucleus_svc import console, context

"""Public API of this module."""
__all__ = ("clear", "field", "is_blocked", "restart_count", "status")

"""The restarts per hour that make a record a crash loop."""
_LOOP_RESTARTS = 10

"""The restarts without a success that make a record a crash loop."""
_LOOP_CONSECUTIVE = 5

"""The restarts per hour that earn a warning instead of ``OK``."""
_WARN_RESTARTS = 5

"""The window the restart counts read."""
_WINDOW_SECONDS = 3600


def field(instance: str, name: str) -> str:
    """Return ``name`` from the record as ``jq -r '.<name> // empty'`` reads it."""
    record = _read(instance)
    if record is None:
        return ""
    value = record.get(name)
    if value is None or value is False:
        return ""
    if value is True:
        return "true"
    if isinstance(value, (str, int, float)):
        return str(value)
    return ""


def restart_count(instance: str, *, quiet: bool = False) -> int:
    """Return the restarts in the last hour, reporting a corrupt record rather than zeroing it."""
    record = _read(instance)
    if record is None:
        return 0
    stamps = _restarts(record)
    if stamps is None:
        if quiet:
            return 0
        console.warn(
            f"service-health: unreadable health record for {instance} (restart count)"
        )
        return 0
    cutoff = time.time() - _WINDOW_SECONDS
    return sum(1 for stamp in stamps if stamp > cutoff)


def status(instance: str, *, quiet: bool = False) -> str:
    """Return ``OK``, ``<n>/hr`` or ``LOOP``, decided as the watchdog decides it.

    ``quiet`` drops the corrupt-record warning, which the shell discarded with
    ``2>/dev/null`` on its listing paths.
    """
    count = restart_count(instance, quiet=quiet)
    if _is_looping(instance, count):
        return "LOOP"
    if count >= _WARN_RESTARTS:
        return f"{count}/hr"
    return "OK"


def is_blocked(instance: str) -> bool:
    """Return whether a block from this boot still stands on ``instance``."""
    if field(instance, "state") != "blocked":
        return False
    current = context.boot_id()
    if current in ("", "unknown"):
        return True
    recorded = field(instance, "boot")
    if recorded in ("", "unknown"):
        return True
    return recorded == current


def clear(instance: str) -> bool:
    """Clear block state and restart history, returning whether a record was written."""
    record = _read(instance)
    if record is None:
        return True
    cleared: dict[str, jsonio.JSON] = dict(record)
    cleared.update(
        {
            "class": None,
            "failureOutput": None,
            "remedy": None,
            "reportedState": None,
            "restarts": [],
            "state": "stopped",
        }
    )
    try:
        fs.write_text_atomic(_path(instance), _dump(cleared))
    except OSError as error:
        console.warn(f"service-health: cannot clear {_path(instance)}: {error}")
        return False
    return True


def _is_looping(instance: str, count: int) -> bool:
    """Return whether the restart history crosses either loop threshold."""
    record = _read(instance)
    if record is None:
        return False
    stamps = _restarts(record)
    if stamps is None:
        return False
    last_success = record.get("lastSuccess")
    floor = last_success if isinstance(last_success, int | float) else 0
    consecutive = sum(1 for stamp in stamps if stamp > floor)
    return count >= _LOOP_RESTARTS or consecutive >= _LOOP_CONSECUTIVE


def _restarts(record: Mapping[str, jsonio.JSON]) -> list[float] | None:
    """Return the recorded restart stamps, or ``None`` when the field is not a list of numbers."""
    value = record.get("restarts")
    if value is None:
        return []
    if not isinstance(value, list):
        return None
    stamps: list[float] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, int | float):
            return None
        stamps.append(float(item))
    return stamps


def _path(instance: str) -> Path:
    """Return the record path for ``instance``."""
    return context.state_dir() / f"{instance}.json"


def _read(instance: str) -> Mapping[str, jsonio.JSON] | None:
    """Return the parsed record, or ``None`` when it is absent or unreadable."""
    path = _path(instance)
    if not path.is_file():
        return None
    try:
        document = jsonio.read(path)
    except OSError, ValueError:
        return None
    return context.object_of(document)


def _dump(record: Mapping[str, jsonio.JSON]) -> str:
    """Serialize ``record`` as the one-line JSON object the shell wrote."""
    return json.dumps(dict(record), ensure_ascii=False, separators=(",", ":")) + "\n"
