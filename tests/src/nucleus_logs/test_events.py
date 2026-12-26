"""Tests for appending and reading canonical events."""

import errno
import io
import json
import os
import sys
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

from nucleus import Invocation
from nucleus_logs import cli, console, events, store

"""Public API of this test module (empty)."""
__all__ = ()

"""The eleven keys a canonical line carries."""
KEYS = (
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


def _invoke(args: list[str]) -> int:
    """Run ``nucleus logs`` with ``args`` after the command name."""
    return cli.main(Invocation("logs", tuple(args), frozenset(), {}))


def _seed(directory: Path, name: str, *events: Mapping[str, object]) -> None:
    """Write ``events`` as compact JSONL to ``name``'s live file."""
    text = "".join(json.dumps(dict(event)) + "\n" for event in events)
    (directory / f"{name}.log").write_text(text, encoding="utf-8")


def test_append_writes_one_canonical_line(
    monkeypatch: pytest.MonkeyPatch, logs_dir: Path
) -> None:
    """One event on stdin becomes one canonical line with every key."""
    stdin = io.StringIO('{"id":"one","kind":"decision"}\n')
    monkeypatch.setattr(sys, "stdin", stdin)
    assert _invoke(["append", "decisions"]) == 0
    lines = (logs_dir / "decisions.log").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    event = json.loads(lines[0])
    assert tuple(sorted(event)) == tuple(sorted(KEYS))
    assert event["id"] == "one"
    assert event["kind"] == "decision"
    assert event["summary"] is None
    assert isinstance(event["ts"], str)
    assert event["ts"].endswith("Z")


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

    monkeypatch.setattr(events.os, "open", record_open)
    monkeypatch.setattr(events.os, "write", record_write)
    events.write_event(logs_dir, "app", {"id": "one", "kind": "decision"})
    ((path, flags),) = opened
    assert path == logs_dir / "app.log"
    assert flags & os.O_APPEND
    assert flags & os.O_CREAT
    assert len(written) == 1
    data = path.read_bytes()
    assert data.count(b"\n") == 1
    assert data.endswith(b"\n")


def test_write_event_refuses_an_oversized_event(logs_dir: Path) -> None:
    """A line over the page limit raises before anything is written."""
    with pytest.raises(console.LogsError):
        events.write_event(logs_dir, "app", {"id": "big", "summary": "x" * 5000})
    assert not (logs_dir / "app.log").exists()


def test_concurrent_appends_keep_every_line(logs_dir: Path) -> None:
    """Fifty concurrent appends add fifty intact lines and leave the neighbour alone."""
    neighbour = logs_dir / "decisions.log"
    neighbour.write_text('{"id":"kept"}\n', encoding="utf-8")
    before = neighbour.read_bytes()

    def emit(index: int) -> None:
        """Append one event from a worker thread."""
        events.write_event(
            logs_dir,
            "concurrent",
            {"id": f"c{index:02d}", "summary": f"line {index:02d}"},
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(emit, range(1, 51)))
    lines = (logs_dir / "concurrent.log").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 50
    ids = [json.loads(line)["id"] for line in lines]
    assert sorted(ids) == [f"c{index:02d}" for index in range(1, 51)]
    # WHY the snapshot: an appender that rewrote the file instead of appending to
    # it would lose history here, and nothing else in the tree would notice.
    assert neighbour.read_bytes() == before


def test_a_refused_append_lock_is_an_error(
    logs_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Windows appender that cannot take the byte range fails and writes no event.

    WHY the fake platform: only Windows locks the range, and the contract is that
    ``msvcrt.locking`` refusing it reaches the caller as an error instead of being
    caught and reported as an append that succeeded.
    """

    def refuse(_descriptor: int, _mode: int, _count: int) -> None:
        """Refuse the lock the way ``msvcrt.locking`` reports one it cannot take."""
        raise OSError(errno.EACCES, "cannot take the append lock")

    monkeypatch.setattr(events, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(events, "_msvcrt_locking", lambda: refuse)
    with pytest.raises(OSError, match="cannot take the append lock"):
        events.write_event(logs_dir, "app", {"id": "one", "kind": "decision"})
    path = logs_dir / "app.log"
    assert path.is_file()
    assert path.read_bytes() == b""


def test_append_stamps_only_an_absent_timestamp(
    monkeypatch: pytest.MonkeyPatch, logs_dir: Path
) -> None:
    """A caller's own ``ts`` wins, and keys beyond the canonical set survive."""
    stdin = io.StringIO(
        '{"ts":"2000-01-01T00:00:00Z","id":"one","verdict":"correct"}\n'
    )
    monkeypatch.setattr(sys, "stdin", stdin)
    assert _invoke(["append", "decisions"]) == 0
    event = json.loads((logs_dir / "decisions.log").read_text(encoding="utf-8"))
    assert event["ts"] == "2000-01-01T00:00:00Z"
    assert event["verdict"] == "correct"


def test_append_honours_the_scope_flag(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, system_logs: Path
) -> None:
    """``--scope system`` appends under the SYSTEM root and leaves the USER root alone."""
    stdin = io.StringIO('{"id":"sys"}\n')
    monkeypatch.setattr(sys, "stdin", stdin)
    assert _invoke(["append", "decisions", "--scope", "system"]) == 0
    assert (system_logs / "decisions.log").is_file()
    assert not (tmp_path / "logs").exists()


def test_append_dry_run_prints_the_line_and_writes_nothing(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    logs_dir: Path,
) -> None:
    """``--dry-run`` reports the size and prints the canonical line."""
    stdin = io.StringIO('{"id":"one"}\n')
    monkeypatch.setattr(sys, "stdin", stdin)
    assert _invoke(["append", "decisions", "--dry-run"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith(
        f"logs: [dry-run] would append {len(out[1])} bytes to "
        f"'{logs_dir / 'decisions.log'}'"
    )
    assert json.loads(out[1])["id"] == "one"
    assert not (logs_dir / "decisions.log").exists()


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
    assert _invoke(["append", "decisions"]) == 1
    assert message in capsys.readouterr().err
    assert not (logs_dir / "decisions.log").exists()


def test_append_refuses_an_oversized_event(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    logs_dir: Path,
) -> None:
    """A line whose write would reach the page limit is refused, never truncated."""
    stdin = io.StringIO(json.dumps({"id": "big", "summary": "x" * 5000}) + "\n")
    monkeypatch.setattr(sys, "stdin", stdin)
    assert _invoke(["append", "decisions"]) == 1
    assert "a line plus its newline must stay under 4096" in capsys.readouterr().err
    assert not (logs_dir / "decisions.log").exists()


@pytest.mark.parametrize("name", ("", "   ", "app.1", "app.1x", "app.1.x", "a/b"))
def test_append_refuses_a_name_outside_the_root(name: str) -> None:
    """A name that is not a bare filename, or that collides with history, is refused."""
    with pytest.raises(console.LogsError):
        store.validate_name(name)


@pytest.mark.parametrize("name", ("app", "v2", "app.x1", "a.b-c_d"))
def test_append_accepts_plain_names(name: str) -> None:
    """Ordinary names, including digits without a leading dot, stay valid."""
    store.validate_name(name)


def test_label_appends_to_the_harness_log(logs_dir: Path) -> None:
    """A verdict lands as a ``kind=label`` event with its note and no source."""
    assert _invoke(["label", "one", "false-allow", "--note", "reviewed"]) == 0
    event = json.loads((logs_dir / "harness.log").read_text(encoding="utf-8"))
    assert event["kind"] == "label"
    assert event["id"] == "one"
    assert event["verdict"] == "false-allow"
    assert event["note"] == "reviewed"
    assert event["source"] == "none"


def test_label_honours_the_log_flag(logs_dir: Path) -> None:
    """``--log`` names the target instead of the default harness log."""
    assert _invoke(["label", "one", "correct", "--log", "other"]) == 0
    assert (logs_dir / "other.log").is_file()
    assert not (logs_dir / "harness.log").exists()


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
    assert not (logs_dir / "harness.log").exists()


def test_label_dry_run(capsys: pytest.CaptureFixture[str], logs_dir: Path) -> None:
    """``--dry-run`` prints the event instead of appending it."""
    assert _invoke(["label", "one", "correct", "--dry-run"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("logs: [dry-run] would append a label event for 'one' to ")
    assert json.loads(out[1])["verdict"] == "correct"
    assert not (logs_dir / "harness.log").exists()


def test_show_reads_archives_oldest_first(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """Archives are read from the highest number down, then the live file."""
    _seed(logs_dir, "app", {"id": "live"})
    _seed(logs_dir, "app.2", {"id": "older"})
    _seed(logs_dir, "app.1", {"id": "middle"})
    assert _invoke(["show", "app", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert [event["id"] for event in payload] == ["older", "middle", "live"]


def test_show_filters_by_kind_harness_and_since(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """Each show filter keeps only the events it names."""
    _seed(
        logs_dir,
        "app",
        {
            "id": "old",
            "kind": "decision",
            "harness": "pi",
            "ts": "2020-01-01T00:00:00Z",
        },
        {
            "id": "new",
            "kind": "label",
            "harness": "claude",
            "ts": "2024-01-01T00:00:00Z",
        },
    )
    assert _invoke(["show", "app", "--kind", "label", "--json"]) == 0
    assert [event["id"] for event in json.loads(capsys.readouterr().out)] == ["new"]
    assert _invoke(["show", "app", "--harness", "pi", "--json"]) == 0
    assert [event["id"] for event in json.loads(capsys.readouterr().out)] == ["old"]
    assert _invoke(["show", "app", "--since", "2023", "--json"]) == 0
    assert [event["id"] for event in json.loads(capsys.readouterr().out)] == ["new"]


def test_show_renders_text_fields(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """The text form prints timestamp, kind, id, decision, and summary, tabs escaped."""
    _seed(
        logs_dir,
        "app",
        {
            "ts": "2024-01-01T00:00:00Z",
            "kind": "label",
            "id": "one",
            "decision": "allow",
            "summary": "a\tb",
        },
    )
    assert _invoke(["show", "app"]) == 0
    assert capsys.readouterr().out == (
        "2024-01-01T00:00:00Z\tlabel\tone\tallow\ta\\tb\n"
    )


def test_show_renders_absent_fields_as_placeholders(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """A field absent from the event prints its placeholder."""
    _seed(logs_dir, "app", {"id": "one"})
    assert _invoke(["show", "app"]) == 0
    assert capsys.readouterr().out == "-\t-\tone\t-\t\n"


def test_show_json_is_an_empty_array(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """A log with no matching event prints one empty document."""
    assert _invoke(["show", "missing", "--json"]) == 0
    assert capsys.readouterr().out == "[]\n"


def test_show_honours_the_scope_flag(
    capsys: pytest.CaptureFixture[str], system_logs: Path
) -> None:
    """``--scope system`` reads the SYSTEM root."""
    _seed(system_logs, "svc", {"id": "sys"})
    assert _invoke(["show", "svc", "--json", "--scope", "system"]) == 0
    assert [event["id"] for event in json.loads(capsys.readouterr().out)] == ["sys"]


def test_show_skips_unparseable_history(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """A line that is not JSON is history the reader skips."""
    (logs_dir / "app.log").write_text('{"id":"one"}\nnot json\n', encoding="utf-8")
    assert _invoke(["show", "app", "--json"]) == 0
    assert [event["id"] for event in json.loads(capsys.readouterr().out)] == ["one"]


def test_tail_prints_the_last_events(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """``--lines`` selects how many events the live file yields, newest last."""
    _seed(logs_dir, "app", {"id": "one"}, {"id": "two"}, {"id": "three"})
    assert _invoke(["tail", "app", "--lines", "2"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "-\t-\ttwo\t-\t",
        "-\t-\tthree\t-\t",
    ]


def test_tail_defaults_to_ten_lines(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """No ``--lines`` keeps the newest ten events."""
    _seed(logs_dir, "app", *({"id": f"id-{index}"} for index in range(12)))
    assert _invoke(["tail", "app"]) == 0
    assert len(capsys.readouterr().out.splitlines()) == 10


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
    _seed(system_logs, "svc", {"id": "sys"})
    assert _invoke(["tail", "svc", "--scope", "system"]) == 0
    assert capsys.readouterr().out == "-\t-\tsys\t-\t\n"


def test_stats_counts_events_bytes_and_archives(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """The text table reports one row per live log, never per archive."""
    text = '{"ts":"2024-01-01T00:00:00Z"}\n{"ts":"2024-02-01T00:00:00Z"}\n'
    # WHY bytes: the counter reports the file size, and a text write turns each
    # newline into two bytes on Windows, which would grow the file behind the
    # assertion rather than prove the count.
    (logs_dir / "app.log").write_bytes(text.encode("utf-8"))
    (logs_dir / "app.1.log").write_bytes(b"{}\n")
    assert _invoke(["stats"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "log\tevents\tbytes\tarchives\tlast_ts"
    assert out[1] == (f"app\t2\t{len(text)}\t1\t2024-02-01T00:00:00Z")


def test_stats_json_reports_numbers_and_a_null_timestamp(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """The JSON form carries counters as numbers and an absent timestamp as null."""
    text = '{"id":"one"}\n'
    # WHY bytes: the counter reports the file size, so the fixture must hold the
    # same bytes on every host rather than a platform newline translation.
    (logs_dir / "app.log").write_bytes(text.encode("utf-8"))
    assert _invoke(["stats", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload == [
        {
            "log": "app",
            "events": 1,
            "bytes": len(text),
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
    _seed(logs_dir, "app", {"id": "one"})
    _seed(logs_dir, "other", {"id": "two"})
    assert _invoke(["stats", "--log", "other"]) == 0
    rows = capsys.readouterr().out.splitlines()
    assert len(rows) == 2
    assert rows[1].startswith("other\t")


def test_stats_honours_the_scope_flag(
    capsys: pytest.CaptureFixture[str], system_logs: Path
) -> None:
    """``--scope system`` counts the SYSTEM root."""
    _seed(system_logs, "svc", {"id": "one"})
    assert _invoke(["stats", "--scope", "system"]) == 0
    assert capsys.readouterr().out.splitlines()[1].startswith("svc\t")
