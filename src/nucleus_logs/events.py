"""Schema-backed event logs and plain activity logs: both are read and counted here.

A live log is either a structured ``.events`` log, decoded through
:mod:`nucleus_logs.activity`, or a plain activity log decoded as exact F1 lines.
Only structured events are appended here; a plain activity log is appended
through :mod:`nucleus_logs.activity`. Every malformed line fails the read with
``<path>:<line>: <reason>``; no parser branch silently skips it.
"""

import gzip
import json
import sys
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO, cast

from nucleus.core.jsonio import JSON
from nucleus_logs import activity, console, context, schemas, store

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

"""A single append write of at most one page cannot interleave with a concurrent
appender, so an event is refused once its line plus its newline reaches this size."""
MAX_EVENT_BYTES = activity.MAX_EVENT_BYTES

"""The log a label event lands in; gate decisions live there."""
LABEL_LOG = "harness.events"

"""The verdict vocabulary the gate review reads back."""
VERDICTS = ("correct", "false-allow", "false-deny")

"""The marker that separates structured event logs from plain activity logs."""
_EVENT_SUFFIX = ".events"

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
    parsed = _parse_event(_read_event(stdin))
    mapping = dict(parsed)
    if "timestamp" not in mapping:
        mapping["timestamp"] = activity._now()
    line = _canonical_line(name, mapping)
    size = _event_bytes(line)
    _check_size(size)
    store.validate_name(name)
    path = store.live_path(directory, name)
    if dry_run:
        console.dry_run(f"would append {size} bytes to '{path}'")
        sys.stdout.write(line + "\n")
        return
    store.append_line(directory, name, line)


def write_event(
    directory: Path,
    name: str,
    event: Mapping[str, JSON],
) -> None:
    """Append one already-built event mapping to ``name``, canonicalized and validated."""
    store.validate_name(name)
    line = _canonical_line(name, event)
    _check_size(_event_bytes(line))
    store.append_line(directory, name, line)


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
    record = activity.HarnessLabel(
        timestamp=activity._now(),
        id=log_id,
        verdict=verdict,
        source="none",
        note=note or None,
    )
    line = _canonical_line(target, record.to_mapping())
    _check_size(_event_bytes(line))
    directory = context.scope_dir("user")
    path = store.live_path(directory, target)
    if dry_run:
        console.dry_run(f"would append a label event for '{log_id}' to '{path}'")
        sys.stdout.write(line + "\n")
        return
    store.append_line(directory, target, line)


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
    if _is_event_log(name):
        records = _read_events(directory, name)
        selected = [
            record
            for record in records
            if _keeps_event(
                record.to_mapping(), since=since, kind=kind, harness=harness
            )
        ]
        if as_json:
            _write_json([record.to_mapping() for record in selected])
            return
        for record in selected:
            sys.stdout.write(_render_event(record))
        return
    records = _read_plain(directory, name)
    selected = [
        (line, record)
        for line, record in records
        if not since or record.timestamp >= since
    ]
    if as_json:
        _write_json([record.to_mapping() for _line, record in selected])
        return
    for line, _record in selected:
        sys.stdout.write(line + "\n")


def tail(directory: Path, name: str, *, count: str) -> None:
    """Print the last ``count`` events from the live file."""
    path = store.live_path(directory, name)
    if not path.is_file():
        console.say(f"no log '{name}' under '{directory}'")
        return
    limit = _count(count)
    lines = _lines(_read_stream(path))
    diagnostics: list[str] = []
    if _is_event_log(name):
        records = _decode_event_lines(name, path, lines, diagnostics)
        if diagnostics:
            raise console.LogsError("\n".join(diagnostics))
        for record in _window(records, limit):
            sys.stdout.write(_render_event(record))
        return
    pairs = _decode_plain_lines(name, path, lines, diagnostics)
    if diagnostics:
        raise console.LogsError("\n".join(diagnostics))
    for line, _record in _window(pairs, limit):
        sys.stdout.write(line + "\n")


def stats(directory: Path, *, name: str, as_json: bool) -> None:
    """Count events, bytes, and archives per live log under ``directory``."""
    rows: list[Row] = []
    diagnostics: list[str] = []
    for path in _live_logs(directory, name):
        base = path.name.removesuffix(".log")
        data = path.read_bytes()
        last_ts = ""
        if _is_activity_log(base):
            lines = _lines(data.decode("utf-8", errors="replace"))
            decoded = _decode_file_lines(base, path, lines, diagnostics)
            last_ts = decoded[-1].timestamp if decoded else ""
        rows.append(
            Row(
                name=base,
                events=data.count(b"\n"),
                size=len(data),
                archives=len(store.archive_paths(directory, base)),
                last_ts=last_ts,
            )
        )
    if diagnostics:
        raise console.LogsError("\n".join(diagnostics))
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
        _write_json(payload)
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


def _parse_event(raw: str) -> Mapping[str, JSON]:
    """Parse ``raw`` as one JSON object, refusing anything else."""
    try:
        parsed: object = json.loads(raw)
    except ValueError:
        raise console.LogsError("event is not a JSON object") from None
    if not isinstance(parsed, Mapping):
        raise console.LogsError("event is not a JSON object")
    # WHY the cast: a JSON object's keys are strings, and the check above proved
    # this value is a mapping rather than an array or scalar.
    return cast("Mapping[str, JSON]", parsed)


def _canonical_line(log_name: str, mapping: Mapping[str, JSON]) -> str:
    """Return the validated canonical line a mapping decodes to under ``log_name``."""
    raw = _serialize(dict(mapping))
    record = activity.decode_line(log_name, raw, path=log_name, line_number=1)
    return _serialize(record.to_mapping())


def _serialize(event: Mapping[str, JSON]) -> str:
    """Return ``event`` as one compact line with sorted keys."""
    return json.dumps(
        dict(event), ensure_ascii=False, separators=(",", ":"), sort_keys=True
    )


def _write_json(payload: JSON) -> None:
    """Write one indented JSON document to stdout."""
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def _check_size(size: int) -> None:
    """Refuse a line whose write would reach the page limit once its newline is added."""
    if size + 1 >= MAX_EVENT_BYTES:
        raise console.LogsError(
            f"event is {size} bytes; a line plus its newline must stay under "
            f"{MAX_EVENT_BYTES}"
        )


def _event_bytes(line: str) -> int:
    """Return the byte length of one event line without its newline."""
    return len(line.encode())


def _is_event_log(name: str) -> bool:
    """Return whether ``name`` is a structured event log identity."""
    return name.endswith(_EVENT_SUFFIX)


def _is_activity_log(name: str) -> bool:
    """Return whether ``name`` is a registered activity log identity."""
    return (
        schemas.expected_schema_for_log(name) is not None
        or schemas.integration_for_log(name) is not None
    )


def _paths(directory: Path, name: str) -> tuple[Path, ...]:
    """Return ``name``'s archive files and live file, oldest archive first."""
    paths = list(store.archive_paths(directory, name))
    live = store.live_path(directory, name)
    if live.is_file():
        paths.append(live)
    return tuple(paths)


def _read_events(directory: Path, name: str) -> list[activity.ActivityRecord]:
    """Read and validate every structured record for ``name`` across its files."""
    records: list[activity.ActivityRecord] = []
    diagnostics: list[str] = []
    for path in _paths(directory, name):
        lines = _lines(_read_stream(path))
        decoded = _decode_event_lines(name, path, lines, diagnostics)
        records.extend(decoded)
    if diagnostics:
        raise console.LogsError("\n".join(diagnostics))
    return records


def _read_plain(directory: Path, name: str) -> list[tuple[str, activity.PlainRecord]]:
    """Read and validate every plain line for ``name`` across its files."""
    pairs: list[tuple[str, activity.PlainRecord]] = []
    diagnostics: list[str] = []
    for path in _paths(directory, name):
        lines = _lines(_read_stream(path))
        decoded = _decode_plain_lines(name, path, lines, diagnostics)
        pairs.extend(decoded)
    if diagnostics:
        raise console.LogsError("\n".join(diagnostics))
    return pairs


def _decode_event_lines(
    log_name: str,
    path: Path,
    lines: Iterable[str],
    diagnostics: list[str] | None = None,
) -> list[activity.ActivityRecord]:
    """Decode event lines, collecting every malformed diagnostic when supplied."""
    records: list[activity.ActivityRecord] = []
    for number, line in enumerate(lines, start=1):
        try:
            records.append(
                activity.decode_line(log_name, line, path=str(path), line_number=number)
            )
        except console.LogsError as error:
            if diagnostics is None:
                raise
            diagnostics.append(str(error))
    return records


def _decode_plain_lines(
    log_name: str,
    path: Path,
    lines: Iterable[str],
    diagnostics: list[str] | None = None,
) -> list[tuple[str, activity.PlainRecord]]:
    """Decode plain activity lines, collecting every malformed diagnostic."""
    pairs: list[tuple[str, activity.PlainRecord]] = []
    for number, line in enumerate(lines, start=1):
        try:
            records = activity.decode_plain(
                log_name, line, path=str(path), line_number=number
            )
        except console.LogsError as error:
            if diagnostics is None:
                raise
            diagnostics.append(str(error))
        else:
            pairs.append((line, records))
    return pairs


def _decode_file_lines(
    log_name: str,
    path: Path,
    lines: Iterable[str],
    diagnostics: list[str],
) -> list[activity.ActivityRecord | activity.PlainRecord]:
    """Decode one live file by its log shape, collecting malformed diagnostics."""
    if _is_event_log(log_name):
        typed: list[activity.ActivityRecord | activity.PlainRecord] = list(
            _decode_event_lines(log_name, path, lines, diagnostics)
        )
        return typed
    return [
        record
        for _line, record in _decode_plain_lines(log_name, path, lines, diagnostics)
    ]


def _read_stream(path: Path) -> str:
    """Return the text one archive or live file holds."""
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


def _window[T](lines: Iterable[T], limit: int) -> Iterable[T]:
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


def _keeps_event(
    event: Mapping[str, JSON], *, since: str, kind: str, harness: str
) -> bool:
    """Return whether an event mapping passes the three show filters."""
    if since:
        timestamp = event.get("timestamp")
        if not isinstance(timestamp, str) or timestamp < since:
            return False
    if kind and event.get("kind") != kind:
        return False
    return not (harness and event.get("harness") != harness)


def _render_event(record: activity.ActivityRecord) -> str:
    """Return one text line carrying the schema variant's render columns."""
    columns = schemas.render_columns(record.SCHEMA_ID)[record.kind]
    mapping = record.to_mapping()
    fields = [_display(mapping.get(column), _MISSING) for column in columns]
    return "\t".join(_tsv(field) for field in fields) + "\n"


def _display(value: JSON | None, default: str) -> str:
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
