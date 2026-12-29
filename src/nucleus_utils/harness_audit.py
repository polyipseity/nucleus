"""One audit event for the harness bridge, appended through the log owner.

The four hooks share this shape: an approval, a filter decision, a notification,
and a queued prompt all record the same fields, so it lives here rather than in
four call sites. ``nucleus_logs.activity`` owns the typed records, the write, the
size limit, and the canonical key order; this module only builds the variant the
caller's fields describe.

Absent fields are omitted rather than written as ``null``. ``latency_ms`` is a
whole number of milliseconds, or absent.
"""

import hashlib
import re
import time
import uuid
from pathlib import Path
from typing import Literal, cast

from nucleus_logs import activity, console

"""Public API of this module."""
__all__ = (
    "LOG_NAME",
    "digest",
    "now_ms",
    "record",
    "summary",
)

"""The log the harness bridge appends to, beside every other nucleus log."""
LOG_NAME = "harness.events"

"""The schema's cap on the summary field."""
SUMMARY_LIMIT = 200

"""The digest length the audit schema records."""
DIGEST_CHARS = 16

"""A run of whitespace, which the summary collapses to one space."""
_SPACE_RUN = re.compile(r"\s+")

"""The event kinds this builder accepts from the harness bridge hooks."""
_KINDS = ("filter", "approval", "notify")


def now_ms() -> int:
    """Return milliseconds since the epoch.

    ``time.time_ns`` rather than a monotonic clock because the value is written to
    a log that a later reader correlates across hosts.
    """
    return time.time_ns() // 1_000_000


def digest(payload: str) -> str:
    """Return the first 16 hex digits of the SHA-256 of ``payload``.

    The standard library computes the digest, so no external hashing binary is
    required.
    """
    return hashlib.sha256(payload.encode()).hexdigest()[:DIGEST_CHARS]


def summary(text: str) -> str:
    """Return ``text`` collapsed to one line and capped at the schema's limit."""
    return _SPACE_RUN.sub(" ", text).strip()[:SUMMARY_LIMIT]


def record(
    directory: Path,
    *,
    kind: str = "",
    harness: str = "",
    decision: str = "",
    source: str = "",
    filter_name: str = "",
    rule: str = "",
    latency_ms: int | None = None,
    text: str = "",
    payload_digest: str = "",
    event_id: str = "",
) -> None:
    """Append one audit event to the harness log under ``directory``.

    Every keyword defaults to absent so a caller passes only the fields its
    decision actually has.
    """
    if kind not in _KINDS:
        raise console.LogsError(f"unknown harness event kind '{kind}'")
    identifier = event_id or uuid.uuid4().hex[:8]
    timestamp = activity._now()
    if kind == "filter":
        # WHY the cast: append_event validates the enum before writing the line.
        event = activity.HarnessFilter(
            timestamp=timestamp,
            id=identifier,
            harness=harness,
            decision=decision,
            source=cast("Literal['filter', 'none']", source),
            filter=_absent(filter_name),
            rule=_absent(rule),
            latency_ms=latency_ms,
            summary=_absent(text),
            digest=_absent(payload_digest),
        )
    elif kind == "approval":
        if filter_name or rule:
            raise console.LogsError("approval events do not carry filter or rule")
        # WHY the cast: append_event validates the enum before writing the line.
        event = activity.HarnessApproval(
            timestamp=timestamp,
            id=identifier,
            harness=harness,
            decision=decision,
            source=cast("Literal['approval', 'none']", source),
            summary=_absent(text),
            digest=_absent(payload_digest),
            latency_ms=latency_ms,
        )
    else:
        if text:
            raise console.LogsError("notify events omit summary text")
        if source:
            raise console.LogsError("notify events do not carry a source")
        if filter_name or rule:
            raise console.LogsError("notify events do not carry filter or rule")
        event = activity.HarnessNotify(
            timestamp=timestamp,
            id=identifier,
            harness=harness,
            decision=decision,
            latency_ms=latency_ms,
            digest=_absent(payload_digest),
        )
    activity.append_event(LOG_NAME, event, directory=directory)


def _absent(value: str) -> str | None:
    """Return ``value``, or ``None`` when it is empty so the field reads as absent."""
    return value or None
