"""Per-instance service health records, the owner on every host.

One JSON record per instance lives under ``<USER root>/state/service-stats`` and
is written by the watchdog, the cloud-mount runner, and the apply-time re-arm.
The block setters assign the fixed key set :func:`initialize` writes, which is
safe only because every key they touch is one of those. A key outside that set
goes through :func:`set_field`, which adds it. ``evidence`` and
``failureOutput`` stay outside the set: the runner creates ``evidence`` the first
time it keeps a capture file, and ``failureOutput`` is created by whichever
writer touches it first, so the field stays absent from records whose instance
never blocked and never recovered.

Windows supervises replicas through scheduled tasks, so it has no mount class to
classify and no torn-down state to report. :func:`set_success` stamps
``lastSuccess`` and ``lastLive`` from one clock read, so the pair cannot diverge
on Windows and a job that is alive and not working does not show up as that
signature here.

The mutators that accept ``dry_run`` report the write instead of performing it.
The initialize, add, and clear mutators write the same file ungated, so a dry
pass reports the setter calls only.
"""

import re
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from nucleus.core import fs, jsonio, process, stream
from nucleus.core.jsonio import JSON
from nucleus_svc import context, health

"""Public API of this module."""
__all__ = (
    "add_restart",
    "boot_id",
    "clear",
    "clear_all",
    "consecutive_failure_count",
    "field",
    "initialize",
    "is_blocked",
    "is_looping",
    "reported",
    "restart_count",
    "safe_instance_name",
    "set_blocked",
    "set_field",
    "set_last_exit_code",
    "set_reported",
    "set_running",
    "set_success",
    "state_dir",
    "state_file",
    "status",
)

"""The window every restart count reads, in seconds."""
_WINDOW_SECONDS = 3600

"""The boot identity an unavailable boot time reads as."""
_BOOT_UNKNOWN = "unknown"

"""The characters a file name cannot carry, replaced before an id becomes one."""
_RESERVED_NAME_CHARS = re.compile(r'[\\/:*?"<>|]')

"""The directories below the USER root that hold the records."""
_STATE_SUBDIR = ("state", "service-stats")


def state_dir() -> Path:
    """Return the directory the records live in, ``<USER root>/state/service-stats``.

    The USER root is the shared resolver's, so macOS, NixOS, and Windows all read
    the same override and the same per-host default.
    """
    return context.state_dir()


def safe_instance_name(instance: str) -> str:
    """Return ``instance`` with every character reserved in a file name replaced.

    A scheduled-task id is folder-qualified (``\\Folder\\Name``), so a raw id
    would nest the record under the folder and put it out of reach of
    :func:`clear_all`'s flat sweep, leaving a blocked instance un-re-armed at
    apply time. This is the one place the substitution lives.
    """
    return _RESERVED_NAME_CHARS.sub("_", instance)


def state_file(instance: str) -> Path:
    """Return the path of the record ``instance`` carries."""
    return state_dir() / f"{safe_instance_name(instance)}.json"


def boot_id(*, report: stream.Report | None = None, stage: str = "rebuild") -> str:
    """Return the identity of the current boot, or ``unknown`` when it is unavailable.

    The identity is asked for on every call and never cached, because a record's
    boot is compared against it to decide whether a block is still in force, so
    the value must change on reboot. An unavailable boot time yields a sentinel
    instead of a fabricated value: clearing a block is driven by the stored boot
    differing from this one, so inventing a value makes every block read as stale
    and silently voids the loop protection.
    """
    # WHY a PowerShell child: Get-CimInstance is the only source of the boot
    # identity, and keeping it behind this one function leaves the block verdict
    # and every classification rule testable off Windows.
    try:
        completed = stream.run(
            (
                process.executable("powershell"),
                "-NoProfile",
                "-Command",
                (
                    "(Get-CimInstance -ClassName Win32_OperatingSystem)"
                    ".LastBootUpTime.ToString('o')"
                ),
            ),
            display=stream.Display.LIVE,
            label="svc",
            out=sys.stderr,
            err=sys.stderr,
            check=True,
            report=report,
            stage=stage,
        )
    except OSError, process.CommandFailed:
        return _BOOT_UNKNOWN
    return completed.stdout.strip() or _BOOT_UNKNOWN


def initialize(
    instance: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> None:
    """Create the record of ``instance`` unless it already carries one.

    An existing record is never rewritten, so a record written by an older
    version keeps the field set it has, absent fields included. ``generation``
    starts at null rather than 0, because a counter may legitimately read 0 and
    zero cannot double as the "never observed" sentinel without swallowing each
    service's first restart.
    """
    path = state_file(instance)
    if path.exists():
        return
    fs.ensure_dir(path.parent)
    jsonio.write_atomic(
        path,
        {
            "attempts": 0,
            "boot": boot_id(report=report, stage=stage),
            "class": None,
            "generation": None,
            "lastExit": 0,
            "lastLive": 0,
            "lastSuccess": 0,
            "remedy": None,
            "reportedState": None,
            "restarts": [],
            "state": "stopped",
        },
    )


def field(instance: str, name: str) -> JSON:
    """Return ``name`` from the record of ``instance``, or null when it carries none.

    A missing record and a missing field both read as null: ``lastLive`` is
    absent from records written before it existed, as are the lazily created
    ``evidence`` and ``failureOutput``, and ``initialize`` never rewrites an
    existing file.
    """
    record = _read(instance)
    if record is None:
        return None
    return record.get(name)


def set_field(
    instance: str,
    name: str,
    value: JSON,
    *,
    dry_run: bool = False,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Store ``value`` as ``name`` in the record of ``instance``.

    The field is added when the record does not carry it yet, and a record that
    does not exist is initialized first.
    """
    if dry_run:
        _report(f"{instance}/{name}", "write the service health field")
        return
    path = state_file(instance)
    if not path.exists():
        initialize(instance, report=report, stage=stage)
    record = _read(instance)
    if record is None:
        return
    record[name] = value
    _write(path, record)


def set_blocked(
    instance: str,
    class_: str,
    remedy: str,
    failure_output: str = "",
    *,
    dry_run: bool = False,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Block ``instance`` with ``class_`` and ``remedy``, stamped with this boot.

    ``failure_output`` is the failing output taken while the capture file still
    exists. An empty value stores null, never an empty string, so a blocked
    record with no captured output reads as "no output" rather than as a string
    every test matches. The gate comes before the record is created, so a dry
    pass cannot leave a new file behind.
    """
    if dry_run:
        _report(instance, "block the service health record")
        return
    initialize(instance, report=report, stage=stage)
    path = state_file(instance)
    record = _read(instance)
    if record is None:
        return
    record["state"] = "blocked"
    record["class"] = class_
    record["remedy"] = remedy
    record["boot"] = boot_id(report=report, stage=stage)
    record["reportedState"] = None
    record["failureOutput"] = None if not failure_output else failure_output
    _write(path, record)


def set_running(instance: str, *, dry_run: bool = False) -> None:
    """Mark ``instance`` running and drop the blocker fields."""
    if dry_run:
        _report(instance, "mark the service health record running")
        return
    initialize(instance)
    path = state_file(instance)
    record = _read(instance)
    if record is None:
        return
    record["state"] = "running"
    record["class"] = None
    record["remedy"] = None
    _write(path, record)


def is_blocked(
    instance: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> bool:
    """Return whether a block from this boot still stands on ``instance``.

    A record from a previous boot stops gating the service, which is how a
    reboot clears a block, the other way being the apply-time re-arm. When the
    OS cannot report a boot time, or the record carries no boot stamp, a
    mismatch is not evidence of a reboot, so the block is kept.
    """
    if field(instance, "state") != "blocked":
        return False
    current = boot_id(report=report, stage=stage)
    if current in ("", _BOOT_UNKNOWN):
        return True
    recorded = field(instance, "boot")
    if not isinstance(recorded, str) or recorded in ("", _BOOT_UNKNOWN):
        return True
    return recorded == current


def reported(instance: str, expected: str) -> bool:
    """Return whether ``instance`` has already been reported as ``expected``."""
    return field(instance, "reportedState") == expected


def set_reported(
    instance: str,
    state: str,
    *,
    dry_run: bool = False,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Mark ``state`` as reported for ``instance``."""
    if dry_run:
        _report(instance, "mark the reported state")
        return
    set_field(instance, "reportedState", state, report=report, stage=stage)


def clear(instance: str) -> None:
    """Re-arm ``instance``: drop the block, the reported state, and the history.

    The restart history goes because the loop test reads it, so a clear that kept
    it would be re-blocked by the watchdog on the very next tick; dropping it is
    what makes this a re-arm rather than a status reset. The failure tail goes
    with the class and remedy, because a record still carrying the last failure's
    output sends the next reader after a problem that is gone. ``evidence`` and
    ``lastLive`` stay, since one still names a capture file the runner kept.
    """
    path = state_file(instance)
    if not path.exists():
        return
    record = _read(instance)
    if record is None:
        return
    record["state"] = "stopped"
    record["class"] = None
    record["remedy"] = None
    record["reportedState"] = None
    record["restarts"] = []
    record["failureOutput"] = None
    _write(path, record)


def clear_all() -> None:
    """Re-arm every instance that carries a record, folder-qualified ids included."""
    directory = state_dir()
    if not directory.is_dir():
        return
    for path in sorted(directory.glob("*.json")):
        clear(path.stem)


def add_restart(
    instance: str,
    reason: str = "",
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Record a restart of ``instance`` and prune the ones older than the window.

    A non-empty ``reason`` is reported on stdout, which is where the watchdog's
    captured daemon collects it.
    """
    initialize(instance, report=report, stage=stage)
    path = state_file(instance)
    record = _read(instance)
    if record is None:
        return
    now = int(time.time())
    cutoff = now - _WINDOW_SECONDS
    kept = [stamp for stamp in _restart_stamps(record) if stamp > cutoff]
    record["restarts"] = [*kept, now]
    _write(path, record)
    if reason:
        print(f"service-health: recorded restart for {instance} ({reason})")


def set_success(
    instance: str,
    *,
    dry_run: bool = False,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Stamp the last success and the last liveness observation of ``instance``.

    ``lastSuccess`` is read by the consecutive-failure count, so its meaning
    cannot change; ``lastLive`` carries the liveness of the same observation and
    a ``lastSuccess`` that advances while ``lastLive`` does not is the visible
    signature of a job that was alive and not working. One clock read stamps
    both, so the pair stays comparable. The stamp is unconditional because
    Windows has no mount class to reach running, so there is no state to gate on.
    """
    if dry_run:
        _report(instance, "stamp the last-success and liveness times")
        return
    initialize(instance, report=report, stage=stage)
    now = int(time.time())
    set_field(instance, "lastSuccess", now, report=report, stage=stage)
    set_field(instance, "lastLive", now, report=report, stage=stage)


def restart_count(instance: str) -> int:
    """Return the restarts ``instance`` recorded inside the window."""
    record = _read(instance)
    if record is None:
        return 0
    cutoff = time.time() - _WINDOW_SECONDS
    return sum(1 for stamp in _restart_stamps(record) if stamp > cutoff)


def consecutive_failure_count(instance: str) -> int:
    """Return the restarts ``instance`` recorded after its last success."""
    record = _read(instance)
    if record is None:
        return 0
    last_success = record.get("lastSuccess")
    floor = last_success if isinstance(last_success, int | float) else 0
    return sum(1 for stamp in _restart_stamps(record) if stamp > floor)


def is_looping(instance: str) -> bool:
    """Return whether ``instance`` crosses either loop threshold.

    This is the only place the thresholds are compared, so the status a user
    sees can never disagree with the policy the watchdog enforces.
    """
    return (
        restart_count(instance) >= health._LOOP_RESTARTS
        or consecutive_failure_count(instance) >= health._LOOP_CONSECUTIVE
    )


def status(instance: str) -> str:
    """Return ``OK``, ``<count>/hr``, or ``LOOP`` for ``instance``."""
    if is_looping(instance):
        return "LOOP"
    count = restart_count(instance)
    return f"{count}/hr" if count >= health._WARN_RESTARTS else "OK"


def set_last_exit_code(
    instance: str,
    exit_code: int,
    *,
    dry_run: bool = False,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Record ``exit_code`` as the last exit code of ``instance``."""
    if dry_run:
        _report(instance, "record the last exit code")
        return
    set_field(instance, "lastExit", exit_code, report=report, stage=stage)


def _report(target: str, action: str) -> None:
    """Write the dry-run line for ``action`` on ``target`` and skip the write."""
    print(f'What if: Performing the operation "{action}" on target "{target}".')


def _read(instance: str) -> dict[str, JSON] | None:
    """Return the record of ``instance``, or ``None`` when it carries none."""
    path = state_file(instance)
    if not path.is_file():
        return None
    document = jsonio.read(path)
    if not isinstance(document, Mapping):
        return None
    # WHY the cast: the recursive `JSON` alias loses its type arguments when
    # narrowed by `isinstance`.
    return dict(cast("Mapping[str, JSON]", document))


def _write(path: Path, record: Mapping[str, JSON]) -> None:
    """Write ``record`` to ``path`` atomically, creating missing parents."""
    jsonio.write_atomic(path, dict(record))


def _restart_stamps(record: Mapping[str, JSON]) -> tuple[float, ...]:
    """Return the restart stamps ``record`` carries, ignoring non-numeric entries."""
    value = record.get("restarts")
    if not isinstance(value, list):
        return ()
    stamps: list[float] = []
    for item in cast("list[JSON]", value):
        if isinstance(item, bool) or not isinstance(item, int | float):
            continue
        stamps.append(float(item))
    return tuple(stamps)
