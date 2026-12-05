"""``harness report-sandbox``: record sandbox state and emit it on a change.

The record is per harness and per session under the USER root, kept for 30 days
and capped at 50 sessions. A first observation emits the full status block; a
transition emits a notice naming both states; an unchanged observation emits
nothing and does not rewrite the file. The configured ``inject-on-change`` gate
suppresses emission while recording continues.
"""

import contextlib
import json
import os
import sys
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, platform_, roots
from nucleus.core.jsonio import JSON
from nucleus_utils import usage
from nucleus_utils.console import error, warn

"""Public API of this module."""
__all__ = ("run",)

"""The block a sandboxed session receives."""
_SANDBOXED_CONTEXT = (
    "You are inside the srt sandbox. The repo and the granted scratch paths work "
    "normally, but the fence is real: network destinations and Unix sockets are "
    "allowlisted, some paths are read-only, git config hooks and secrets are "
    "protected, and deletions land in the Trash through the safe wrapper (Finder "
    "'Put Back' is unavailable because Apple Events are denied). If a command "
    "fails with a permission or socket error, assume the fence before assuming a "
    "bug, say what you need, and use `pi-unrestricted` only when the task "
    "genuinely needs the unsandboxed host.\n"
)

"""The block an unsandboxed session receives."""
_UNSANDBOXED_CONTEXT = (
    "You are outside the srt sandbox, so the full host is reachable. That is more "
    "power than the sandboxed default, so treat deletions, secrets, and network "
    "calls with extra care; the safe-delete rules still apply, and a command that "
    "worked here may be blocked in the sandbox when you switch back.\n"
)

"""The payload keys a session identifier is read from, in precedence order."""
_SESSION_KEYS = (
    "session_id",
    "sessionId",
    "sessionID",
    "conversation_id",
    "conversationId",
)

"""The output formats the verb accepts."""
_FORMATS = ("text", "claude", "cursor", "check")

"""How many recorded sessions the record keeps."""
_SESSION_LIMIT = 50

"""How many days a recorded session survives without an observation."""
_RETENTION_DAYS = 30


def run(args: tuple[str, ...]) -> int:
    """Parse ``args``, compare and record sandbox state, and return the exit code."""
    if args and args[0] in ("-h", "--help"):
        sys.stdout.write(usage.COMMAND)
        return 0
    if not args:
        error("report-sandbox requires a harness name")
        return 1

    harness = args[0]
    output_format = "text"
    explicit_session = ""
    index = 1
    while index < len(args):
        token = args[index]
        if token in ("-h", "--help"):
            sys.stdout.write(usage.COMMAND)
            return 0
        if token == "--format":
            if index + 1 >= len(args):
                error("--format needs a value")
                return 1
            index += 1
            output_format = args[index]
        elif token.startswith("--format="):
            output_format = token.removeprefix("--format=")
        elif token == "--session-id":
            if index + 1 >= len(args):
                error("--session-id needs a value")
                return 1
            index += 1
            explicit_session = args[index]
        elif token.startswith("--session-id="):
            explicit_session = token.removeprefix("--session-id=")
        else:
            error(f"unknown report-sandbox option: {token}")
            return 1
        index += 1

    if output_format not in _FORMATS:
        error(f"unknown report-sandbox format: {output_format}")
        return 1

    # WHY: a hook pipe may be empty, closed, or absent; no payload means the
    # default session identifier, never a failure.
    payload = ""
    if not sys.stdin.isatty():
        with contextlib.suppress(OSError):
            payload = sys.stdin.read()

    session = _session_id(payload, explicit_session)
    state, evidence = _detect()
    inject = _inject_on_change()

    path = _record_path(harness)
    prior, _, document = _prior(path, session)

    if prior == state:
        # Unchanged: emit nothing and do not rewrite the file.
        return 0
    if prior == "unknown":
        message = _SANDBOXED_CONTEXT if state == "sandboxed" else _UNSANDBOXED_CONTEXT
    else:
        message = _change_notice(prior, state)

    _record(path, document, session, state, evidence)
    if inject:
        _emit(output_format, message)
    return 0


def _detect() -> tuple[str, str]:
    """Return the current sandbox state and the evidence that decided it."""
    if "SANDBOX_RUNTIME" not in os.environ:
        return ("unsandboxed", "SANDBOX_RUNTIME unset")
    raw = os.environ["SANDBOX_RUNTIME"]
    if not raw:
        return ("unsandboxed", "SANDBOX_RUNTIME empty string")
    if raw.lower() in ("0", "false"):
        return ("unsandboxed", f"SANDBOX_RUNTIME={raw} (false-like)")
    return ("sandboxed", f"SANDBOX_RUNTIME={raw}")


def _inject_on_change() -> bool:
    """Return the ``inject-on-change`` gate, defaulting to true when it is not set."""
    config = Path.home() / ".local" / "state" / "nucleus" / "config.json"
    if not config.is_file():
        return True
    # WHY: the shell gate treats an unreadable config as its documented default
    # rather than failing a hook that only injects context.
    try:
        document = jsonio.read(config)
    except OSError, ValueError:
        return True
    if not isinstance(document, Mapping):
        return True
    section = cast("Mapping[str, JSON]", document).get("sandbox-context")
    if not isinstance(section, Mapping):
        return True
    value = cast("Mapping[str, JSON]", section).get("inject-on-change")
    return value if isinstance(value, bool) else True


def _session_id(payload: str, explicit: str) -> str:
    """Return the explicit session identifier, the payload one, or ``default``."""
    if explicit:
        return explicit
    if not payload:
        return "default"
    try:
        document = jsonio.loads(payload)
    except ValueError:
        return "default"
    if not isinstance(document, Mapping):
        return "default"
    mapping = cast("Mapping[str, JSON]", document)
    value: JSON = None
    for key in _SESSION_KEYS:
        candidate = mapping.get(key)
        # A null or false value falls through to the next candidate key.
        if candidate is not None and candidate is not False:
            value = candidate
            break
    return value if isinstance(value, str) and value else "default"


def _record_path(harness: str) -> Path:
    """Return the record file for ``harness`` under the current host's USER root."""
    user_root = roots.defaults(platform_.current_host()).user
    return user_root / "state" / "harness-bridge" / "sandbox" / f"{harness}.json"


def _prior(path: Path, session: str) -> tuple[str, bool, Mapping[str, JSON] | None]:
    """Return the prior state, whether the record was corrupt, and the valid record."""
    if not path.is_file():
        return ("unknown", False, None)
    try:
        document = jsonio.read(path)
    except OSError, ValueError:
        return _corrupt(path)
    if not _is_record(document):
        return _corrupt(path)
    record = cast("Mapping[str, JSON]", document)
    sessions = cast("Mapping[str, JSON]", record["sessions"])
    entry = sessions.get(session)
    if isinstance(entry, Mapping):
        state = cast("Mapping[str, JSON]", entry).get("state")
        if state in ("sandboxed", "unsandboxed"):
            return (str(state), False, record)
    return ("unknown", False, record)


def _corrupt(path: Path) -> tuple[str, bool, None]:
    """Warn about an unusable record and report the prior state as unknown."""
    warn(
        f"harness report-sandbox: corrupt or unreadable record '{path}'; "
        "treating prior state as unknown"
    )
    return ("unknown", True, None)


def _is_record(document: JSON) -> bool:
    """Return whether ``document`` is a version 1 record with a sessions object."""
    if not isinstance(document, Mapping):
        return False
    mapping = cast("Mapping[str, JSON]", document)
    version = mapping.get("version")
    return (
        isinstance(version, int)
        and not isinstance(version, bool)
        and version == 1
        and isinstance(mapping.get("sessions"), Mapping)
    )


def _record(
    path: Path,
    document: Mapping[str, JSON] | None,
    session: str,
    state: str,
    evidence: str,
) -> None:
    """Store this observation, dropping expired sessions and capping the map."""
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    cutoff = (datetime.now(UTC) - timedelta(days=_RETENTION_DAYS)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    sessions: dict[str, JSON] = {}
    if document is not None:
        sessions.update(cast("Mapping[str, JSON]", document["sessions"]))
    sessions[session] = {"state": state, "evidence": evidence, "observedAt": now}
    kept = [
        (name, entry)
        for name, entry in sessions.items()
        if _observed_at(entry) >= cutoff
    ]
    kept.sort(key=lambda item: _observed_at(item[1]))
    written: dict[str, JSON] = {
        "version": 1,
        "sessions": {name: entry for name, entry in kept[-_SESSION_LIMIT:]},
    }
    try:
        jsonio.write_atomic(path, written)
    except OSError as exc:
        warn(f"harness report-sandbox: could not write record '{path}': {exc}")


def _observed_at(entry: JSON) -> str:
    """Return the entry's ``observedAt`` string, or ``""`` for anything else."""
    if not isinstance(entry, Mapping):
        return ""
    value = cast("Mapping[str, JSON]", entry).get("observedAt")
    return value if isinstance(value, str) else ""


def _change_notice(prior: str, state: str) -> str:
    """Render the notice a transition emits, naming both states and the consequence."""
    # WHY: the context blocks end in their own newline, so the notice must not
    # add another or every transition emits a trailing blank line.
    if prior == "sandboxed" and state == "unsandboxed":
        return (
            f"Sandbox state changed: sandboxed -> unsandboxed. {_UNSANDBOXED_CONTEXT}"
        )
    if prior == "unsandboxed" and state == "sandboxed":
        return f"Sandbox state changed: unsandboxed -> sandboxed. {_SANDBOXED_CONTEXT}"
    return f"Sandbox state changed: {prior} -> {state}.\n"


def _emit(output_format: str, message: str) -> None:
    """Write ``message`` in the requested hook format."""
    if output_format == "text":
        sys.stdout.write(message)
    elif output_format == "claude":
        document = {
            "hookSpecificOutput": {
                "hookEventName": "UserPromptSubmit",
                "additionalContext": message,
            }
        }
        # WHY: the hook document travels on one line; the pretty deterministic
        # writer is for files, not for a protocol envelope.
        sys.stdout.write(
            json.dumps(document, ensure_ascii=False, separators=(",", ":")) + "\n"
        )
    # cursor and check record without emitting: the Cursor injection protocol is
    # unverified in this repository.
