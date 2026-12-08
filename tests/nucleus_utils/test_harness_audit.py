"""Behaviour of the harness audit event: digest, summary, and the absent fields."""

import json
from pathlib import Path
from typing import cast

from nucleus_utils import harness_audit

"""Public API of this test module (empty)."""
__all__ = ()


def test_digest_is_the_first_sixteen_hex_of_the_sha256() -> None:
    """The three shell tools printed one hex; the stdlib must print the same one."""
    assert harness_audit.digest("hello") == "2cf24dba5fb0a30e"


def test_summary_collapses_whitespace_and_caps_the_field() -> None:
    """A harness sends free text, so newlines and runs of spaces become one space."""
    assert harness_audit.summary("  a\n\nb\tc  ") == "a b c"
    assert len(harness_audit.summary("x" * 500)) == harness_audit.SUMMARY_LIMIT


def test_a_recorded_event_carries_every_field_and_nulls_the_absent_ones(
    tmp_path: Path,
) -> None:
    """An omitted field reads as absent, and the supplied ones keep their values."""
    harness_audit.record(
        tmp_path,
        kind="notify",
        harness="pi",
        decision="allow",
        latency_ms=7,
    )

    line = (tmp_path / "harness.log").read_text(encoding="utf-8").strip()
    event = json.loads(line)
    assert event["kind"] == "notify"
    assert event["harness"] == "pi"
    assert event["decision"] == "allow"
    assert event["latency_ms"] == 7
    assert event["filter"] is None
    assert event["rule"] is None
    assert event["digest"] is None
    assert event["id"]


def test_the_recorded_line_has_sorted_keys(tmp_path: Path) -> None:
    """The log is canonical, so a byte comparison across hosts stays meaningful."""
    harness_audit.record(tmp_path, kind="notify")

    line = (tmp_path / "harness.log").read_text(encoding="utf-8").strip()
    keys = list(cast("dict[str, object]", json.loads(line)))
    assert keys == sorted(keys)


def test_an_event_id_is_honoured_when_the_caller_supplies_one(
    tmp_path: Path,
) -> None:
    """A caller correlating with its own record keeps control of the id."""
    harness_audit.record(tmp_path, kind="notify", event_id="abcd1234")

    event = json.loads((tmp_path / "harness.log").read_text(encoding="utf-8"))
    assert event["id"] == "abcd1234"
