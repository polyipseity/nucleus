# WHY N999: Hermes requires the plugin directory name to match plugin.yml (harness-bridge).
# ruff: noqa: N999

"""Harness bridge — remote control for the coding harnesses nucleus provisions.

The Hermes gateway already owns the messaging platforms (Telegram, ntfy, …),
their credentials and their allowlists.  This plugin adds the missing other half:
deterministic slash commands that act on the *coding harnesses* (pi, opencode,
Cursor, VS Code Copilot Chat) running on this machine, without involving the
agent or an LLM turn.

Commands (available in CLI and gateway sessions alike):

    /harness status              pending approval requests across harnesses
    /harness approve <id>        allow a pending request
    /harness deny <id>           deny a pending request
    /harness send <harness> <t>  queue a prompt for a harness session
    /harness prompts [index]     list queued prompts, or copy prompt <index>
    /harness sessions            per-harness activity summary
    /harness help                command list

State lives under the nucleus user root (``<root>/state/harness-bridge``):

    requests/<id>.json    written by a harness adapter when it needs a decision
    responses/<id>.json   written by /harness approve|deny, read by the adapter
    commands/<harness>/   written by /harness send, read by the harness adapter

The adapter side is a hook in each harness plus the shared
`nucleus utils harness send-notification` / `nucleus utils harness request-approval` scripts; the plugin never talks to a
harness process directly, so a harness that is not running simply leaves its
requests unanswered and the adapter falls back to asking locally.
"""

import json
import os
import platform
import time
import uuid
from pathlib import Path
from typing import Any

from nucleus.core import stream

"""Public API of this module."""
__all__ = (
    "COMMAND_NAME",
    "DECISION_REASONS",
    "PROMPT_LIST_WINDOW",
    "filter_prompt_choices",
    "register",
)

"""Slash command name registered with Hermes."""
COMMAND_NAME = "harness"

# Stale-request housekeeping deliberately lives in the writer/consumer rather
# than here: request-approval sweeps entries older than four times its approval
# window and removes its own request once it is answered or times out, so the
# plugin has nothing to expire and must not grow a second, drifting lifetime.

"""The label every bridge helper command line carries."""
_LABEL = "hermes-bridge"

"""Help text listing the harness slash commands."""
_HELP_TEXT = """Harness bridge

/harness status                pending approval requests
/harness approve <id>          allow a pending request
/harness deny <id>             deny a pending request
/harness send <harness> <text> queue a prompt for a harness session
/harness prompts [index|query] list or filter queued prompts, or copy by index
/harness sessions              per-harness activity summary
/harness help                  this text"""


def _nucleus_user_root() -> Path:
    """Nucleus user root for this platform, mirroring the documented layout."""
    system = platform.system()
    if system == "Darwin":
        return Path.home() / "Library" / "Application Support" / "nucleus"
    if system == "Windows":
        local_app_data = os.environ.get("LOCALAPPDATA")
        if bool(local_app_data):
            return Path(local_app_data) / "nucleus"
        return Path.home() / "AppData" / "Local" / "nucleus"
    return Path.home() / ".local" / "share" / "nucleus"


def _state_dir() -> Path:
    """Return the harness bridge state directory under the nucleus user root."""
    return _nucleus_user_root() / "state" / "harness-bridge"


def _requests_dir() -> Path:
    """Return the directory holding pending approval requests."""
    return _state_dir() / "requests"


def _responses_dir() -> Path:
    """Return the directory holding approval responses."""
    return _state_dir() / "responses"


def _commands_dir() -> Path:
    """Return the directory holding queued harness commands."""
    return _state_dir() / "commands"


def _read_json(path: Path) -> dict[str, Any] | None:
    """Read a JSON object, or None when the file is absent or unreadable."""
    try:
        with path.open(encoding="utf-8") as handle:
            payload = json.load(handle)
    except OSError, ValueError:
        return None
    return payload if isinstance(payload, dict) else None


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    """Write a JSON object atomically to the given path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, sort_keys=True, indent=2)
        handle.write("\n")
    tmp.replace(path)


"""Response reasons emitted for approve and deny decisions."""
DECISION_REASONS = {"allow": "approved by chat", "deny": "denied by chat"}


def _decision_reason(decision: str) -> str:
    """Return the reason a response carries for one decision.

    The resolver copies this string into its typed document, so an unknown
    decision or an empty reason must not reach a response file.
    """
    if decision not in DECISION_REASONS:
        raise ValueError(f"unsupported approval decision {decision!r}")
    reason = DECISION_REASONS[decision]
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError(f"approval reason for {decision!r} must be a non-empty string")
    return reason


def _pending_requests() -> list[dict[str, Any]]:
    """Requests that have no response yet, newest last."""
    pending: list[dict[str, Any]] = []
    if not _requests_dir().is_dir():
        return pending
    for path in sorted(_requests_dir().glob("*.json")):
        request = _read_json(path)
        if request is None:
            continue
        request_id = str(request.get("id", path.stem))
        if (_responses_dir() / f"{request_id}.json").exists():
            continue
        pending.append(request)
    return pending


def _describe(request: dict[str, Any]) -> str:
    """Format one pending approval request for display."""
    harness = request.get("harness", "?")
    tool = request.get("tool", "?")
    summary = request.get("summary", "")
    age = int(max(0, time.time() - float(request.get("created_at", 0))))
    line = f"{request.get('id', '?')}  {harness}  {tool}  {age}s ago"
    return f"{line}\n    {summary}" if summary else line


def _cmd_status() -> str:
    """Return the status command response for pending approvals."""
    pending = _pending_requests()
    if not pending:
        return "No pending harness approvals."
    return "Pending harness approvals:\n" + "\n".join(
        _describe(item) for item in pending
    )


def _cmd_sessions() -> str:
    """Activity summary per harness, derived from the request store."""
    seen: dict[str, dict[str, Any]] = {}
    if _requests_dir().is_dir():
        for path in sorted(_requests_dir().glob("*.json")):
            request = _read_json(path)
            if request is None:
                continue
            harness = str(request.get("harness", "?"))
            created = float(request.get("created_at", 0))
            entry = seen.setdefault(harness, {"count": 0, "last": 0.0})
            entry["count"] += 1
            entry["last"] = max(entry["last"], created)
    if not seen:
        return "No harness activity recorded yet."
    now = time.time()
    lines = [
        f"{harness}: {entry['count']} request(s), last {int(max(0, now - entry['last']))}s ago"
        for harness, entry in sorted(seen.items())
    ]
    return "Harness activity:\n" + "\n".join(lines)


def _cmd_decide(args: list[str], decision: str) -> str:
    """Record an approval decision for a pending request."""
    if not args:
        return f"Usage: /{COMMAND_NAME} {'approve' if decision == 'allow' else 'deny'} <id>"
    request_id = args[0]
    pending = {str(item.get("id", "")): item for item in _pending_requests()}
    if request_id not in pending:
        return f"No pending request '{request_id}'."
    reason = _decision_reason(decision)
    _write_json(
        _responses_dir() / f"{request_id}.json",
        {
            "decision": decision,
            "decided_by": "chat",
            "decided_at": time.time(),
            "reason": reason,
        },
    )
    request = pending[request_id]
    return f"{decision} — {request.get('harness', '?')} {request.get('tool', '?')} ({request_id})"


def _cmd_send(args: list[str]) -> str:
    """Queue a prompt for a harness and return the confirmation text."""
    if len(args) < 2:
        return f"Usage: /{COMMAND_NAME} send <harness> <text>"
    harness = args[0].lower()
    text = " ".join(args[1:])
    command_id = uuid.uuid4().hex[:8]
    _write_json(
        _commands_dir() / harness / f"{int(time.time())}-{command_id}.json",
        {
            "id": command_id,
            "harness": harness,
            "text": text,
            "created_at": time.time(),
            "source": "chat",
        },
    )
    return f"Queued for {harness} ({command_id}): {text}"


"""Number of queued prompts shown before the more-count line."""
PROMPT_LIST_WINDOW = 10


def _queued_prompts(harness: str = "hermes") -> list[dict[str, Any]]:
    """Queued bridge prompts for a harness, newest first. Never consumes files."""
    directory = _commands_dir() / harness
    if not directory.is_dir():
        return []
    prompts: list[dict[str, Any]] = []
    for path in directory.glob("*.json"):
        payload = _read_json(path)
        if payload is None:
            continue
        text = payload.get("text")
        if not isinstance(text, str):
            continue
        text = text.strip()
        if text == "":
            continue
        created = payload.get("created_at")
        if not isinstance(created, (int, float)):
            try:
                created = path.stat().st_mtime
            except OSError:
                created = 0.0
        prompts.append({"text": text, "created_at": float(created), "name": path.name})
    prompts.sort(key=lambda item: (item["created_at"], item["name"]), reverse=True)
    return prompts


def _fuzzy_token_score(text: str, token: str) -> int | None:
    """Return the fuzzy match score for one query token, or None."""
    haystack = str(text).lower()
    needle = str(token).lower()
    if needle == "":
        return 0
    best: int | None = None
    for start, char in enumerate(haystack):
        if char != needle[0]:
            continue
        haystack_index = start + 1
        needle_index = 1
        gaps = 0
        previous = start
        while haystack_index < len(haystack) and needle_index < len(needle):
            if haystack[haystack_index] == needle[needle_index]:
                gaps += haystack_index - previous - 1
                previous = haystack_index
                needle_index += 1
            haystack_index += 1
        if needle_index == len(needle):
            span = previous - start + 1
            score = gaps * 100000 + start * 1000 + span * 10 + len(haystack)
            if best is None or score < best:
                best = score
    return best


def _fuzzy_match_score(text: str, query: str) -> int | None:
    """Return the summed fuzzy score for all query tokens, or None."""
    tokens = [token for token in str(query).lower().strip().split() if token != ""]
    if not tokens:
        return 0
    total = 0
    for token in tokens:
        score = _fuzzy_token_score(text, token)
        if score is None:
            return None
        total += score
    return total


def filter_prompt_choices(
    prompts: list[dict[str, Any]], query: str
) -> list[dict[str, Any]]:
    """Filter queued prompts by fuzzy match against a query."""
    if query == "":
        return list(prompts)
    scored: list[tuple[int, int, dict[str, Any]]] = []
    for index, prompt in enumerate(prompts):
        score = _fuzzy_match_score(str(prompt.get("text", "")), query)
        if score is not None:
            scored.append((score, index, prompt))
    scored.sort(key=lambda entry: (entry[0], entry[1]))
    return [entry[2] for entry in scored]


def _format_prompts(prompts: list[dict[str, Any]]) -> str:
    """Format the visible queued prompts and remaining count."""
    shown = prompts[:PROMPT_LIST_WINDOW]
    lines = [
        f"{index}. queued · {item['text']}" for index, item in enumerate(shown, start=1)
    ]
    if not lines:
        lines.append("No queued prompts.")
    remaining = len(prompts) - len(shown)
    if remaining > 0:
        lines.append(f"(+{remaining} more)")
    lines.append("Sent history unavailable: Hermes plugin cannot read message history.")
    return "\n".join(lines)


def _copy_to_clipboard(text: str) -> bool:
    """Copy text through nucleus utils, returning False when the command cannot run."""
    try:
        completed = stream.run(
            ["nucleus", "utils", "copy-to-clipboard"],
            display=stream.Display.HIDDEN,
            label=_LABEL,
            reason=stream.HiddenReason.SECRET,
            input=text,
            timeout=5,
            check=False,
        )
    except OSError:
        return False
    return completed.ok


def _cmd_prompts(args: list[str]) -> str:
    """List, filter, or copy queued prompts for Hermes."""
    all_prompts = _queued_prompts("hermes")
    filter_query = ""
    index_arg: str | None = None
    if args:
        if args[0].lower() == "filter":
            filter_query = " ".join(args[1:]).strip()
        elif args[0].strip().isdigit():
            index_arg = args[0].strip()
        else:
            filter_query = " ".join(args).strip()

    prompts = filter_prompt_choices(all_prompts, filter_query)
    if index_arg is None:
        return _format_prompts(prompts)

    raw = index_arg
    if not raw.isdigit():
        return f'Invalid index "{raw}". Enter a number from 1 to {len(prompts) or 1}.'
    index = int(raw)
    if index < 1 or index > len(prompts):
        return (
            f"Index {index} out of range. Enter a number from 1 to {len(prompts) or 1}."
        )
    choice = prompts[index - 1]
    if _copy_to_clipboard(choice["text"]):
        return f"Copied queued prompt to clipboard. ({choice['text']})"
    return f"Clipboard unavailable. Prompt:\n{choice['text']}"


def _record_sandbox_context_best_effort() -> None:
    """Best-effort sandbox-state recording so transitions seen by other harnesses
    are reported when Hermes is next used. Never raises and never affects command
    handling."""
    try:
        stream.run(
            [
                "nucleus",
                "utils",
                "harness",
                "report-sandbox",
                "hermes",
                "--format",
                "check",
            ],
            display=stream.Display.HIDDEN,
            label=_LABEL,
            reason=stream.HiddenReason.BACKGROUND,
            timeout=5,
            check=False,
            stdio=stream.Stdio.DEVNULL,
        )
    except OSError:
        # WHY: best-effort sandbox-state recording never affects command handling.
        pass


def _handle_command(raw_args: str) -> str:
    """Dispatch one /harness invocation. Never raises: the gateway shows the text."""
    _record_sandbox_context_best_effort()
    args: list[str] = raw_args.split()
    if not args:
        return _HELP_TEXT
    subcommand = args[0].lower()
    rest = args[1:]
    if subcommand in {"help", "-h", "--help"}:
        return _HELP_TEXT
    if subcommand == "status":
        return _cmd_status()
    if subcommand == "sessions":
        return _cmd_sessions()
    if subcommand == "prompts":
        return _cmd_prompts(rest)
    if subcommand == "approve":
        return _cmd_decide(rest, "allow")
    if subcommand == "deny":
        return _cmd_decide(rest, "deny")
    if subcommand == "send":
        return _cmd_send(rest)
    return f"Unknown subcommand '{subcommand}'.\n\n{_HELP_TEXT}"


def register(ctx) -> None:
    """Called once by the plugin loader."""
    ctx.register_command(
        COMMAND_NAME,
        handler=_handle_command,
        description="Approve, deny, or redirect coding-harness sessions running on this machine.",
        args_hint="status|approve|deny|send|prompts|sessions",
    )
