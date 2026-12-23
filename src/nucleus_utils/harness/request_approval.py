"""The ``request-approval`` hook: ask the enabled sources for a decision.

Each source is independent and they race: the first answer wins and the other is
dropped. ``ask`` means no source decided, and the harness falls back to its own
prompt. A resolver error, or every source timing out, is a typed deny that names
the reason. Every path prints a document and exits 0, because some harnesses treat
a failed hook as a denial.

The sources are:

- ``prompt`` asks in the terminal the hook runs under, over ``/dev/tty``. A hook
  started without a terminal (a GUI editor, a service) answers ``ask`` instead of
  reading a denial into its own silence. The terminal is shared with the harness,
  so the answer is a line: only a completed line decides, and a keystroke meant
  for the harness TUI is never read as one.
- ``hermes`` publishes a request under the user root and waits for an
  ``/harness approve <id>`` or ``/harness deny <id>`` on a channel.

A timeout of 0 waits until an answer arrives, so the harness's own hook timeout is
the ceiling. The printed document always reports the contract bounds, not a
caller's override of the wait.

Approval requests arrive either positionally or, for harness hooks, as a JSON
object on stdin whose ``tool`` and ``summary`` strings fill omitted positional
values.
"""

import json
import os
import select
import sys
import time
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TextIO, cast

from nucleus.core.jsonio import JSON, loads
from nucleus_svc import console, context
from nucleus_utils import harness_audit
from nucleus_utils.harness import send_notification
from nucleus_utils.harness.contract import TIMEOUTS, Decision

"""Public API of this module."""
__all__ = ("resolve", "run")

"""The sources the gate may enable."""
SOURCES = ("hermes", "prompt")

"""The defaults, mirrored from the runtime toggle table that owns them."""
_DEFAULTS: dict[str, JSON] = {
    "harness-notify": {"enable": True},
    "harness-approval": {
        "enable": True,
        "sources": ["prompt", "hermes"],
        "timeout-seconds": dict(TIMEOUTS),
    },
}

"""How long one poll pass waits when no terminal read is pending."""
_POLL_SECONDS = 1.0

"""The wait a bridge sweep uses when every source waits indefinitely."""
_SWEEP_CEILING_SECONDS = 3600

"""The window multiplier over the longest finite wait."""
_SWEEP_FACTOR = 4

"""The words that answer allow, compared case-folded without spaces."""
_ALLOW = frozenset({"a", "allow", "y", "yes"})

"""The words that answer deny, compared case-folded without spaces."""
_DENY = frozenset({"d", "don't", "dont", "n", "no"})


def resolve(
    harness: str, tool: str, summary: str, timeout: str = ""
) -> Decision | None:
    """Return the decision the sources reach, or ``None`` when it cannot be typed.

    ``None`` is a resolver error the caller reports; every other outcome is a
    valid document, including an ``ask`` that says no source answered.
    """
    try:
        return _resolve(harness, tool, summary, timeout)
    except _ResolverError as cause:
        _warn(str(cause))
        return None


def run(argv: Sequence[str], payload: str) -> int:
    """Ask for one approval, print its document, and return 0.

    Positional tool and summary values win; when either is absent, a JSON stdin
    payload may supply valid string values for the missing fields.
    """
    started = harness_audit.now_ms()
    fields = _payload_fields(payload) if len(argv) < 3 else {}
    harness = argv[0] if len(argv) > 0 else ""
    tool = argv[1] if len(argv) > 1 else _payload_string(fields, "tool")
    summary = argv[2] if len(argv) > 2 else _payload_string(fields, "summary")
    timeout = argv[3] if len(argv) > 3 else ""

    if not harness or not tool:
        sys.stderr.write(
            "usage: nucleus utils harness request-approval <harness> "
            "[tool [summary [timeout-seconds]]]\n"
            "       (tool and summary may come from stdin JSON)\n"
        )
    try:
        decision = _resolve(harness, tool, summary, timeout)
    except _ResolverError as cause:
        _warn(str(cause))
        decision = Decision("deny", str(cause), "resolver-error")
    _audit(harness, tool, summary, decision, started)
    sys.stdout.write(json.dumps(decision.document(), ensure_ascii=False) + "\n")
    return 0


def _payload_fields(payload: str) -> Mapping[str, JSON]:
    """Return the stdin JSON object, or an empty mapping for any other payload."""
    if not payload.lstrip().startswith("{"):
        return dict[str, JSON]()
    try:
        parsed = loads(payload)
    except ValueError:
        return dict[str, JSON]()
    if not isinstance(parsed, Mapping):
        return dict[str, JSON]()
    return cast("Mapping[str, JSON]", parsed)


def _payload_string(fields: Mapping[str, JSON], key: str) -> str:
    """Return the string field ``key`` from the stdin payload, else an empty string."""
    found = fields.get(key)
    return found if isinstance(found, str) else ""


class _ResolverError(Exception):
    """A configuration or state failure the document must report as a typed deny."""


def _resolve(harness: str, tool: str, summary: str, timeout: str) -> Decision:
    """Reach one decision, raising ``_ResolverError`` when the gate cannot run."""
    if not harness:
        raise _ResolverError("harness-approval requires a harness name")
    if not tool:
        raise _ResolverError("harness-approval requires a tool name")

    config = _config()
    if config["harness-notify"].get("enable") is not True:
        return Decision("ask", "harness notifications are disabled", "none")
    if config["harness-approval"].get("enable") is not True:
        return Decision("ask", "harness approval is disabled", "none")

    sources = _sources(config)
    if not sources:
        return Decision("ask", "no approval sources enabled", "none")

    waits = _waits(config, timeout)
    return _race(harness, tool, summary, sources=sources, waits=waits)


def _config() -> Mapping[str, Mapping[str, JSON]]:
    """Return the two config sections this gate reads, defaults merged in.

    An unreadable or unparsable file is a resolver error rather than a silent
    default, because the gate decides whether commands run.
    """
    path = Path.home() / ".local" / "state" / "nucleus" / "config.json"
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        parsed: Mapping[str, JSON] = dict[str, JSON]()
    except OSError as cause:
        raise _ResolverError(f"could not read nucleus config ({cause})") from cause
    else:
        try:
            found = loads(raw)
        except ValueError as cause:
            raise _ResolverError(f"could not parse nucleus config ({cause})") from cause
        parsed = cast("Mapping[str, JSON]", found) if isinstance(found, Mapping) else {}

    merged: dict[str, Mapping[str, JSON]] = {}
    for section in ("harness-notify", "harness-approval"):
        default = cast("Mapping[str, JSON]", _DEFAULTS[section])
        found = parsed.get(section)
        merged[section] = (
            {**default, **cast("Mapping[str, JSON]", found)}
            if isinstance(found, Mapping)
            else default
        )
    return merged


def _sources(config: Mapping[str, Mapping[str, JSON]]) -> set[str]:
    """Return the enabled source names, refusing one this gate does not know."""
    declared = config["harness-approval"].get("sources")
    if not isinstance(declared, (list, tuple)):
        raise _ResolverError("harness-approval.sources is not a list")
    enabled: set[str] = set()
    for name in declared:
        if name not in SOURCES:
            raise _ResolverError(f"unknown harness-approval source '{name}'")
        enabled.add(cast("str", name))
    return enabled


def _waits(config: Mapping[str, Mapping[str, JSON]], timeout: str) -> dict[str, int]:
    """Return each source's wait in seconds, honouring a positional override."""
    configured = config["harness-approval"].get("timeout-seconds")
    waits: dict[str, int] = {}
    for name in SOURCES:
        value = 0
        if isinstance(configured, Mapping):
            found = cast("Mapping[str, JSON]", configured).get(name)
            if found is not None:
                if isinstance(found, bool) or not isinstance(found, int) or found < 0:
                    raise _ResolverError(
                        f"harness-approval.timeout-seconds.{name} is not a whole "
                        "number of seconds"
                    )
                value = found
        waits[name] = value
    if timeout:
        if not timeout.isdigit():
            raise _ResolverError(
                "the timeout argument must be a whole number of seconds"
            )
        waits = {name: int(timeout) for name in SOURCES}
    return waits


def _race(
    harness: str,
    tool: str,
    summary: str,
    *,
    sources: set[str],
    waits: Mapping[str, int],
) -> Decision:
    """Race the enabled sources and return the first answer, or the timeout denial."""
    bridge = _Bridge(
        harness=harness, tool=tool, summary=summary, waits=waits, sources=sources
    )
    timed_out: list[str] = []
    answer: str | None = None
    reason = "no approval source answered"
    decided_by = "none"

    prompt_live = "prompt" in sources
    hermes_live = "hermes" in sources
    terminal: _Terminal | None = None

    if hermes_live:
        bridge.publish()
    if prompt_live:
        terminal = _Terminal.open()
        if terminal is None:
            _warn("no terminal for the prompt source: answering ask")
            reason = "no terminal for the prompt source"
            prompt_live = False

    now = time.monotonic()
    deadlines = {
        name: (now + waits[name] if waits[name] > 0 else 0.0) for name in SOURCES
    }

    try:
        while True:
            now = time.monotonic()
            if hermes_live:
                reply = bridge.poll()
                if reply is not None:
                    hermes_live = False
                    if reply.answer in ("allow", "deny"):
                        answer = reply.answer
                        reason = reply.reason or "hermes decision"
                        decided_by = "hermes"
                    else:
                        _warn("malformed hermes approval response: answering deny")
                        answer = "deny"
                        reason = "malformed hermes approval response"
                        decided_by = "resolver-error"
                    break

            if prompt_live and deadlines["prompt"] and now >= deadlines["prompt"]:
                timed_out.append("prompt")
                prompt_live = False
            if hermes_live and deadlines["hermes"] and now >= deadlines["hermes"]:
                timed_out.append("hermes")
                hermes_live = False
            if not prompt_live and not hermes_live:
                break

            if prompt_live and terminal is not None:
                typed = terminal.read_line(_POLL_SECONDS)
                if typed is None:
                    _warn("the terminal is at end of input or closed: answering ask")
                    reason = "the terminal closed before an answer"
                    prompt_live = False
                elif typed:
                    word = "".join(typed.split()).casefold()
                    if word in _ALLOW:
                        answer, reason, decided_by = "allow", "prompt allowed", "prompt"
                        break
                    if word in _DENY:
                        answer, reason, decided_by = "deny", "prompt denied", "prompt"
                        break
            else:
                time.sleep(_POLL_SECONDS)
    finally:
        if terminal is not None:
            terminal.close()
        if "hermes" in sources:
            bridge.consume()

    if "hermes" in timed_out and "prompt" in timed_out:
        return Decision(
            "deny",
            "all approval sources timed out (hermes 300s, prompt 600s)",
            "all-timeouts",
            ("hermes", "prompt"),
        )
    return Decision(answer or "ask", reason, decided_by)


class _Terminal:
    """The controlling terminal, read one line at a time without blocking the poll."""

    def __init__(self, stream: TextIO, descriptor: int) -> None:
        """Hold the descriptor the answers arrive on."""
        self._stream = stream
        self._descriptor = descriptor
        self._buffer = ""

    @classmethod
    def open(cls) -> _Terminal | None:
        """Open ``/dev/tty`` for reading and writing, or return ``None`` without one."""
        try:
            # WHY two handles: Python's ``open`` refuses ``r+`` on a character
            # device, because its buffered random-access layer needs a seekable
            # stream and a terminal reports itself as not seekable.
            reader = os.open("/dev/tty", os.O_RDONLY)
            stream = open(  # noqa: SIM115 -- WHY: closed in ``close``.
                "/dev/tty", "w", buffering=1, encoding="utf-8", errors="replace"
            )
        except OSError:
            return None
        try:
            stream.write(
                "nucleus approval: waiting for an answer\n"
                "  run it? [y]es / [n]o / [a]llow once / [d]on't: "
            )
            stream.flush()
        except OSError as cause:
            _warn(f"could not write to the terminal: answering ask ({cause})")
            stream.close()
            os.close(reader)
            return None
        return cls(stream, reader)

    def read_line(self, timeout: float) -> str | None:
        """Return one completed line, ``""`` when none arrived, or ``None`` at EOF.

        A decision needs a completed line. The prompt shares the terminal with the
        harness, so a keystroke meant for its TUI must not answer for the operator:
        the bytes are buffered until a line break arrives.
        """
        try:
            ready, _, _ = select.select([self._descriptor], [], [], timeout)
        except OSError:
            return None
        if not ready:
            return ""
        try:
            chunk = os.read(self._descriptor, 4096)
        except OSError:
            return None
        if not chunk:
            return None
        self._buffer += chunk.decode("utf-8", errors="replace")
        for marker in ("\n", "\r"):
            index = self._buffer.find(marker)
            if index >= 0:
                line = self._buffer[:index]
                self._buffer = self._buffer[index + 1 :]
                return "".join(
                    character for character in line if character.isprintable()
                )
        return ""

    def close(self) -> None:
        """Close the question line and hand the terminal back to the harness."""
        try:
            self._stream.write("\n")
            self._stream.flush()
        except OSError as cause:
            _warn(f"could not write to the terminal ({cause})")
        self._stream.close()
        try:
            os.close(self._descriptor)
        except OSError as cause:
            _warn(f"could not close the terminal ({cause})")


class _Reply:
    """One answer the bridge published."""

    def __init__(self, answer: str, reason: str) -> None:
        """Hold the decision and the reason the answer carried."""
        self.answer = answer
        self.reason = reason


class _Bridge:
    """The request and response files the chat plugin reads and answers."""

    def __init__(
        self,
        *,
        harness: str,
        tool: str,
        summary: str,
        waits: Mapping[str, int],
        sources: set[str],
    ) -> None:
        """Hold the request identity, its directories, and the sweep window."""
        self.harness = harness
        self.tool = tool
        self.summary = summary
        self.identifier = uuid.uuid4().hex[:8]
        longest = max(waits.values(), default=0)
        # WHY a zero window sweeps everything: a source that waits indefinitely is
        # bounded by the hook ceiling, so the sweep must outlast that instead.
        self._window = (
            _SWEEP_CEILING_SECONDS if longest == 0 else longest * _SWEEP_FACTOR
        )
        root = _user_root()
        self._directory = root / "state" / "harness-bridge"
        self._requests = self._directory / "requests"
        self._responses = self._directory / "responses"
        self._request = self._requests / f"{self.identifier}.json"
        self._response = self._responses / f"{self.identifier}.json"

    def publish(self) -> None:
        """Publish the request atomically, then announce it.

        A request must appear complete or not at all, because the plugin lists them
        with a glob.
        """
        try:
            self._requests.mkdir(parents=True, exist_ok=True)
            self._responses.mkdir(parents=True, exist_ok=True)
        except OSError as cause:
            raise _ResolverError(
                f"could not create the harness-bridge state directory ({cause})"
            ) from cause

        self._sweep()
        document = {
            "id": self.identifier,
            "harness": self.harness,
            "tool": self.tool,
            "summary": self.summary,
            "created_at": int(time.time()),
        }
        temporary = self._request.with_suffix(".json.tmp")
        try:
            temporary.write_text(
                json.dumps(document, ensure_ascii=False), encoding="utf-8"
            )
            temporary.replace(self._request)
        except OSError as cause:
            _discard(temporary)
            raise _ResolverError(
                f"could not publish the approval request ({cause})"
            ) from cause

        body = f"{self.tool}: {self.summary} (reply /harness approve {self.identifier})"
        if send_notification.run((self.harness, "approval", body), "") != 0:
            _warn(
                "approval notification failed: the request is still visible via "
                "/harness status"
            )

    def _sweep(self) -> None:
        """Delete requests and responses older than the sweep window, best effort.

        A harness killed mid-poll would otherwise leave a request that can never be
        answered. A zero window would sweep the very request this run waits on, so
        it falls back to the hook ceiling.
        """
        try:
            cutoff = time.time() - self._window
            for directory in (self._requests, self._responses):
                for path in directory.iterdir():
                    if path.suffix not in (".json", ".tmp"):
                        continue
                    if path.stat().st_mtime < cutoff:
                        _discard(path)
        except OSError as cause:
            _warn(f"could not sweep stale harness-bridge state ({cause})")

    def poll(self) -> _Reply | None:
        """Return the published answer, or ``None`` while the request is unanswered."""
        try:
            raw = self._response.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except OSError:
            return None
        try:
            parsed = loads(raw)
        except ValueError:
            return _Reply("", "")
        if not isinstance(parsed, Mapping):
            return _Reply("", "")
        document = cast("Mapping[str, JSON]", parsed)
        answer = document.get("decision")
        reason = document.get("reason")
        return _Reply(
            answer if isinstance(answer, str) else "",
            reason if isinstance(reason, str) and reason else "",
        )

    def consume(self) -> None:
        """Remove both files, so an answered or abandoned request stops showing."""
        _discard(self._request)
        _discard(self._response)


def _discard(path: Path) -> None:
    """Remove ``path`` if it exists, without raising when it already went away."""
    try:
        path.unlink()
    except FileNotFoundError:
        return
    except OSError as cause:
        _warn(f"could not remove '{path}' ({cause})")


def _audit(
    harness: str,
    tool: str,
    summary: str,
    decision: Decision,
    started: int,
) -> None:
    """Record the decision, warning rather than failing when the append fails.

    Hooks run invisibly, so what was asked and how it was answered has to stay
    recoverable.
    """
    text = f"{tool}: {summary}" if tool else summary
    try:
        harness_audit.record(
            context.log_dir(),
            kind="approval",
            harness=harness,
            decision=decision.decision,
            source=decision.source,
            latency_ms=harness_audit.now_ms() - started,
            text=harness_audit.summary(text),
            payload_digest=harness_audit.digest(f"{tool}\t{summary}"),
        )
    except (OSError, ValueError, console.SvcError) as cause:
        _warn(f"could not write the harness audit log ({cause})")


def _user_root() -> Path:
    """Return the nucleus user root the bridge lives under."""
    return context.user_root()


def _warn(message: str) -> None:
    """Write one warning line to stderr, the channel a hook may use."""
    sys.stderr.write(f"request-approval: {message}\n")
