"""Canonical events: appending one, and reading them back as text or JSON.

One event per line. Each line is a JSON object with the keys ``ts``, ``id``,
``kind``, ``harness``, ``decision``, ``source``, ``filter``, ``rule``,
``latency_ms``, ``summary`` and ``digest``; absent keys are written as ``null``
and keys are sorted, so a line is canonical. Anything the caller supplied
beyond those keys is kept, because a label event adds ``verdict`` and ``note``.
"""

import gzip
import importlib
import json
import os
import sys
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO, cast

from nucleus.core import fs
from nucleus.core.jsonio import JSON
from nucleus_logs import console, context, store

"""Public API of this module."""
__all__ = (
    "LABEL_LOG",
    "MAX_EVENT_BYTES",
    "VERDICTS",
    "append",
    "label",
    "show",
    "stats",
    "tail",
    "write_event",
)

"""The lock mode that waits for the byte range, as ``msvcrt.LK_LOCK`` defines it."""
_LK_LOCK = 1

"""The lock mode that releases it, as ``msvcrt.LK_UNLCK`` defines it."""
_LK_UNLCK = 0


"""A single append write of at most one page cannot interleave with a
concurrent appender, so an event is refused once its line plus its newline
reaches this size. It is never truncated, because a truncated event is
unparseable history."""
MAX_EVENT_BYTES = 4096

"""The eleven keys every canonical line carries, in fixed order."""
_CANONICAL_KEYS = (
    "ts",
    "id",
    "kind",
    "harness",
    "decision",
    "source",
    "filter",
    "rule",
    "latency_ms",
    "summary",
    "digest",
)

"""The log a label event lands in; gate decisions live there."""
LABEL_LOG = "harness"

"""The verdict vocabulary the gate review reads back."""
VERDICTS = ("correct", "false-allow", "false-deny")

"""The placeholder the text renderer writes for an absent field."""
_MISSING = "-"


@dataclass(frozen=True, slots=True)
class Row:
    """One ``stats`` row: a live log and the counters read from it."""

    name: str
    events: int
    size: int
    archives: int
    last_ts: str


def append(directory: Path, name: str, *, stdin: TextIO, dry_run: bool) -> None:
    """Read exactly one event from ``stdin`` and append it to ``name``."""
    line = normalize(_read_event(stdin))
    size = _event_bytes(line)
    _check_size(size)
    store.validate_name(name)
    path = store.live_path(directory, name)
    if dry_run:
        console.dry_run(f"would append {size} bytes to '{path}'")
        sys.stdout.write(line + "\n")
        return
    _write(directory, name, line)


def write_event(
    directory: Path,
    name: str,
    event: Mapping[str, JSON],
) -> None:
    """Append one already-built event to ``name``, canonicalizing the line.

    A caller that owns the event's meaning builds the mapping and calls this,
    so the write, the size limit, and the key order stay in one place instead of
    being re-derived beside each producer.
    """
    store.validate_name(name)
    line = _serialize(event)
    _write(directory, name, line)


def label(
    log_id: str,
    verdict: str,
    *,
    note: str,
    log_name: str,
    dry_run: bool,
) -> None:
    """Append one ``kind=label`` event for ``log_id`` to the label log."""
    if verdict not in VERDICTS:
        raise console.LogsError(
            f"invalid verdict '{verdict}' (expected: {' '.join(VERDICTS)})"
        )
    target = log_name or LABEL_LOG
    store.validate_name(target)
    event: dict[str, JSON] = {key: None for key in _CANONICAL_KEYS}
    event.update(
        {
            "kind": "label",
            "id": log_id,
            "verdict": verdict,
            "source": "none",
            "note": note or None,
        }
    )
    line = _serialize(event)
    directory = context.scope_dir("user")
    path = store.live_path(directory, target)
    if dry_run:
        console.dry_run(f"would append a label event for '{log_id}' to '{path}'")
        sys.stdout.write(line + "\n")
        return
    _write(directory, target, line)


def normalize(raw: str) -> str:
    """Return ``raw`` as the canonical one-line event, stamping ``ts`` when absent."""
    parsed = _parse_event(raw)
    # WHY the stamp before the merge: the caller's object merges over the
    # defaults object, so the caller's own ``ts`` -- even a null -- wins.
    event: dict[str, JSON] = {key: None for key in _CANONICAL_KEYS}
    event["ts"] = _now()
    event.update(parsed)
    return _serialize(event)


def show(
    directory: Path,
    name: str,
    *,
    since: str,
    kind: str,
    harness: str,
    as_json: bool,
) -> None:
    """Print matching events, oldest archive first and the live file last."""
    events = tuple(
        event
        for event in _stream(directory, name)
        if _keeps(event, since=since, kind=kind, harness=harness)
    )
    if as_json:
        payload = [_plain(event) for event in events]
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        return
    for event in events:
        sys.stdout.write(_render(event))


def tail(directory: Path, name: str, *, count: str) -> None:
    """Print the last ``count`` events from the live file."""
    path = store.live_path(directory, name)
    if not path.is_file():
        console.say(f"no log '{name}' under '{directory}'")
        return
    limit = _count(count)
    lines = _lines(fs.read_text(path))
    for line in _window(lines, limit):
        event = _parse_line(line, path)
        if event is not None:
            sys.stdout.write(_render(event))


def stats(directory: Path, *, name: str, as_json: bool) -> None:
    """Count events, bytes, and archives per live log under ``directory``."""
    rows = [_row(directory, path) for path in _live_logs(directory, name)]
    if as_json:
        payload = [
            {
                "log": row.name,
                "events": row.events,
                "bytes": row.size,
                "archives": row.archives,
                "last_ts": row.last_ts or None,
            }
            for row in rows
        ]
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        return
    if not rows:
        console.say(f"no logs under '{directory}'")
        return
    sys.stdout.write("log\tevents\tbytes\tarchives\tlast_ts\n")
    for row in rows:
        sys.stdout.write(
            f"{row.name}\t{row.events}\t{row.size}\t{row.archives}\t{row.last_ts}\n"
        )


def _read_event(stdin: TextIO) -> str:
    """Return the single line ``stdin`` carries, refusing zero or two."""
    raw = stdin.readline()
    if not raw:
        raise console.LogsError("expected one JSON event object on stdin")
    if stdin.readline():
        raise console.LogsError("expected exactly one event line on stdin")
    return raw.removesuffix("\n")


def _write(directory: Path, name: str, line: str) -> None:
    """Append one canonical line in a single append write."""
    store.validate_name(name)
    payload = line.encode() + b"\n"
    _check_size(len(payload) - 1)
    fs.ensure_dir(directory)
    path = store.live_path(directory, name)
    descriptor = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        _lock(descriptor)
        try:
            written = os.write(descriptor, payload)
        finally:
            _unlock(descriptor)
    finally:
        os.close(descriptor)
    if written != len(payload):
        raise console.LogsError(
            f"short write to '{path}': {written} of {len(payload)} bytes"
        )


def _lock(descriptor: int) -> None:
    """Serialize this append against every other one on Windows.

    WHY: ``O_APPEND`` makes one ``write`` atomic on POSIX, but the Windows C
    runtime seeks to the end before each write, so two appenders that opened the
    file at the same offset overwrite each other and events are lost. A lock on
    the file itself serializes them; Windows allows locking past the end of the
    file, every appender here locks the same first byte, and the POSIX hosts
    need nothing because their append already is atomic.
    """
    if sys.platform == "win32":
        os.lseek(descriptor, 0, os.SEEK_SET)
        _msvcrt_locking()(descriptor, _LK_LOCK, 1)


def _unlock(descriptor: int) -> None:
    """Release the append lock ``_lock`` took, where one was taken.

    WHY the seek: ``msvcrt.locking`` locks relative to the current position, and
    the write left it at the end, so releasing the same first byte needs the
    position put back first. An unlock of a range that is not held raises.
    """
    if sys.platform == "win32":
        os.lseek(descriptor, 0, os.SEEK_SET)
        _msvcrt_locking()(descriptor, _LK_UNLCK, 1)


def _msvcrt_locking() -> Any:
    """Return ``msvcrt.locking``, which only the Windows runtime provides.

    WHY the import: ``msvcrt`` is absent from a POSIX interpreter, so it is
    imported where it exists. The cast is the one ``nucleus_windows.user_state``
    already uses for a platform-only standard module, whose members no POSIX
    typeshed can describe.
    """
    return cast("Any", importlib.import_module("msvcrt")).locking


def _check_size(size: int) -> None:
    """Refuse a line whose write would reach the limit once its newline is added."""
    if size + 1 >= MAX_EVENT_BYTES:
        raise console.LogsError(
            f"event is {size} bytes; a line plus its newline must stay under "
            f"{MAX_EVENT_BYTES}"
        )


def _event_bytes(line: str) -> int:
    """Return the byte length of one event line without its newline."""
    return len(line.encode())


def _now() -> str:
    """Return the current UTC timestamp."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _serialize(event: Mapping[str, JSON]) -> str:
    """Return ``event`` as one compact line with sorted keys."""
    return json.dumps(
        _plain(event), ensure_ascii=False, separators=(",", ":"), sort_keys=True
    )


def _plain(value: JSON) -> JSON:
    """Return ``value`` with every ``Mapping`` replaced by a plain ``dict``."""
    if isinstance(value, Mapping):
        mapping = cast("Mapping[str, JSON]", value)
        return {key: _plain(item) for key, item in mapping.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def _parse_event(raw: str) -> Mapping[str, JSON]:
    """Parse ``raw`` as one JSON object, refusing anything else."""
    try:
        parsed: JSON = cast("JSON", json.loads(raw))
    except ValueError:
        raise console.LogsError("event is not a JSON object") from None
    if not isinstance(parsed, Mapping):
        raise console.LogsError("event is not a JSON object")
    return cast("Mapping[str, JSON]", parsed)


def _parse_line(line: str, path: Path) -> Mapping[str, JSON] | None:
    """Parse one stored line, skipping unparseable history and refusing non-objects."""
    try:
        parsed: JSON = cast("JSON", json.loads(line))
    except ValueError:
        return None
    if not isinstance(parsed, Mapping):
        raise console.LogsError(f"{path}: event is not a JSON object")
    return cast("Mapping[str, JSON]", parsed)


def _stream(directory: Path, name: str) -> Iterator[Mapping[str, JSON]]:
    """Yield every stored event for ``name``, archives oldest first."""
    for path in store.archive_paths(directory, name):
        yield from _events_in(path)
    live = store.live_path(directory, name)
    if live.is_file():
        yield from _events_in(live)


def _events_in(path: Path) -> Iterator[Mapping[str, JSON]]:
    """Yield the events one archive or live file holds."""
    for line in _lines(_read_stream(path)):
        event = _parse_line(line, path)
        if event is not None:
            yield event


def _read_stream(path: Path) -> str:
    """Return the text one archive or live file holds."""
    # WHY no gzip child here: the archive's own bytes are read through the
    # standard library, which decodes the same format gzip wrote.
    if path.suffix == ".gz":
        try:
            return gzip.decompress(path.read_bytes()).decode("utf-8", errors="replace")
        except (OSError, EOFError) as error:
            raise console.LogsError(
                f"{path}: cannot decompress archive: {error}"
            ) from error
    return path.read_text(encoding="utf-8", errors="replace")


def _lines(text: str) -> list[str]:
    """Return the lines of ``text`` without a trailing empty element."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        return lines[:-1]
    return lines


def _window(lines: Iterable[str], limit: int) -> Iterable[str]:
    """Return the tail window of ``lines``.

    Zero selects none, a negative limit drops from the end, and a positive limit
    keeps the last entries.
    """
    items = list(lines)
    if limit == 0:
        return ()
    if limit < 0:
        return items[: max(len(items) + limit, 0)]
    return items[-limit:]


def _count(value: str) -> int:
    """Return ``value`` as ``tail``'s line count."""
    try:
        return int(value)
    except ValueError:
        raise console.LogsError(f"--lines takes a count, not '{value}'") from None


def _row(directory: Path, path: Path) -> Row:
    """Return the row ``stats`` reports for one live log."""
    data = path.read_bytes()
    name = path.name.removesuffix(".log")
    return Row(
        name=name,
        events=data.count(b"\n"),
        size=len(data),
        archives=len(store.archive_paths(directory, name)),
        last_ts=_last_ts(_last_line(data)),
    )


def _live_logs(directory: Path, name: str) -> Iterator[Path]:
    """Yield the live logs ``stats`` counts, in name order."""
    if not directory.is_dir():
        return
    for path in sorted(directory.iterdir(), key=lambda entry: entry.name):
        if not path.name.endswith(".log") or path.name.startswith("."):
            continue
        if not path.is_file():
            continue
        base = path.name.removesuffix(".log")
        if store.is_archive_shaped(base):
            continue
        if name and base != name:
            continue
        yield path


def _last_line(data: bytes) -> str:
    """Return the file's last line, or empty when it has none."""
    if not data:
        return ""
    lines = data.split(b"\n")
    if data.endswith(b"\n"):
        return lines[-2].decode("utf-8", errors="replace")
    return lines[-1].decode("utf-8", errors="replace")


def _last_ts(line: str) -> str:
    """Return ``line``'s ``ts`` as text, or an empty string when it is absent or false."""
    if not line:
        return ""
    event = _parse_line(line, Path("<log>"))
    if event is None:
        return ""
    value = event.get("ts")
    if isinstance(value, str):
        return value
    if value is None or value is False:
        return ""
    return _text(value)


def _keeps(event: Mapping[str, JSON], *, since: str, kind: str, harness: str) -> bool:
    """Return whether ``event`` passes the three show filters."""
    if since:
        timestamp = event.get("ts")
        if not isinstance(timestamp, str) or timestamp < since:
            return False
    return _matches(event.get("kind"), kind) and _matches(event.get("harness"), harness)


def _matches(value: JSON, wanted: str) -> bool:
    """Return whether ``value`` equals ``wanted``, treating null and false as empty."""
    if not wanted:
        return True
    if value is None or value is False:
        return wanted == ""
    return isinstance(value, str) and value == wanted


def _render(event: Mapping[str, JSON]) -> str:
    """Return one text line: timestamp, kind, id, decision, and summary, tab separated."""
    fields = (
        _display(event.get("ts"), _MISSING),
        _display(event.get("kind"), _MISSING),
        _display(event.get("id"), _MISSING),
        _display(event.get("decision"), _MISSING),
        _display(event.get("summary"), ""),
    )
    return "\t".join(_tsv(field) for field in fields) + "\n"


def _display(value: JSON, default: str) -> str:
    """Return ``value`` as text, or ``default`` when it is null or false."""
    if value is None or value is False:
        return default
    return _text(value)


def _text(value: JSON) -> str:
    """Return ``value`` as field text: strings verbatim, other values as compact JSON."""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _tsv(text: str) -> str:
    """Escape one field for a tab-separated line."""
    return (
        text.replace("\\", "\\\\")
        .replace("\t", "\\t")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
    )
