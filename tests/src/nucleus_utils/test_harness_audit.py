"""Behaviour of the harness audit event: digest, summary, and schema-backed records."""

import json
from pathlib import Path
from typing import cast

import pytest

from nucleus_logs import activity, console, schemas
from nucleus_utils import harness_audit

"""Public API of this test module (empty)."""
__all__ = ()

"""The fixed timestamp every record test injects through ``activity._now``."""
NOW = "2026-12-29T00:00:00Z"


def _line(directory: Path) -> str:
    """Return the single line written to the harness event log."""
    return (directory / "harness.events.log").read_text(encoding="utf-8").strip()


def test_digest_is_the_first_sixteen_hex_of_the_sha256() -> None:
    """The three shell tools printed one hex; the stdlib must print the same one."""
    assert harness_audit.digest("hello") == "2cf24dba5fb0a30e"


def test_summary_collapses_whitespace_and_caps_the_field() -> None:
    """A harness sends free text, so newlines and runs of spaces become one space."""
    assert harness_audit.summary("  a\n\nb\tc  ") == "a b c"
    assert len(harness_audit.summary("x" * 500)) == harness_audit.SUMMARY_LIMIT


def test_a_recorded_notify_event_carries_the_schema_and_omits_absent_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A notify record carries ``$schema`` and ``timestamp`` and no null placeholders."""
    monkeypatch.setattr(activity, "_now", lambda: NOW)
    harness_audit.record(
        tmp_path,
        kind="notify",
        harness="pi",
        decision="delivered",
        latency_ms=7,
    )

    event = cast("dict[str, object]", json.loads(_line(tmp_path)))
    assert event["$schema"] == schemas.urn_for("harness", 1)
    assert event["timestamp"] == NOW
    assert event["kind"] == "notify"
    assert event["harness"] == "pi"
    assert event["decision"] == "delivered"
    assert event["latency_ms"] == 7
    assert event["id"]
    for absent in ("filter", "rule", "summary", "digest", "source"):
        assert absent not in event
    assert all(value is not None for value in event.values())
    assert isinstance(
        activity.decode_line(
            "harness.events", _line(tmp_path), path="<test>", line_number=1
        ),
        activity.HarnessNotify,
    )


def test_a_recorded_filter_event_keeps_every_supplied_field(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The filter vocabulary maps onto the filter variant and its source enum."""
    monkeypatch.setattr(activity, "_now", lambda: NOW)
    harness_audit.record(
        tmp_path,
        kind="filter",
        harness="cursor",
        decision="deny",
        source="filter",
        filter_name="safe-delete",
        rule="native-path",
        latency_ms=3,
        text="rm -rf /",
        payload_digest=harness_audit.digest("rm -rf /"),
        event_id="abcd1234",
    )
    event = cast("dict[str, object]", json.loads(_line(tmp_path)))
    assert event["id"] == "abcd1234"
    assert event["filter"] == "safe-delete"
    assert event["rule"] == "native-path"
    assert event["source"] == "filter"
    assert event["summary"] == "rm -rf /"
    assert event["digest"] == harness_audit.digest("rm -rf /")
    decoded = activity.decode_line(
        "harness.events", _line(tmp_path), path="<test>", line_number=1
    )
    assert isinstance(decoded, activity.HarnessFilter)


def test_a_recorded_approval_event_uses_the_approval_source_enum(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The approval variant carries only its approved fields and nonempty values."""
    monkeypatch.setattr(activity, "_now", lambda: NOW)
    harness_audit.record(
        tmp_path,
        kind="approval",
        harness="pi",
        decision="allow",
        source="approval",
        latency_ms=12,
        text="bash: rm -rf build",
        payload_digest=harness_audit.digest("bash\trm -rf build"),
    )
    event = cast("dict[str, object]", json.loads(_line(tmp_path)))
    assert event["source"] == "approval"
    assert event["summary"] == "bash: rm -rf build"
    info = activity.decode_line(
        "harness.events", _line(tmp_path), path="<test>", line_number=1
    )
    assert isinstance(info, activity.HarnessApproval)


def test_the_recorded_line_has_sorted_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The log is canonical, so a byte comparison across hosts stays meaningful."""
    monkeypatch.setattr(activity, "_now", lambda: NOW)
    harness_audit.record(tmp_path, kind="notify", harness="pi", decision="delivered")

    line = _line(tmp_path)
    keys = list(cast("dict[str, object]", json.loads(line)))
    assert keys == sorted(keys)


def test_an_unknown_kind_is_refused_without_writing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unknown event kind fails validation rather than writing a loose record."""
    monkeypatch.setattr(activity, "_now", lambda: NOW)
    with pytest.raises(console.LogsError, match="unknown harness event kind"):
        harness_audit.record(tmp_path, kind="mystery", harness="pi", decision="x")
    assert not (tmp_path / "harness.events.log").exists()


def test_an_invalid_source_is_refused_without_writing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A source outside the schema enum is rejected before the append."""
    monkeypatch.setattr(activity, "_now", lambda: NOW)
    with pytest.raises(console.LogsError, match="source"):
        harness_audit.record(
            tmp_path,
            kind="approval",
            harness="pi",
            decision="allow",
            source="prompt",
        )
    assert not (tmp_path / "harness.events.log").exists()


def test_a_notify_summary_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Notification bodies stay private, so the notify variant refuses a summary."""
    monkeypatch.setattr(activity, "_now", lambda: NOW)
    with pytest.raises(console.LogsError, match="notify"):
        harness_audit.record(
            tmp_path,
            kind="notify",
            harness="pi",
            decision="delivered",
            text="private body",
        )
    assert not (tmp_path / "harness.events.log").exists()


def test_the_harness_log_identity_is_the_event_log() -> None:
    """The audit writer targets ``harness.events`` rather than the legacy name."""
    assert harness_audit.LOG_NAME == "harness.events"
