"""The ``send-notification`` hook: one definition for every harness lifecycle event.

Every harness (pi, opencode, Cursor, VS Code Copilot Chat) funnels its hook payload
through here so formatting, channel selection, and failure handling have one
definition.

Delivery goes through ``hermes send``, which reuses the credentials and channel
config the gateway already owns. Nucleus stores no bot tokens of its own and needs
no running gateway. The ``desktop`` channel is reserved for the native OS notifier
and never invokes Hermes; every other channel is a ``hermes send`` target.

The exit status is always 0. Some harnesses read a non-zero exit from a stop hook
as a denial, so a failed notification must never block the harness that emitted it.
Nothing is written to stdout unless ``--json`` asks for the result document, because
a stop hook's stdout is its own protocol channel.
"""

import json
import shutil
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from nucleus.core import stream
from nucleus.core.jsonio import JSON, loads
from nucleus_utils import harness_audit

"""Public API of this module."""
__all__ = ("run",)

"""The events a caller may report; ``error`` stays for existing callers."""
EVENTS = ("approval", "done", "error", "needs-input")

"""The label each event shows in a subject line."""
_LABELS = {
    "done": "finished",
    "needs-input": "needs input",
    "approval": "approval needed",
    "error": "error",
}

"""The defaults, mirrored from the runtime toggle table that owns them."""
_DEFAULTS: dict[str, JSON] = {
    "enable": True,
    "channels": ["telegram", "ntfy", "discord"],
    "max-chars": 1200,
}

"""The channel that uses the OS notifier instead of Hermes."""
_DESKTOP = "desktop"

"""The label every harness hook command line carries."""
_LABEL = "harness"

"""The payload fields a hook body may arrive under, most specific first."""
_BODY_FIELDS = ("message", "prompt", "text", "tool_name")


def run(argv: Sequence[str], payload: str) -> int:
    """Deliver one lifecycle notification and return 0, whatever happens.

    ``payload`` is the hook's stdin text, already read by the caller so the
    notification half and any later half see one stream.
    """
    started = harness_audit.now_ms()
    args, as_json = _split(argv)
    harness = args[0] if len(args) > 0 else ""
    event = args[1] if len(args) > 1 else ""
    text = args[2] if len(args) > 2 else ""

    state = _State(harness=harness, event=event, as_json=as_json)
    if not harness or not event:
        _warn("usage: nucleus utils harness send-notification <harness> <event> [text]")
        state.emit("invalid")
        return 0
    if event not in EVENTS:
        _warn(f"unknown event '{event}': not notifying")
        state.emit("invalid")
        return 0

    config = _config()
    if config is None:
        state.emit("invalid")
        return 0

    state.channels = _channels(config)
    if config.get("enable") is not True:
        state.emit("disabled")
        return 0

    body = _body(text, payload)
    label = _LABELS[event]
    if not body.strip():
        body = label
    limit = _max_chars(config)
    state.message = body[:limit]

    _deliver(state, label=label, started=started)
    return 0


class _State:
    """The notification being attempted and its per-channel outcome."""

    def __init__(self, *, harness: str, event: str, as_json: bool) -> None:
        """Hold the request identity and the outcome lists the document reports."""
        self.harness = harness
        self.event = event
        self.as_json = as_json
        self.channels: list[str] = []
        self.delivered: list[str] = []
        self.failed: list[str] = []
        self.message = ""

    def emit(self, status: str) -> None:
        """Print the result document when ``--json`` was asked for."""
        if not self.as_json:
            return
        document: dict[str, JSON] = {
            "version": 1,
            "harness": self.harness,
            "event": self.event,
            "status": status,
            "channels": list(self.channels),
            "delivered": list(self.delivered),
            "failed": list(self.failed),
            "message": self.message,
        }
        try:
            sys.stdout.write(json.dumps(document, ensure_ascii=False) + "\n")
        except (TypeError, ValueError) as cause:
            _warn(f"could not render the notification document ({cause})")


def _split(argv: Sequence[str]) -> tuple[list[str], bool]:
    """Return ``argv`` without ``--json``, plus whether that flag was present."""
    as_json = False
    rest: list[str] = []
    for token in argv:
        if token == "--json":
            as_json = True
        else:
            rest.append(token)
    return rest, as_json


def _config() -> Mapping[str, JSON] | None:
    """Return ``harness-notify`` merged over the defaults, or ``None`` when unreadable.

    The defaults are mirrored from the runtime toggle table rather than imported
    from it, because this path runs from harness hooks outside any nucleus
    activation context.
    """
    path = Path.home() / ".local" / "state" / "nucleus" / "config.json"
    user: Mapping[str, JSON] = dict[str, JSON]()
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raw = "{}"
    except OSError as cause:
        _warn(f"could not parse nucleus config: not notifying ({cause})")
        return None
    if raw.strip():
        try:
            parsed = loads(raw)
        except ValueError as cause:
            _warn(f"could not parse nucleus config: not notifying ({cause})")
            return None
        if isinstance(parsed, Mapping):
            section = cast("Mapping[str, JSON]", parsed).get("harness-notify")
            if isinstance(section, Mapping):
                user = cast("Mapping[str, JSON]", section)
    merged = dict(_DEFAULTS)
    merged.update(user)
    return merged


def _channels(config: Mapping[str, JSON]) -> list[str]:
    """Return the configured channel names, dropping the ones that name nothing."""
    found = config.get("channels")
    if not isinstance(found, (list, tuple)):
        return []
    return [name for name in found if isinstance(name, str) and name]


def _max_chars(config: Mapping[str, JSON]) -> int:
    """Return the body cap, refusing a value that is not a positive whole number."""
    found = config.get("max-chars")
    if isinstance(found, bool) or not isinstance(found, int) or found <= 0:
        cap = _DEFAULTS["max-chars"]
        return cast("int", cap)
    return found


def _body(text: str, payload: str) -> str:
    """Return the explicit text, else the message field of the payload, else the payload."""
    if text:
        return text
    if not payload:
        return ""
    if not payload.lstrip().startswith("{"):
        return payload
    try:
        parsed = loads(payload)
    except ValueError:
        # WHY: a malformed hook payload is not an error; the raw text still notifies.
        return payload
    if not isinstance(parsed, Mapping):
        return payload
    document = cast("Mapping[str, JSON]", parsed)
    for field in _BODY_FIELDS:
        found = document.get(field)
        if isinstance(found, str) and found:
            return found
    return payload


def _deliver(state: _State, *, label: str, started: int) -> None:
    """Send to every channel, recording what each one did, then audit the attempt."""
    subject = f"[{state.harness}] {label}"
    hermes = shutil.which("hermes")
    missing_hermes = False
    desktop_done = False
    for target in state.channels:
        if target == _DESKTOP:
            if desktop_done:
                continue
            desktop_done = True
            outcome = _deliver_desktop(subject, state.message)
        elif hermes is None:
            state.failed.append(target)
            missing_hermes = True
            continue
        else:
            outcome = _deliver_hermes(hermes, target, subject, state.message)
            if not outcome:
                _warn(f"delivery to '{target}' failed")
        if outcome:
            state.delivered.append(target)
        else:
            state.failed.append(target)

    if missing_hermes:
        _warn("hermes is not on PATH: notification dropped")

    _audit(state, label=label, started=started)
    if state.delivered and not state.failed:
        state.emit("delivered")
    elif state.delivered:
        state.emit("partial")
    else:
        state.emit("dropped")


def _deliver_desktop(subject: str, body: str) -> bool:
    """Show one OS notification, returning whether the notifier accepted it."""
    if sys.platform == "darwin":
        osascript = shutil.which("osascript")
        if osascript is None:
            _warn("osascript is not on PATH: desktop notification dropped")
            return False
        # WHY argv, not interpolated AppleScript: a body with a quote or a
        # backslash would otherwise be a syntax error inside the script.
        return _command_ok(
            (
                osascript,
                "-e",
                "on run argv",
                "-e",
                "display notification (item 2 of argv) with title (item 1 of argv)",
                "-e",
                "end run",
                subject,
                body,
            )
        )
    if sys.platform.startswith("linux"):
        notify_send = shutil.which("notify-send")
        if notify_send is None:
            _warn("notify-send is not on PATH: desktop notification dropped")
            return False
        return _command_ok((notify_send, subject, body))
    _warn(f"desktop notifications are unsupported on {sys.platform}")
    return False


def _deliver_hermes(hermes: str, target: str, subject: str, body: str) -> bool:
    """Send one message through ``hermes send``, returning whether it succeeded."""
    return _command_ok(
        (
            hermes,
            "send",
            "--to",
            target,
            "--subject",
            subject,
            "--file",
            "-",
            "--quiet",
        ),
        stdin=body + "\n",
    )


def _command_ok(argv: tuple[str, ...], *, stdin: str | None = None) -> bool:
    """Run ``argv`` with its output on stderr, and return whether it exited 0."""
    # WHY: argv is fixed; only hermes and the notifier are named. The hook's
    # stdout is protocol output and the body may be an approval payload, so the
    # child stays hidden and its streams are forwarded only to stderr.
    try:
        completed = stream.run(
            argv,
            display=stream.Display.HIDDEN,
            label=_LABEL,
            reason=stream.HiddenReason.PROTOCOL,
            input=stdin,
            check=False,
        )
    except OSError as cause:
        _warn(f"could not run {argv[0]} ({cause})")
        return False
    # WHY not stdout: a hidden protocol child can print decision or approval
    # data there, and the hook's machine output must never echo it; stderr is
    # the one diagnostics channel a harness accepts.
    if completed.stderr:
        stream.forward_text(sys.stderr, completed.stderr)
    return completed.returncode == 0


def _audit(state: _State, *, label: str, started: int) -> None:
    """Record the attempt, warning rather than failing when the append fails."""
    from nucleus_svc import (  # noqa: PLC0415 # WHY: optional at import time.
        console,
        context,
    )

    text = (
        f"{label}: {state.message}"
        if state.delivered
        else f"{label}: notification dropped"
    )
    try:
        harness_audit.record(
            context.log_dir(),
            kind="notify",
            harness=state.harness,
            decision="none",
            latency_ms=harness_audit.now_ms() - started,
            text=harness_audit.summary(text),
            payload_digest=harness_audit.digest(state.message),
        )
    except (OSError, ValueError, console.SvcError) as cause:
        _warn(f"could not write the harness audit log ({cause})")


def _warn(message: str) -> None:
    """Write one warning line to stderr, the channel a hook may use."""
    sys.stderr.write(f"send-notification: {message}\n")
