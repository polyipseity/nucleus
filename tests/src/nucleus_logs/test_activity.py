"""Tests for typed activity records, plain lines, decoding, and the reporter."""

import json
from collections.abc import Mapping
from pathlib import Path
from typing import cast

import pytest

from nucleus import Invocation
from nucleus_logs import activity, cli, console, schemas
from nucleus_utils import shell_startup
from tests.scripts_support import capture, require_tool
from tests.src.nucleus_logs import schema_support

"""Public API of this test module (empty)."""
__all__ = ()

"""The fixed timestamp every writer test injects through ``activity._now``."""
NOW = "2026-12-29T00:00:00Z"

"""The fixture records, one per typed variant, with their event log and schema id."""
RECORDS = (
    (
        "shell-iCloud.events",
        "shell.icloud.v1",
        activity.ICloudTarget(
            timestamp=NOW, path="/x", outcome="changed", message="marked /x"
        ),
    ),
    (
        "shell-iCloud.events",
        "shell.icloud.v1",
        activity.ICloudScan(timestamp=NOW, phase="start", roots=2),
    ),
    (
        "shell-iCloud.events",
        "shell.icloud.v1",
        activity.ICloudScan(
            timestamp=NOW,
            phase="end",
            roots=2,
            scanned=10,
            changed=3,
            unchanged=7,
            errors=0,
        ),
    ),
    (
        "shell-completions.events",
        "shell.completions.v1",
        activity.CompletionRecord(
            timestamp=NOW,
            kind="generation",
            target="zsh",
            outcome="changed",
            tool="generate",
            message="generated zsh",
        ),
    ),
    (
        "shell-completions.events",
        "shell.completions.v1",
        activity.CompletionRecord(
            timestamp=NOW,
            kind="deployment",
            target="zsh",
            outcome="unchanged",
        ),
    ),
    (
        "shell-git-hook-installation.events",
        "shell.git-hook-installation.v1",
        activity.GitHookAttempt(
            timestamp=NOW,
            repo="/repo",
            outcome="installed",
            message="installed hooks",
        ),
    ),
    (
        "shell-git-hook-installation.events",
        "shell.git-hook-installation.v1",
        activity.GitHookSkip(timestamp=NOW, repo="/repo", reason="already-checked"),
    ),
    (
        "harness.events",
        "harness.v1",
        activity.HarnessFilter(
            timestamp=NOW,
            id="f0000001",
            harness="pi",
            decision="allow",
            source="filter",
            filter="safe-delete",
            rule="read-only",
            latency_ms=12,
            summary="ls -la",
            digest="0123456789abcdef",
        ),
    ),
    (
        "harness.events",
        "harness.v1",
        activity.HarnessApproval(
            timestamp=NOW,
            id="a0000002",
            harness="pi",
            decision="allow",
            source="approval",
            summary="bash: rm -rf build",
            digest="fedcba9876543210",
            latency_ms=34,
        ),
    ),
    (
        "harness.events",
        "harness.v1",
        activity.HarnessNotify(
            timestamp=NOW,
            id="n0000003",
            harness="pi",
            decision="delivered",
            latency_ms=5,
            digest="aaaaaaaaaaaaaaaa",
        ),
    ),
    (
        "harness.events",
        "harness.v1",
        activity.HarnessLabel(
            timestamp=NOW,
            id="l0000004",
            verdict="false-allow",
            source="none",
            note="reviewed",
        ),
    ),
)

"""The fixture lines in each fixture file, keyed by schema id."""
FIXTURES = {
    "harness.v1": "harness.events",
    "shell.completions.v1": "shell-completions.events",
    "shell.git-hook-installation.v1": "shell-git-hook-installation.events",
    "shell.icloud.v1": "shell-iCloud.events",
}

"""The typed class name each fixture line decodes to, in file order."""
FIXTURE_CLASSES = {
    "harness.v1": ("HarnessFilter", "HarnessApproval", "HarnessNotify", "HarnessLabel"),
    "shell.completions.v1": ("CompletionRecord", "CompletionRecord"),
    "shell.git-hook-installation.v1": ("GitHookAttempt", "GitHookSkip"),
    "shell.icloud.v1": ("ICloudTarget", "ICloudScan", "ICloudScan"),
}

"""The columns rendered for each schema id and variant."""
COLUMNS = {
    "harness.v1": {
        "filter": ("timestamp", "kind", "id", "decision", "summary"),
        "approval": ("timestamp", "kind", "id", "decision", "summary"),
        "notify": ("timestamp", "kind", "id", "decision", "summary"),
        "label": ("timestamp", "kind", "id", "decision", "summary"),
    },
    "shell.completions.v1": {
        "generation": ("timestamp", "kind", "target", "outcome", "message"),
        "deployment": ("timestamp", "kind", "target", "outcome", "message"),
    },
    "shell.git-hook-installation.v1": {
        "attempt": ("timestamp", "kind", "repo", "outcome", "message"),
        "skip": ("timestamp", "kind", "repo", "reason"),
    },
    "shell.icloud.v1": {
        "target": ("timestamp", "kind", "path", "outcome", "message"),
        "scan": (
            "timestamp",
            "kind",
            "phase",
            "roots",
            "scanned",
            "changed",
            "unchanged",
            "errors",
        ),
    },
}


def _invoke(args: list[str]) -> int:
    """Run ``nucleus logs`` with ``args`` after the command name."""
    return cli.main(Invocation("logs", tuple(args), frozenset(), {}))


def _no_nulls(value: object) -> bool:
    """Return whether ``value`` carries no JSON null at any depth."""
    if value is None:
        return False
    if isinstance(value, Mapping):
        mapping = cast("Mapping[str, object]", value)
        return all(_no_nulls(item) for item in mapping.values())
    if isinstance(value, (list, tuple)):
        return all(_no_nulls(item) for item in value)
    return True


def test_append_event_writes_every_variant_as_one_canonical_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each typed record appends one sorted-key line carrying its exact schema URN."""
    del monkeypatch
    checker = require_tool("check-jsonschema")
    by_schema: dict[str, list[str]] = {schema_id: [] for schema_id in FIXTURES}
    for index, (log_name, schema_id, record) in enumerate(RECORDS):
        directory = tmp_path / f"case-{index}"
        activity.append_event(log_name, record, directory=directory)
        path = directory / f"{log_name}.log"
        text = path.read_text(encoding="utf-8")
        assert text.endswith("\n")
        lines = text.splitlines()
        assert len(lines) == 1
        line = lines[0]
        parsed = cast("Mapping[str, object]", json.loads(line))
        keys = list(parsed)
        assert keys == sorted(keys)
        assert parsed["$schema"] == schemas.urn_for(schema_id.rsplit(".v", 1)[0], 1)
        assert _no_nulls(parsed)
        by_schema[schema_id].append(line)
    for schema_id, lines in sorted(by_schema.items()):
        completed = schema_support.validate_lines(
            checker, schema_support.schema_path(schema_id), lines
        )
        assert completed.returncode == 0, completed.stdout + completed.stderr


def test_append_event_omits_absent_optional_fields(
    tmp_path: Path,
) -> None:
    """A start scan carries roots and omits the four end counts."""
    record = activity.ICloudScan(timestamp=NOW, phase="start", roots=2)
    activity.append_event("shell-iCloud.events", record, directory=tmp_path)
    line = (tmp_path / "shell-iCloud.events.log").read_text(encoding="utf-8")
    parsed = cast("Mapping[str, object]", json.loads(line))
    assert set(parsed) == {"$schema", "kind", "phase", "roots", "timestamp"}


def test_append_event_refuses_a_record_that_violates_its_schema(
    tmp_path: Path,
) -> None:
    """A deployment carrying ``tool`` is rejected before any line is written."""
    record = activity.CompletionRecord(
        timestamp=NOW,
        kind="deployment",
        target="zsh",
        outcome="changed",
        tool="generate",
    )
    with pytest.raises(console.LogsError, match="tool"):
        activity.append_event("shell-completions.events", record, directory=tmp_path)
    assert not (tmp_path / "shell-completions.events.log").exists()


def test_append_event_refuses_an_oversized_record(tmp_path: Path) -> None:
    """A record whose line reaches the page limit is refused before writing."""
    record = activity.ICloudTarget(
        timestamp=NOW, path="/x", outcome="error", message="x" * 5000
    )
    with pytest.raises(console.LogsError, match="4096"):
        activity.append_event("shell-iCloud.events", record, directory=tmp_path)
    assert not (tmp_path / "shell-iCloud.events.log").exists()


@pytest.mark.parametrize(
    ("level", "rendered"),
    (
        ("notice", ""),
        ("warning", "warning: "),
        ("error", "error: "),
    ),
)
def test_append_plain_writes_the_exact_f1_line(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    level: activity.Level,
    rendered: str,
) -> None:
    """Each plain level writes the exact bytes with no colour or newline noise."""
    monkeypatch.setattr(activity, "_now", lambda: NOW)
    activity.append_plain("iCloud", level, "marked /x", directory=tmp_path)
    assert (tmp_path / "shell-iCloud.log").read_bytes() == (
        f"{NOW} iCloud: {rendered}marked /x\n".encode()
    )


def test_append_plain_normalizes_newlines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A multi-line message stays one plain record with spaces between lines."""
    monkeypatch.setattr(activity, "_now", lambda: NOW)
    activity.append_plain(
        "shell", "notice", "first\nsecond\r\nthird", directory=tmp_path
    )
    assert (tmp_path / "shell-shell.log").read_text(encoding="utf-8") == (
        f"{NOW} shell integration: first second third\n"
    )


def test_append_event_escapes_surrogates_and_stays_decodable(
    tmp_path: Path,
) -> None:
    """Surrogate event path and message are escaped before serialization."""
    record = activity.ICloudTarget(
        timestamp=NOW, path="/x/\ud800", outcome="error", message="failed \udcff"
    )
    line = activity._event_line("shell-iCloud.events", record)
    activity.append_event("shell-iCloud.events", record, directory=tmp_path)
    path = tmp_path / "shell-iCloud.events.log"
    assert path.read_bytes() == f"{line}\n".encode()
    decoded = activity.decode_line(
        "shell-iCloud.events", line, path=str(path), line_number=1
    )
    assert decoded == activity.ICloudTarget(
        timestamp=NOW,
        path="/x/\\ud800",
        outcome="error",
        message="failed \\udcff",
    )


def test_append_plain_escapes_surrogates_and_decode_plain_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A surrogate message becomes escaped valid UTF-8 that decodes back."""
    monkeypatch.setattr(activity, "_now", lambda: NOW)
    activity.append_plain("shell", "warning", "stale path \udcff", directory=tmp_path)
    path = tmp_path / "shell-shell.log"
    assert path.read_bytes() == (
        f"{NOW} shell integration: warning: stale path \\udcff\n".encode()
    )
    record = activity.decode_plain(
        "shell-shell",
        path.read_text(encoding="utf-8").rstrip("\n"),
        path=str(path),
        line_number=1,
    )
    assert record == activity.PlainRecord(
        timestamp=NOW,
        integration="shell",
        level="warning",
        message="stale path \\udcff",
    )


def test_reporter_terminal_and_log_escape_surrogates(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A surrogate warning renders escaped and leaves valid UTF-8 logs."""
    monkeypatch.setattr(activity, "_now", lambda: NOW)
    activity.Reporter("shell", directory=tmp_path).warning("stale path \udcff")
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "nucleus: shell integration: warning: stale path \\udcff\n"
    assert (tmp_path / "shell-shell.log").read_bytes() == (
        f"{NOW} shell integration: warning: stale path \\udcff\n".encode()
    )


def test_append_plain_refuses_an_unknown_integration(tmp_path: Path) -> None:
    """An integration outside the declared identities has no plain log."""
    with pytest.raises(console.LogsError, match="unknown integration"):
        activity.append_plain("mystery", "notice", "hello", directory=tmp_path)


def test_reporter_writes_plain_event_and_terminal_only_when_shown(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A shown record writes all three sinks while a hidden one stays terminal silent."""
    monkeypatch.setattr(activity, "_now", lambda: NOW)
    reporter = activity.Reporter("iCloud", "shell-iCloud.events", directory=tmp_path)
    shown = activity.ICloudTarget(
        timestamp=NOW, path="/x", outcome="changed", message="marked /x"
    )
    reporter.record(shown, message="marked /x", show=True)
    captured = capsys.readouterr()
    assert captured.out == "nucleus: iCloud: marked /x\n"
    assert captured.err == ""
    assert (tmp_path / "shell-iCloud.log").read_text(encoding="utf-8") == (
        f"{NOW} iCloud: marked /x\n"
    )
    assert len((tmp_path / "shell-iCloud.events.log").read_text().splitlines()) == 1

    unchanged = activity.ICloudTarget(
        timestamp=NOW, path="/y", outcome="unchanged", message="unchanged /y"
    )
    reporter.record(unchanged, message="unchanged /y", show=False)
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
    assert (tmp_path / "shell-iCloud.log").read_text(encoding="utf-8").splitlines()[
        1
    ] == (f"{NOW} iCloud: unchanged /y")
    assert len((tmp_path / "shell-iCloud.events.log").read_text().splitlines()) == 2


def test_reporter_warning_and_error_render_without_a_timestamp(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Warnings and errors go to stderr with the integration prefix and no timestamp."""
    monkeypatch.setattr(activity, "_now", lambda: NOW)
    reporter = activity.Reporter(
        "completions", "shell-completions.events", directory=tmp_path
    )
    reporter.warning("could not generate")
    reporter.error("missing tool")
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "nucleus: completions: warning: could not generate\n"
        "nucleus: completions: error: missing tool\n"
    )
    assert (tmp_path / "shell-completions.log").read_text(encoding="utf-8") == (
        f"{NOW} completions: warning: could not generate\n"
        f"{NOW} completions: error: missing tool\n"
    )


def test_a_shown_integration_record_prints_a_bold_owned_label(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A shown record prints one bold owned label ahead of its message."""
    monkeypatch.setattr(activity, "_now", lambda: NOW)
    monkeypatch.setenv("FORCE_COLOR", "1")
    reporter = activity.Reporter("git-hook-installation", directory=tmp_path)
    line = reporter.attempt("/repo", "installed", message="installed hooks in /repo")
    reporter.record(line, message="installed hooks in /repo", show=True)
    assert capsys.readouterr().out == (
        "\x1b[1mnucleus: git hook installation\x1b[0m: installed hooks in /repo\n"
    )


def _emit_integration_line(emitter: str, directory: Path) -> str:
    """Emit one integration terminal line through ``emitter`` and return its stream."""
    if emitter == "record":
        reporter = activity.Reporter("iCloud", directory=directory)
        record = reporter.target("/x", "changed", message="marked /x")
        reporter.record(record, message="marked /x", show=True)
        return "out"
    if emitter == "warning":
        activity.Reporter("iCloud", directory=directory).warning("careful")
        return "err"
    if emitter == "error":
        activity.Reporter("iCloud", directory=directory).error("broken")
        return "err"
    shell_startup._diagnostic("warning", "careful")
    return "err"


@pytest.mark.parametrize(
    ("colour", "prefix"),
    (("FORCE_COLOR", "\x1b[1mnucleus: "), ("NO_COLOR", "nucleus: ")),
)
@pytest.mark.parametrize("emitter", ("record", "warning", "error", "diagnostic"))
def test_every_integration_emitter_starts_with_the_owned_prefix(
    emitter: str,
    colour: str,
    prefix: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Every terminal integration line opens with the owned label under both colour modes."""
    monkeypatch.setattr(activity, "_now", lambda: NOW)
    monkeypatch.setenv(colour, "1")
    stream = _emit_integration_line(emitter, tmp_path)
    captured = capsys.readouterr()
    printed = captured.out if stream == "out" else captured.err
    assert printed.startswith(prefix)
    assert len(printed.splitlines()) == 1


def test_the_plain_log_line_stays_unowned_while_the_terminal_line_is_owned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The plain activity log keeps its own grammar while only the terminal line is owned."""
    monkeypatch.setattr(activity, "_now", lambda: NOW)
    reporter = activity.Reporter("iCloud", directory=tmp_path)
    reporter.record(
        reporter.target("/x", "changed", message="marked /x"),
        message="marked /x",
        show=True,
    )
    assert capsys.readouterr().out == "nucleus: iCloud: marked /x\n"
    plain = f"{NOW} iCloud: marked /x"
    assert (tmp_path / "shell-iCloud.log").read_text(encoding="utf-8") == f"{plain}\n"
    assert activity.decode_plain(
        "shell-iCloud", plain, path="<p>", line_number=1
    ) == activity.PlainRecord(
        timestamp=NOW, integration="iCloud", level="notice", message="marked /x"
    )
    with pytest.raises(console.LogsError, match="missing 'iCloud: ' prefix"):
        activity.decode_plain(
            "shell-iCloud",
            f"{NOW} nucleus: iCloud: marked /x",
            path="<p>",
            line_number=1,
        )


def test_reporter_convenience_constructors_stamp_now(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every variant constructor builds its record with the injected timestamp."""
    monkeypatch.setattr(activity, "_now", lambda: NOW)
    reporter = activity.Reporter("iCloud", "shell-iCloud.events", directory=tmp_path)
    assert reporter.target(path="/x", outcome="changed", message="marked /x") == (
        activity.ICloudTarget(
            timestamp=NOW, path="/x", outcome="changed", message="marked /x"
        )
    )
    assert reporter.scan(phase="start", roots=2) == activity.ICloudScan(
        timestamp=NOW, phase="start", roots=2
    )
    assert reporter.completion(
        kind="generation", target="zsh", outcome="changed", tool="generate"
    ) == activity.CompletionRecord(
        timestamp=NOW,
        kind="generation",
        target="zsh",
        outcome="changed",
        tool="generate",
    )
    assert reporter.attempt(repo="/repo", outcome="installed") == (
        activity.GitHookAttempt(timestamp=NOW, repo="/repo", outcome="installed")
    )
    assert reporter.skip(repo="/repo", reason="missing-prek") == activity.GitHookSkip(
        timestamp=NOW, repo="/repo", reason="missing-prek"
    )


def test_decode_line_reads_every_fixture_variant() -> None:
    """Every fixture line decodes under its log identity into the typed class."""
    for schema_id, log_name in sorted(FIXTURES.items()):
        lines = schema_support.fixture_lines(schema_id)
        expected = FIXTURE_CLASSES[schema_id]
        assert len(lines) == len(expected)
        for index, line in enumerate(lines, start=1):
            record = activity.decode_line(
                log_name, line, path="<fixture>", line_number=index
            )
            assert type(record).__name__ == expected[index - 1]


def test_decode_line_infers_missing_schema_from_log_identity() -> None:
    """A line without ``$schema`` resolves the schema from the log identity."""
    line = schema_support.fixture_lines("harness.v1")[0]
    parsed = cast("dict[str, object]", json.loads(line))
    del parsed["$schema"]
    record = activity.decode_line(
        "harness.events", json.dumps(parsed), path="<fixture>", line_number=1
    )
    assert isinstance(record, activity.HarnessFilter)


def test_decode_line_rejects_unknown_schema_urn() -> None:
    """An unknown schema URN fails with the path and line number."""
    line = schema_support.fixture_lines("harness.v1")[0]
    parsed = cast("dict[str, object]", json.loads(line))
    parsed["$schema"] = "urn:nucleus:schemas:event:harness:v9"
    with pytest.raises(console.LogsError, match="^<fixture>:1: unknown schema URN"):
        activity.decode_line(
            "harness.events", json.dumps(parsed), path="<fixture>", line_number=1
        )


def test_decode_line_rejects_a_broken_known_shape() -> None:
    """A known URN missing a required field names that field and its location."""
    line = schema_support.fixture_lines("harness.v1")[0]
    parsed = cast("dict[str, object]", json.loads(line))
    del parsed["decision"]
    with pytest.raises(
        console.LogsError,
        match="^<fixture>:3: missing required field 'decision'",
    ):
        activity.decode_line(
            "harness.events", json.dumps(parsed), path="<fixture>", line_number=3
        )


def test_decode_line_rejects_a_schema_for_another_log() -> None:
    """A harness record does not decode under the iCloud event identity."""
    line = schema_support.fixture_lines("harness.v1")[0]
    with pytest.raises(
        console.LogsError, match="does not belong to log 'shell-iCloud.events'"
    ):
        activity.decode_line(
            "shell-iCloud.events", line, path="<fixture>", line_number=1
        )


def test_decode_line_rejects_unknown_log_identity() -> None:
    """An event log with no registered schema is malformed."""
    line = schema_support.fixture_lines("harness.v1")[0]
    with pytest.raises(console.LogsError, match="unknown event log identity"):
        activity.decode_line("mystery.events", line, path="<fixture>", line_number=1)


@pytest.mark.parametrize(
    ("line", "message"),
    (
        ("not json", "not valid JSON"),
        ("[]", "not a JSON object"),
    ),
)
def test_decode_line_rejects_non_objects(line: str, message: str) -> None:
    """Malformed JSON and non-objects both fail with a diagnostic."""
    with pytest.raises(console.LogsError, match=f"^<fixture>:2: {message}"):
        activity.decode_line("harness.events", line, path="<fixture>", line_number=2)


def test_decode_line_requires_end_scan_counts_and_forbids_them_on_start() -> None:
    """A scan end omits no count while a start carries none of them."""
    end = schema_support.fixture_lines("shell.icloud.v1")[2]
    parsed = cast("dict[str, object]", json.loads(end))
    del parsed["scanned"]
    with pytest.raises(console.LogsError, match="scanned"):
        activity.decode_line(
            "shell-iCloud.events", json.dumps(parsed), path="<p>", line_number=1
        )
    start = schema_support.fixture_lines("shell.icloud.v1")[1]
    parsed = cast("dict[str, object]", json.loads(start))
    parsed["scanned"] = 0
    with pytest.raises(console.LogsError, match="scanned"):
        activity.decode_line(
            "shell-iCloud.events", json.dumps(parsed), path="<p>", line_number=1
        )


def test_decode_plain_reads_each_level() -> None:
    """A plain line decodes to its timestamp, integration, level, and message."""
    plain = activity.decode_plain(
        "shell-iCloud", f"{NOW} iCloud: marked /x", path="<p>", line_number=1
    )
    assert plain == activity.PlainRecord(
        timestamp=NOW, integration="iCloud", level="notice", message="marked /x"
    )
    warning = activity.decode_plain(
        "shell-iCloud",
        f"{NOW} iCloud: warning: careful",
        path="<p>",
        line_number=1,
    )
    assert warning.level == "warning" and warning.message == "careful"
    error = activity.decode_plain(
        "shell-completions",
        f"{NOW} completions: error: broken",
        path="<p>",
        line_number=1,
    )
    assert error.level == "error" and error.message == "broken"


@pytest.mark.parametrize(
    ("log_name", "line", "message"),
    (
        (
            "shell-iCloud",
            "not-a-time iCloud: marked /x",
            "malformed timestamp",
        ),
        (
            "shell-iCloud",
            "2026-13-40T00:00:00Z iCloud: marked /x",
            "malformed timestamp",
        ),
        (
            "shell-iCloud",
            f"{NOW} nucleus: iCloud: marked /x",
            "missing 'iCloud: ' prefix",
        ),
        (
            "shell-completions",
            f"{NOW} nucleus: completions: marked /x",
            "missing 'completions: ' prefix",
        ),
    ),
)
def test_decode_plain_rejects_malformed_lines(
    log_name: str, line: str, message: str
) -> None:
    """Malformed timestamp and prefix each fail with a reason."""
    with pytest.raises(console.LogsError, match=message) as raised:
        activity.decode_plain(log_name, line, path="<p>", line_number=4)
    assert str(raised.value).startswith("<p>:4: ")


def test_decode_plain_rejects_an_unknown_log_identity() -> None:
    """A non-activity plain log identity has no expected integration."""
    with pytest.raises(console.LogsError, match="unknown plain log identity"):
        activity.decode_plain(
            "mystery", f"{NOW} shell integration: hello", path="<p>", line_number=1
        )


def test_cli_reports_two_malformed_lines_and_exits_nonzero(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """Every malformed line contributes a path:line diagnostic before exit 1."""
    path = logs_dir / "shell-iCloud.log"
    path.write_text("first bad\nsecond bad\n", encoding="utf-8")
    assert _invoke(["show", "shell-iCloud"]) == 1
    captured = capsys.readouterr()
    assert f"{path}:1: malformed timestamp" in captured.err
    assert f"{path}:2: malformed timestamp" in captured.err


@pytest.mark.parametrize(
    "args",
    (
        ["show", "shell-iCloud"],
        ["tail", "shell-iCloud"],
        ["stats", "--log", "shell-iCloud"],
    ),
)
def test_cli_readers_reject_a_malformed_plain_log(
    capsys: pytest.CaptureFixture[str], logs_dir: Path, args: list[str]
) -> None:
    """``show``, ``tail``, and ``stats`` all fail on a malformed plain log."""
    path = logs_dir / "shell-iCloud.log"
    path.write_text("broken line\n", encoding="utf-8")
    assert _invoke(args) == 1
    captured = capsys.readouterr()
    assert f"{path}:1: malformed timestamp" in captured.err


def test_cli_tail_reports_two_malformed_plain_lines(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """A plain log with two malformed lines reports both diagnostics with empty stdout."""
    path = logs_dir / "shell-iCloud.log"
    path.write_bytes(b"first bad\nsecond bad\n")
    assert _invoke(["tail", "shell-iCloud"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert f"{path}:1: malformed timestamp" in captured.err
    assert f"{path}:2: malformed timestamp" in captured.err


def test_cli_renders_harness_variants_with_schema_columns_and_json_without_nulls(
    capsys: pytest.CaptureFixture[str], logs_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Harness records render their columns and JSON carries ``$schema`` and ``timestamp``."""
    monkeypatch.setattr(activity, "_now", lambda: NOW)
    for record in (
        activity.HarnessFilter(
            timestamp=NOW,
            id="f0000001",
            harness="pi",
            decision="allow",
            source="filter",
            filter="safe-delete",
            rule="read-only",
            summary="ls -la",
        ),
        activity.HarnessApproval(
            timestamp=NOW,
            id="a0000002",
            harness="pi",
            decision="allow",
            source="approval",
            summary="bash: rm -rf build",
        ),
        activity.HarnessNotify(
            timestamp=NOW,
            id="n0000003",
            harness="pi",
            decision="delivered",
        ),
        activity.HarnessLabel(
            timestamp=NOW, id="l0000004", verdict="false-allow", source="none"
        ),
    ):
        activity.append_event("harness.events", record, directory=logs_dir)
    assert _invoke(["show", "harness.events"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines == [
        f"{NOW}\tfilter\tf0000001\tallow\tls -la",
        f"{NOW}\tapproval\ta0000002\tallow\tbash: rm -rf build",
        f"{NOW}\tnotify\tn0000003\tdelivered\t-",
        f"{NOW}\tlabel\tl0000004\t-\t-",
    ]
    assert _invoke(["show", "harness.events", "--json"]) == 0
    payload = cast("list[Mapping[str, object]]", json.loads(capsys.readouterr().out))
    assert len(payload) == 4
    for row in payload:
        assert "$schema" in row
        assert "timestamp" in row
        assert "ts" not in row
        assert _no_nulls(row)
    assert payload[3]["$schema"] == schemas.urn_for("harness", 1)


def test_cli_plain_show_tail_stats_json_and_filters(
    capsys: pytest.CaptureFixture[str],
    logs_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Plain logs print verbatim, parse to JSON, filter since, and reject structured flags."""
    monkeypatch.setattr(activity, "_now", lambda: NOW)
    activity.append_plain("iCloud", "notice", "marked /x", directory=logs_dir)
    activity.append_plain("iCloud", "warning", "careful", directory=logs_dir)
    path = logs_dir / "shell-iCloud.log"
    assert _invoke(["show", "shell-iCloud"]) == 0
    assert capsys.readouterr().out == path.read_text(encoding="utf-8")
    assert _invoke(["show", "shell-iCloud", "--since", NOW]) == 0
    assert capsys.readouterr().out == path.read_text(encoding="utf-8")
    assert _invoke(["tail", "shell-iCloud", "--lines", "1"]) == 0
    assert capsys.readouterr().out == f"{NOW} iCloud: warning: careful\n"
    assert _invoke(["show", "shell-iCloud", "--json"]) == 0
    payload = cast("list[Mapping[str, object]]", json.loads(capsys.readouterr().out))
    assert payload == [
        {
            "timestamp": NOW,
            "integration": "iCloud",
            "level": "notice",
            "message": "marked /x",
        },
        {
            "timestamp": NOW,
            "integration": "iCloud",
            "level": "warning",
            "message": "careful",
        },
    ]
    assert _invoke(["stats", "--log", "shell-iCloud", "--json"]) == 0
    stats = cast("list[Mapping[str, object]]", json.loads(capsys.readouterr().out))
    assert stats[0]["log"] == "shell-iCloud"
    assert stats[0]["events"] == 2
    assert stats[0]["last_ts"] == NOW
    for args in (
        ["show", "shell-iCloud", "--kind", "filter"],
        ["show", "shell-iCloud", "--harness", "pi"],
    ):
        assert _invoke(args) == 2
        captured = capsys.readouterr()
        assert "--kind and --harness apply only to .events logs" in captured.err
        assert "usage: nucleus logs" in captured.err


def test_fixture_lines_validate_and_schemas_pass_metaschema() -> None:
    """Every fixture line validates against its schema and every schema is meta-valid."""
    checker = require_tool("check-jsonschema")
    for schema_id in sorted(FIXTURES):
        schema = schema_support.schema_path(schema_id)
        completed = schema_support.validate_lines(
            checker, schema, schema_support.fixture_lines(schema_id)
        )
        assert completed.returncode == 0, completed.stdout + completed.stderr
        metaschema = capture((checker, "--check-metaschema", str(schema)))
        assert metaschema.returncode == 0, metaschema.stdout + metaschema.stderr
