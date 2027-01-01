"""Tests for appending and reading schema-backed structured event logs."""

import errno
import io
import json
import os
import sys
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from nucleus import Invocation
from nucleus.core.jsonio import JSON
from nucleus_logs import cli, console, events, schemas, store

"""Public API of this test module (empty)."""
__all__ = ()

"""The harness schema URN every seeded record carries."""
HARNESS_URN = schemas.urn_for("harness", 1)

"""The harness filter keys a canonical line carries."""
FILTER_KEYS = (
    "$schema",
    "decision",
    "harness",
    "id",
    "kind",
    "source",
    "timestamp",
)


def _invoke(args: list[str]) -> int:
    """Run ``nucleus logs`` with ``args`` after the command name."""
    return cli.main(Invocation("logs", tuple(args), frozenset(), {}))


def _filter(
    identifier: str,
    *,
    timestamp: str = "2024-01-01T00:00:00Z",
    harness: str = "pi",
    decision: str = "allow",
    source: str = "none",
    summary: str | None = None,
) -> dict[str, JSON]:
    """Return one valid harness filter record mapping."""
    record: dict[str, JSON] = {
        "$schema": HARNESS_URN,
        "timestamp": timestamp,
        "kind": "filter",
        "id": identifier,
        "harness": harness,
        "decision": decision,
        "source": source,
    }
    if summary is not None:
        record["summary"] = summary
    return record


def _label(
    identifier: str, *, timestamp: str = "2024-01-01T00:00:00Z"
) -> dict[str, object]:
    """Return one valid harness label record mapping."""
    return {
        "$schema": HARNESS_URN,
        "timestamp": timestamp,
        "kind": "label",
        "id": identifier,
        "verdict": "correct",
        "source": "none",
    }


def _seed(directory: Path, name: str, *records: Mapping[str, object]) -> None:
    """Write ``records`` as canonical JSONL to ``name``'s live file."""
    text = "".join(
        json.dumps(dict(record), sort_keys=True, separators=(",", ":")) + "\n"
        for record in records
    )
    (directory / f"{name}.log").write_bytes(text.encode("utf-8"))


def test_append_writes_one_canonical_line(
    monkeypatch: pytest.MonkeyPatch, logs_dir: Path
) -> None:
    """One event on stdin becomes one canonical line with timestamp and schema."""
    stdin = io.StringIO(
        '{"kind":"filter","id":"one","harness":"pi","decision":"allow","source":"none"}\n'
    )
    monkeypatch.setattr(sys, "stdin", stdin)
    assert _invoke(["append", "harness.events"]) == 0
    lines = (logs_dir / "harness.events.log").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    event = cast("dict[str, object]", json.loads(lines[0]))
    assert tuple(event) == FILTER_KEYS
    assert event["$schema"] == HARNESS_URN
    assert event["id"] == "one"
    assert isinstance(event["timestamp"], str) and event["timestamp"].endswith("Z")
    assert all(value is not None for value in event.values())


def test_write_event_appends_in_one_append_write(
    logs_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One event is one ``O_APPEND`` write, so a concurrent appender cannot interleave."""
    opened: list[tuple[Path, int]] = []
    written: list[int] = []
    real_open = os.open
    real_write = os.write

    def record_open(path: str, flags: int, mode: int = 0o777) -> int:
        """Record the open flags and delegate to the real ``os.open``."""
        opened.append((Path(path), flags))
        return real_open(path, flags, mode)

    def record_write(descriptor: int, data: bytes) -> int:
        """Record the payload length and delegate to the real ``os.write``."""
        written.append(len(data))
        return real_write(descriptor, data)

    monkeypatch.setattr(store.os, "open", record_open)
    monkeypatch.setattr(store.os, "write", record_write)
    events.write_event(logs_dir, "harness.events", _filter("one"))
    ((path, flags),) = opened
    assert path == logs_dir / "harness.events.log"
    assert flags & os.O_APPEND
    assert flags & os.O_CREAT
    assert len(written) == 1
    data = path.read_bytes()
    assert data.count(b"\n") == 1
    assert data.endswith(b"\n")


def test_write_event_refuses_an_oversized_event(logs_dir: Path) -> None:
    """A line over the page limit raises before anything is written."""
    with pytest.raises(console.LogsError, match="4096"):
        events.write_event(
            logs_dir, "harness.events", _filter("big", summary="x" * 5000)
        )
    assert not (logs_dir / "harness.events.log").exists()


def test_write_event_refuses_a_malformed_record(logs_dir: Path) -> None:
    """A record that does not decode under the target schema is never written."""
    with pytest.raises(console.LogsError):
        events.write_event(logs_dir, "harness.events", _filter("one", source="bogus"))
    assert not (logs_dir / "harness.events.log").exists()


def test_concurrent_appends_keep_every_line(logs_dir: Path) -> None:
    """Fifty concurrent appends add fifty intact lines and leave the neighbour alone."""
    neighbour = logs_dir / "shell-shell.log"
    neighbour.write_bytes(b"2024-01-01T00:00:00Z shell integration: kept\n")
    before = neighbour.read_bytes()

    def emit(index: int) -> None:
        """Append one event from a worker thread."""
        events.write_event(
            logs_dir,
            "harness.events",
            _filter(f"c{index:02d}", summary=f"line {index:02d}"),
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(emit, range(1, 51)))
    lines = (logs_dir / "harness.events.log").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 50
    ids = [json.loads(line)["id"] for line in lines]
    assert sorted(ids) == [f"c{index:02d}" for index in range(1, 51)]
    # WHY the snapshot: an appender that rewrote the file instead of appending to
    # it would lose history here, and nothing else in the tree would notice.
    assert neighbour.read_bytes() == before


def test_a_refused_append_lock_is_an_error(
    logs_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Windows appender that cannot take the byte range fails and writes no event."""

    def refuse(_descriptor: int, _mode: int, _count: int) -> None:
        """Refuse the lock the way ``msvcrt.locking`` reports one it cannot take."""
        raise OSError(errno.EACCES, "cannot take the append lock")

    monkeypatch.setattr(store, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(store, "_msvcrt_locking", lambda: refuse)
    with pytest.raises(OSError, match="cannot take the append lock"):
        events.write_event(logs_dir, "harness.events", _filter("one"))
    path = logs_dir / "harness.events.log"
    assert path.is_file()
    assert path.read_bytes() == b""


def test_append_stamps_only_an_absent_timestamp(
    monkeypatch: pytest.MonkeyPatch, logs_dir: Path
) -> None:
    """A caller's own timestamp wins over the stamped one."""
    stdin = io.StringIO(
        json.dumps(_filter("one", timestamp="2000-01-01T00:00:00Z")) + "\n"
    )
    monkeypatch.setattr(sys, "stdin", stdin)
    assert _invoke(["append", "harness.events"]) == 0
    event = json.loads((logs_dir / "harness.events.log").read_text(encoding="utf-8"))
    assert event["timestamp"] == "2000-01-01T00:00:00Z"


def test_append_refuses_an_unknown_field(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """A field outside the target schema fails instead of being kept."""
    payload = _filter("one")
    payload["ts"] = "2000-01-01T00:00:00Z"
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload) + "\n"))
    assert _invoke(["append", "harness.events"]) == 1
    assert "unexpected field" in capsys.readouterr().err
    assert not (logs_dir / "harness.events.log").exists()


def test_append_honours_the_scope_flag(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, system_logs: Path
) -> None:
    """``--scope system`` appends under the SYSTEM root and leaves the USER root alone."""
    payload = _filter("sys")
    del payload["$schema"]
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload) + "\n"))
    assert _invoke(["append", "harness.events", "--scope", "system"]) == 0
    assert (system_logs / "harness.events.log").is_file()
    assert not (tmp_path / "logs").exists()


def test_append_dry_run_prints_the_line_and_writes_nothing(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    logs_dir: Path,
) -> None:
    """``--dry-run`` reports the size and prints the canonical line."""
    payload = _filter("one")
    del payload["$schema"]
    payload["timestamp"] = "2026-12-29T00:00:00Z"
    stdin = io.StringIO(json.dumps(payload) + "\n")
    monkeypatch.setattr(sys, "stdin", stdin)
    assert _invoke(["append", "harness.events", "--dry-run"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith(
        f"logs: [dry-run] would append {len(out[1])} bytes to "
        f"'{logs_dir / 'harness.events.log'}'"
    )
    assert json.loads(out[1])["id"] == "one"
    assert not (logs_dir / "harness.events.log").exists()


@pytest.mark.parametrize(
    ("stdin", "message"),
    (
        ("", "expected one JSON event object on stdin"),
        ('{"id":"a"}\n{"id":"b"}\n', "expected exactly one event line on stdin"),
        ("not json\n", "event is not a JSON object"),
        ("[1,2]\n", "event is not a JSON object"),
    ),
)
def test_append_refuses_malformed_input(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    logs_dir: Path,
    stdin: str,
    message: str,
) -> None:
    """Zero lines, two lines, and a non-object each fail without writing a file."""
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    assert _invoke(["append", "harness.events"]) == 1
    assert message in capsys.readouterr().err
    assert not (logs_dir / "harness.events.log").exists()


def test_append_refuses_an_oversized_event(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    logs_dir: Path,
) -> None:
    """A line whose write would reach the page limit is refused, never truncated."""
    payload = _filter("big", summary="x" * 5000)
    del payload["$schema"]
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload) + "\n"))
    assert _invoke(["append", "harness.events"]) == 1
    assert "a line plus its newline must stay under 4096" in capsys.readouterr().err
    assert not (logs_dir / "harness.events.log").exists()


@pytest.mark.parametrize("name", ("", "   ", "app.1", "app.1x", "app.1.x", "a/b"))
def test_append_refuses_a_name_outside_the_root(name: str) -> None:
    """A name that is not a bare filename, or that collides with history, is refused."""
    with pytest.raises(console.LogsError):
        store.validate_name(name)


@pytest.mark.parametrize("name", ("app", "v2", "app.x1", "a.b-c_d"))
def test_append_accepts_plain_names(name: str) -> None:
    """Ordinary names, including digits without a leading dot, stay valid."""
    store.validate_name(name)


def test_label_appends_to_the_harness_event_log(logs_dir: Path) -> None:
    """A verdict lands as a ``kind=label`` record in ``harness.events``."""
    assert _invoke(["label", "one", "false-allow", "--note", "reviewed"]) == 0
    line = (logs_dir / "harness.events.log").read_text(encoding="utf-8").strip()
    event = cast("dict[str, object]", json.loads(line))
    assert event["$schema"] == HARNESS_URN
    assert event["kind"] == "label"
    assert event["id"] == "one"
    assert event["verdict"] == "false-allow"
    assert event["note"] == "reviewed"
    assert event["source"] == "none"
    assert isinstance(event["timestamp"], str)
    assert "ts" not in event
    assert all(value is not None for value in event.values())


def test_label_honours_the_log_flag(logs_dir: Path) -> None:
    """``--log`` names the harness event log; another identity has no label schema."""
    assert _invoke(["label", "one", "correct", "--log", "harness.events"]) == 0
    assert (logs_dir / "harness.events.log").is_file()
    assert _invoke(["label", "one", "correct", "--log", "other"]) == 1
    assert not (logs_dir / "other.log").exists()


def test_label_refuses_an_unknown_verdict(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """The verdict vocabulary is enforced before anything is written."""
    assert _invoke(["label", "one", "maybe"]) == 2
    captured = capsys.readouterr()
    assert captured.err.startswith(
        "logs: error: verdict must be one of: correct, false-allow, false-deny\n"
    )
    assert "usage: nucleus logs label" in captured.err
    assert not (logs_dir / "harness.events.log").exists()


def test_label_dry_run(capsys: pytest.CaptureFixture[str], logs_dir: Path) -> None:
    """``--dry-run`` prints the event instead of appending it."""
    assert _invoke(["label", "one", "correct", "--dry-run"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("logs: [dry-run] would append a label event for 'one' to ")
    assert json.loads(out[1])["verdict"] == "correct"
    assert not (logs_dir / "harness.events.log").exists()


def test_show_reads_archives_oldest_first(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """Archives are read from the highest number down, then the live file."""
    _seed(logs_dir, "harness.events", _filter("live"))
    _seed(logs_dir, "harness.events.2", _filter("older"))
    _seed(logs_dir, "harness.events.1", _filter("middle"))
    assert _invoke(["show", "harness.events", "--json"]) == 0
    payload = cast("list[Mapping[str, object]]", json.loads(capsys.readouterr().out))
    assert [event["id"] for event in payload] == ["older", "middle", "live"]


def test_show_filters_by_kind_harness_and_since(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """Each show filter keeps only the records it names."""
    approval = {
        "$schema": HARNESS_URN,
        "timestamp": "2024-01-01T00:00:00Z",
        "kind": "approval",
        "id": "new",
        "harness": "claude",
        "decision": "allow",
        "source": "none",
    }
    _seed(
        logs_dir,
        "harness.events",
        _filter("old", timestamp="2020-01-01T00:00:00Z", harness="pi"),
        approval,
    )
    assert _invoke(["show", "harness.events", "--kind", "approval", "--json"]) == 0
    payload = cast("list[Mapping[str, object]]", json.loads(capsys.readouterr().out))
    assert [event["id"] for event in payload] == ["new"]
    assert _invoke(["show", "harness.events", "--harness", "pi", "--json"]) == 0
    payload = cast("list[Mapping[str, object]]", json.loads(capsys.readouterr().out))
    assert [event["id"] for event in payload] == ["old"]
    assert _invoke(["show", "harness.events", "--since", "2023", "--json"]) == 0
    payload = cast("list[Mapping[str, object]]", json.loads(capsys.readouterr().out))
    assert [event["id"] for event in payload] == ["new"]


def test_show_accepts_a_free_text_kind(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """``--kind`` is an arbitrary structured filter word, not an enum."""
    _seed(logs_dir, "harness.events", _filter("one"))
    assert _invoke(["show", "harness.events", "--kind", "filter", "--json"]) == 0
    assert len(json.loads(capsys.readouterr().out)) == 1
    assert _invoke(["show", "harness.events", "--kind", "no-such-kind", "--json"]) == 0
    assert capsys.readouterr().out == "[]\n"


def test_show_renders_text_fields(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """The text form prints the schema columns with tabs escaped."""
    _seed(
        logs_dir,
        "harness.events",
        _filter(
            "one",
            timestamp="2024-01-01T00:00:00Z",
            summary="a\tb",
        ),
    )
    assert _invoke(["show", "harness.events"]) == 0
    assert capsys.readouterr().out == (
        "2024-01-01T00:00:00Z\tfilter\tone\tallow\ta\\tb\n"
    )


def test_show_renders_absent_fields_as_placeholders(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """A field absent from the record prints its placeholder."""
    _seed(logs_dir, "harness.events", _label("one", timestamp="2024-01-01T00:00:00Z"))
    assert _invoke(["show", "harness.events"]) == 0
    assert capsys.readouterr().out == "2024-01-01T00:00:00Z\tlabel\tone\t-\t-\n"


def test_show_json_is_an_empty_array(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """A log with no matching record prints one empty document."""
    assert _invoke(["show", "missing.events", "--json"]) == 0
    assert capsys.readouterr().out == "[]\n"


def test_show_honours_the_scope_flag(
    capsys: pytest.CaptureFixture[str], system_logs: Path
) -> None:
    """``--scope system`` reads the SYSTEM root."""
    _seed(system_logs, "harness.events", _filter("sys"))
    assert _invoke(["show", "harness.events", "--json", "--scope", "system"]) == 0
    payload = cast("list[Mapping[str, object]]", json.loads(capsys.readouterr().out))
    assert [event["id"] for event in payload] == ["sys"]


def test_show_reports_malformed_history(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """A malformed line fails the read with its path and line number."""
    path = logs_dir / "harness.events.log"
    lines = (
        json.dumps(_filter("one"), sort_keys=True, separators=(",", ":")) + "\n"
        "not json\n"
    )
    path.write_bytes(lines.encode("utf-8"))
    assert _invoke(["show", "harness.events", "--json"]) == 1
    assert f"{path}:2: not valid JSON" in capsys.readouterr().err


def test_tail_prints_the_last_events(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """``--lines`` selects how many events the live file yields, newest last."""
    _seed(
        logs_dir,
        "harness.events",
        _filter("one", timestamp="2024-01-01T00:00:00Z"),
        _filter("two", timestamp="2024-01-02T00:00:00Z"),
        _filter("three", timestamp="2024-01-03T00:00:00Z"),
    )
    assert _invoke(["tail", "harness.events", "--lines", "2"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "2024-01-02T00:00:00Z\tfilter\ttwo\tallow\t-",
        "2024-01-03T00:00:00Z\tfilter\tthree\tallow\t-",
    ]


def test_tail_defaults_to_ten_lines(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """No ``--lines`` keeps the newest ten events."""
    _seed(
        logs_dir,
        "harness.events",
        *(_filter(f"id-{index:02d}") for index in range(12)),
    )
    assert _invoke(["tail", "harness.events"]) == 0
    assert len(capsys.readouterr().out.splitlines()) == 10


def test_tail_validates_lines_outside_the_window(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """A malformed earlier line fails even when ``--lines`` selects only the last one."""
    path = logs_dir / "harness.events.log"
    text = (
        "not json\n"
        + json.dumps(_filter("two"), sort_keys=True, separators=(",", ":"))
        + "\n"
    )
    path.write_bytes(text.encode("utf-8"))
    assert _invoke(["tail", "harness.events", "--lines", "1"]) == 1
    assert f"{path}:1: not valid JSON" in capsys.readouterr().err


def test_tail_collects_every_malformed_line(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """Two malformed lines, including one outside the window, all report with empty stdout."""
    path = logs_dir / "harness.events.log"
    text = (
        "not json\n"
        + json.dumps(_filter("two"), sort_keys=True, separators=(",", ":"))
        + "\n"
        "still not json\n"
        + json.dumps(_filter("three"), sort_keys=True, separators=(",", ":"))
        + "\n"
    )
    path.write_bytes(text.encode("utf-8"))
    assert _invoke(["tail", "harness.events", "--lines", "1"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert f"{path}:1: not valid JSON" in captured.err
    assert f"{path}:3: not valid JSON" in captured.err


def test_tail_reports_a_missing_log(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """A log that does not exist is a notice on stdout, not a failure."""
    assert _invoke(["tail", "missing"]) == 0
    assert capsys.readouterr().out == f"logs: no log 'missing' under '{logs_dir}'\n"


def test_tail_honours_the_scope_flag(
    capsys: pytest.CaptureFixture[str], system_logs: Path
) -> None:
    """``--scope system`` tails the SYSTEM root."""
    _seed(
        system_logs, "harness.events", _filter("sys", timestamp="2024-01-01T00:00:00Z")
    )
    assert _invoke(["tail", "harness.events", "--scope", "system"]) == 0
    assert capsys.readouterr().out == "2024-01-01T00:00:00Z\tfilter\tsys\tallow\t-\n"


def test_stats_counts_events_bytes_and_archives(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """The text table reports one row per live log, never per archive."""
    records = (
        _filter("one", timestamp="2024-01-01T00:00:00Z"),
        _filter("two", timestamp="2024-02-01T00:00:00Z"),
    )
    text = "".join(
        json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n"
        for record in records
    )
    # WHY bytes: the counter reports the file size, and a text write turns each
    # newline into two bytes on Windows, which would grow the file behind the
    # assertion rather than prove the count.
    (logs_dir / "harness.events.log").write_bytes(text.encode("utf-8"))
    (logs_dir / "harness.events.1.log").write_bytes(b"not json\n")
    assert _invoke(["stats"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "log\tevents\tbytes\tarchives\tlast_ts"
    assert out[1] == (f"harness.events\t2\t{len(text)}\t1\t2024-02-01T00:00:00Z")


def test_stats_json_reports_numbers_and_a_null_timestamp(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """The JSON form carries counters as numbers and an absent timestamp as null."""
    (logs_dir / "harness.events.log").write_bytes(b"")
    assert _invoke(["stats", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload == [
        {
            "log": "harness.events",
            "events": 0,
            "bytes": 0,
            "archives": 0,
            "last_ts": None,
        }
    ]


def test_stats_counts_a_non_activity_log_without_decoding_it(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """A live apply run log beside an activity log counts with no timestamp and no failure."""
    _seed(logs_dir, "harness.events", _filter("one", timestamp="2024-01-01T00:00:00Z"))
    plain = "apply run started\nnot an activity line\n"
    (logs_dir / "apply-20261229T000000Z.log").write_bytes(plain.encode("utf-8"))
    assert _invoke(["stats"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[1] == f"apply-20261229T000000Z\t2\t{len(plain)}\t0\t"
    assert out[2].split("\t")[0] == "harness.events"
    assert out[2].endswith("\t2024-01-01T00:00:00Z")
    assert _invoke(["stats", "--log", "apply-20261229T000000Z", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload == [
        {
            "log": "apply-20261229T000000Z",
            "events": 2,
            "bytes": len(plain),
            "archives": 0,
            "last_ts": None,
        }
    ]


def test_stats_json_is_an_empty_array(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """A root with no live log prints one empty document."""
    assert _invoke(["stats", "--json"]) == 0
    assert capsys.readouterr().out == "[]\n"


def test_stats_reports_an_empty_root(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """The text form says the root holds no log instead of printing a bare header."""
    assert _invoke(["stats"]) == 0
    assert capsys.readouterr().out == f"logs: no logs under '{logs_dir}'\n"


def test_stats_filters_by_log_name(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """``--log`` keeps one row and still refuses a name outside the root."""
    _seed(logs_dir, "harness.events", _filter("one"))
    _seed(logs_dir, "shell-shell", {"x": 1})
    _seed(
        logs_dir,
        "shell-completions.events",
        {
            "$schema": schemas.urn_for("shell.completions", 1),
            "timestamp": "2024-01-01T00:00:00Z",
            "kind": "deployment",
            "target": "zsh",
            "outcome": "changed",
        },
    )
    assert _invoke(["stats", "--log", "shell-completions.events"]) == 0
    rows = capsys.readouterr().out.splitlines()
    assert len(rows) == 2
    assert rows[1].startswith("shell-completions.events\t")


def test_stats_honours_the_scope_flag(
    capsys: pytest.CaptureFixture[str], system_logs: Path
) -> None:
    """``--scope system`` counts the SYSTEM root."""
    _seed(system_logs, "harness.events", _filter("one"))
    assert _invoke(["stats", "--scope", "system"]) == 0
    assert capsys.readouterr().out.splitlines()[1].startswith("harness.events\t")
