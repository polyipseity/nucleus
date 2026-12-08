"""One audit event for the harness bridge, appended through the log owner.

The four hooks share this shape: an approval, a filter decision, a notification,
and a queued prompt all record the same fields, so it lives here rather than in
four call sites. ``nucleus_logs.events`` owns the write, the size limit, and the
canonical key order; this module only fills the schema in.

An absent field reaches the line as ``null``, which is what the decision contract
means by absent. ``latency_ms`` is a whole number of milliseconds, or absent.
"""

import hashlib
import re
import time
import uuid
from pathlib import Path

from nucleus.core.jsonio import JSON
from nucleus_logs import events

"""Public API of this module."""
__all__ = (
    "LOG_NAME",
    "digest",
    "now_ms",
    "record",
    "summary",
)

"""The log the harness bridge appends to, beside every other nucleus log."""
LOG_NAME = "harness"

"""The schema's cap on the summary field."""
SUMMARY_LIMIT = 200

"""The digest length the audit schema records."""
DIGEST_CHARS = 16

"""A run of whitespace, which the summary collapses to one space."""
_SPACE_RUN = re.compile(r"\s+")


def now_ms() -> int:
    """Return milliseconds since the epoch.

    ``time.time_ns`` rather than a monotonic clock because the value is written to
    a log that a later reader correlates across hosts.
    """
    return time.time_ns() // 1_000_000


def digest(payload: str) -> str:
    """Return the first 16 hex digits of the SHA-256 of ``payload``.

    The shell looped over ``sha256sum``, ``shasum``, and ``openssl`` because it
    could not assume any one was installed. The standard library is always there,
    and all three printed the same hex.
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
    event: dict[str, JSON] = {
        "ts": _utc_now(),
        "id": _absent(event_id) or uuid.uuid4().hex[:8],
        "kind": _absent(kind),
        "harness": _absent(harness),
        "decision": _absent(decision),
        "source": _absent(source),
        "filter": _absent(filter_name),
        "rule": _absent(rule),
        "latency_ms": latency_ms,
        "summary": _absent(text),
        "digest": _absent(payload_digest),
    }
    events.write_event(directory, LOG_NAME, event)


def _absent(value: str) -> str | None:
    """Return ``value``, or ``None`` when it is empty so the field reads as absent."""
    return value or None


def _utc_now() -> str:
    """Return the UTC timestamp in the form the log schema records."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
