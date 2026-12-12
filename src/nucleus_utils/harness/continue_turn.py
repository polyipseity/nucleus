"""The ``continue-turn`` hook: announce the turn, then inject one queued prompt.

Continuation is sequential per harness: exactly one queued prompt is consumed
per turn, and only after the notification has been attempted, so a turn is always
announced even when it does not continue.

Cursor receives ``{"followup_message": ...}`` and Copilot receives the VS Code
``hookSpecificOutput`` document; pi and opencode are driven through their own
APIs, so they receive nothing. Cursor ignores ``followup_message`` on Windows
(forum.cursor.com/t/155078: valid JSON, exit 0, agent does not continue), so
remote driving works on macOS and NixOS only. Nothing here compensates for that:
a workaround would have to fake user input into the harness.

Every failure is a warning and the exit status is always 0. A stop hook that
fails is reported by the harness as a failed turn, and no part of this path may
block it.
"""

import json
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import cast

from nucleus.core.jsonio import JSON, loads
from nucleus_utils import harness_audit

"""Public API of this module."""
__all__ = ("run",)

"""The harnesses whose stop hook accepts a continuation document."""
_RENDERING_HARNESSES = ("cursor", "copilot")

"""The command queue the plugin writes, relative to the nucleus user root."""
_QUEUE = Path("state") / "harness-bridge" / "commands"

"""What a rendering harness receives when there is nothing to continue."""
_EMPTY = "{}"

"""The notification seam, wired by the router so this module imports nothing back.

Importing ``nucleus_utils.harness`` from here would close the cycle: the package
imports this module at load time.
"""
_notifier: Callable[..., int] | None = None

"""The sandbox seam, wired by the router for the same reason."""
_sandbox_reporter: Callable[[str], object] | None = None


def wire(*, notify: Callable[..., int], sandbox: Callable[[str], object]) -> None:
    """Connect the two sibling calls this hook makes."""
    global _notifier, _sandbox_reporter  # noqa: PLW0603 # WHY: the router wires these after import.
    _notifier = notify
    _sandbox_reporter = sandbox


def run(argv: tuple[str, ...], payload: str) -> int:
    """Drive one turn for ``argv[0]`` and return 0, never failing the harness."""
    started = harness_audit.now_ms()
    harness = argv[0] if argv else ""
    if not harness:
        sys.stderr.write("usage: nucleus-utils harness continue-turn <harness>\n")
        return 0

    config = _config()
    if config is None or not _enabled(config, "harness-notify"):
        _print_empty(harness)
        return 0

    _report_sandbox(harness)
    _notify(harness, sent=bool(payload))

    queue = _user_root() / _QUEUE / harness
    if not _enabled(config, "harness-drive"):
        _drop(queue, started)
        _print_empty(harness)
        return 0

    newest = _newest(queue)
    if newest is None:
        _print_empty(harness)
        return 0

    text = _prompt_text(newest)
    if not text.strip():
        _warn("queued prompt is empty: nothing to inject")
        _discard(newest)
        _print_empty(harness)
        return 0

    # WHY consume before printing: if the delete fails, delivering the prompt
    # anyway would let the next turn deliver it a second time, so it is dropped.
    if not _discard(newest):
        _warn(
            "could not consume the queued prompt: dropping it to avoid double delivery"
        )
        _print_empty(harness)
        return 0

    sys.stdout.write(render(harness, text))
    return 0


def render(harness: str, text: str) -> str:
    """Return the continuation document ``harness`` understands, or the empty one."""
    if harness == "cursor":
        return json.dumps({"followup_message": text}) + "\n"
    if harness == "copilot":
        return (
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "Stop",
                        "decision": "block",
                        "reason": text,
                    }
                }
            )
            + "\n"
        )
    return ""


def _print_empty(harness: str) -> None:
    """Write the empty document the rendering harnesses expect."""
    if harness in _RENDERING_HARNESSES:
        sys.stdout.write(_EMPTY + "\n")


def _config() -> Mapping[str, JSON] | None:
    """Return the merged drive and notify config, or ``None`` when it is unreadable.

    A hook that dies here renders no document, so the harness reports the turn
    end itself as failed. Returning ``None`` instead lets the caller answer with
    the empty document and exit 0.
    """
    path = _home() / ".local" / "state" / "nucleus" / "config.json"
    user: Mapping[str, JSON] = {}
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raw = "{}"
    except OSError as cause:
        _warn(f"could not parse nucleus config: not driving ({cause})")
        return None
    try:
        parsed = loads(raw)
    except ValueError as cause:
        _warn(f"could not parse nucleus config: not driving ({cause})")
        return None
    if isinstance(parsed, Mapping):
        user = cast("Mapping[str, JSON]", parsed)
    merged: dict[str, JSON] = {}
    for section in ("harness-notify", "harness-drive"):
        found = user.get(section)
        merged[section] = found if isinstance(found, Mapping) else {}
    return merged


def _enabled(config: Mapping[str, JSON], section: str) -> bool:
    """Return whether ``section`` is enabled, defaulting to on."""
    found = config.get(section)
    if not isinstance(found, Mapping):
        return True
    enabled = cast("Mapping[str, JSON]", found).get("enable")
    return enabled is not False


def _notify(harness: str, sent: bool) -> None:
    """Announce the finished turn through the shared notification implementation.

    The payload is consumed by ``run`` so the notification half and the driving
    half read one stream; a failed notification still reaches the queued prompt.
    """
    if _notifier is None:
        raise RuntimeError("the notification seam was not wired")
    if _notifier(harness, piped=sent) != 0:
        _warn("notification failed: continuing to the queued prompt")


def _report_sandbox(harness: str) -> None:
    """Record the sandbox state this turn saw, so a later agent can be told.

    Best effort: recording a sandbox transition must never change whether the turn
    continues, so the outcome is deliberately ignored.
    """
    if _sandbox_reporter is None:
        raise RuntimeError("the sandbox seam was not wired")
    _sandbox_reporter(harness)


def _newest(queue: Path) -> Path | None:
    """Return the entry the plugin queued last, or ``None`` when the queue is empty.

    The plugin names each entry ``<epoch>-<id>.json``, so the greatest file name is
    the most recently queued prompt.
    """
    try:
        entries = [path for path in queue.glob("*.json") if path.is_file()]
    except OSError:
        return None
    if not entries:
        return None
    return max(entries, key=lambda path: path.name)


def _prompt_text(path: Path) -> str:
    """Return the ``text`` field of one queued entry, or the empty string."""
    try:
        document = loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as cause:
        _warn(
            f"could not read the queued prompt '{path}': treating it as empty ({cause})"
        )
        return ""
    if not isinstance(document, Mapping):
        return ""
    text = cast("Mapping[str, JSON]", document).get("text")
    return text if isinstance(text, str) else ""


def _drop(queue: Path, started: int) -> None:
    """Discard every queued prompt, because a prompt queued while driving is off
    can never be delivered and delivering it later would be worse than dropping it.
    """
    try:
        entries = [path for path in queue.glob("*.json") if path.is_file()]
    except OSError:
        return
    dropped = 0
    for path in entries:
        if _discard(path):
            dropped += 1
    if dropped:
        _audit("notify", "", f"dropped {dropped} queued prompt(s)", started)
        _warn(f"harness-drive is disabled: dropped {dropped} queued prompt(s)")


def _discard(path: Path) -> bool:
    """Remove one queued entry, returning whether it is gone."""
    try:
        path.unlink()
    except FileNotFoundError:
        return True
    except OSError as cause:
        _warn(f"could not discard the queued prompt '{path}' ({cause})")
        return False
    return True


def _audit(kind: str, decision: str, text: str, started: int) -> None:
    """Record one drive-side event, warning rather than failing when it cannot."""
    from nucleus_svc import (  # noqa: PLC0415 # WHY: optional at import time.
        console,
        context,
    )

    try:
        harness_audit.record(
            context.log_dir(),
            kind=kind,
            decision=decision,
            latency_ms=harness_audit.now_ms() - started,
            text=harness_audit.summary(text),
        )
    except (OSError, ValueError, console.SvcError) as cause:
        _warn(f"could not write the harness audit log ({cause})")


def _user_root() -> Path:
    """Return the nucleus user root the plugin queues under."""
    from nucleus_svc import context  # noqa: PLC0415 # WHY: optional at import time.

    return context.user_root()


def _home() -> Path:
    """Return the invoking user's home directory."""
    return Path.home()


def _warn(message: str) -> None:
    """Write one warning line to stderr, the channel a hook may use."""
    sys.stderr.write(f"continue-turn: {message}\n")
