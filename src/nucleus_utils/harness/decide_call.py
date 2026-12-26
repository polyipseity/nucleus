"""The ``decide-call`` hook: turn a hook payload into the harness's own decision.

The filters declared in ``src/nucleus_utils/configs/harness-filters.json`` each run as
one ``bun`` process and print exactly one line: ``decision<TAB>rule<TAB>reason``.
A missing runtime, a missing script, a non-zero exit, or anything that is not
exactly one non-empty line with three tab-separated fields is recorded as ``ask``
with rule ``filter-error``, because the filter could not state a verdict.

Decisions aggregate ``deny > ask > allow`` regardless of registry order, so the
registry stays readable instead of load-bearing. ``ask`` means "no decision here":
it is then put to the approval resolver, which answers for a call no filter
decides. The runner never allows by omission, because that would remove prompting
the harness would otherwise do.

Every path prints a document and exits 0. Several harnesses read a failed hook as
a denial, so a broken registry must not become a blocked session.
"""

import json
import shutil
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import stream
from nucleus.core.jsonio import JSON, loads
from nucleus_svc import console, context
from nucleus_utils import harness_audit, sandbox
from nucleus_utils.harness import request_approval
from nucleus_utils.harness.contract import TIMEOUTS, Decision

"""Public API of this module."""
__all__ = ("decide", "render", "run")

"""The registry that declares the filters, relative to the repository root."""
# check-suppress:config-method: method 4 (runtime direct read) -- the registry is data
# the runner reads from the live checkout, so a writable symlink into the store or the
# home directory would freeze the filter list until the next apply
_REGISTRY = Path("src") / "nucleus_utils" / "configs" / "harness-filters.json"

"""The filter directory, relative to the notify tree."""
_FILTERS = Path("filters")

"""The decisions, weakest first, which is also the rank order."""
_RANK = {"allow": 1, "ask": 2, "deny": 3}

"""The source names the decision contract accepts."""
_SOURCES = ("all-timeouts", "hermes", "none", "prompt", "resolver-error")

"""The reason a filter cannot state a verdict."""
_FILTER_ERROR = "filter-error"

"""The label every filter child command line carries."""
_LABEL = "harness"

"""The description length the gate and the audit line carry."""
_DESCRIPTION_CHARS = 200


def run(argv: Sequence[str], payload: str) -> int:
    """Decide one call for ``argv[0]``, print its document, and return 0."""
    started = harness_audit.now_ms()
    harness = argv[0] if argv else ""
    _report_sandbox(harness, payload)

    tool, description = _describe(payload)
    repository = _repository_root()
    if repository is None:
        _warn("could not resolve the repository root: asking locally")
        return _finish(
            harness,
            Decision(
                "ask", _reason("registry-error", "the repository root is unknown")
            ),
            rule="registry-error",
            payload=payload,
            description=description,
            started=started,
        )

    registry = repository / _REGISTRY
    entries = _entries(registry)
    if entries is None:
        _warn(f"could not read the filter registry at {registry}: asking locally")
        return _finish(
            harness,
            Decision(
                "ask", _reason("registry-error", f"no filter registry at {registry}")
            ),
            rule="registry-error",
            payload=payload,
            description=description,
            started=started,
        )

    command = _command(payload)
    if not command:
        return _finish(
            harness,
            Decision(
                "ask", _reason("not-a-command", "the payload carries no shell command")
            ),
            rule="not-a-command",
            payload=payload,
            description=description,
            started=started,
        )

    # WHY the command replaces the description: the command is what the gate asks
    # about, and it is collapsed to the one line the terminal prompt carries.
    asked = " ".join(command.split())[:_DESCRIPTION_CHARS]
    bun = shutil.which("bun")
    if bun is None:
        _warn("bun is not on PATH, so no filter can run: asking locally")
        return _finish(
            harness,
            Decision("ask", _reason(_FILTER_ERROR, "bun is not on PATH")),
            rule=_FILTER_ERROR,
            payload=payload,
            description=asked,
            started=started,
        )

    decided = decide(entries, bun=bun, command=command, payload=payload)
    rule = decided.rule
    filter_name = decided.filter_name
    if decided.decision is None:
        outcome = Decision(
            "ask", _reason("no-filter", "no enabled filter produced a verdict")
        )
        rule = "no-filter"
        filter_name = ""
    else:
        outcome = Decision(decided.decision, decided.reason)

    return _finish(
        harness,
        outcome,
        rule=rule,
        payload=payload,
        description=asked,
        started=started,
        filter_name=filter_name,
        tool=tool,
    )


@dataclass(frozen=True)
class _Verdict:
    """The winning filter decision, or ``None`` when no filter spoke."""

    decision: str | None
    reason: str
    filter_name: str
    rule: str


def decide(
    entries: Sequence[Mapping[str, JSON]],
    *,
    bun: str,
    command: str,
    payload: str,
) -> _Verdict:
    """Run every enabled filter and return the strongest decision it produced."""
    best: _Verdict | None = None
    for entry in entries:
        identifier = _text(entry.get("id"))
        settings = entry.get("settings")
        verdict = _one_filter(
            identifier,
            settings=settings,
            bun=bun,
            command=command,
            payload=payload,
        )
        if (
            best is None
            or _RANK[verdict.decision or "ask"] > _RANK[best.decision or "ask"]
        ):
            best = verdict
    if best is None:
        return _Verdict(None, "", "", "")
    return best


def _one_filter(
    identifier: str,
    *,
    settings: JSON,
    bun: str,
    command: str,
    payload: str,
) -> _Verdict:
    """Run one filter and return its verdict, mapping every failure to ``ask``."""
    script = Path(__file__).resolve().parent / _FILTERS / f"{identifier}.ts"
    if not script.is_file():
        return _Verdict(
            "ask",
            f"{identifier} ({_FILTER_ERROR}): no filter script at {script}",
            identifier,
            _FILTER_ERROR,
        )
    argv = (
        bun,
        "run",
        str(script),
        "--settings",
        json.dumps(settings, ensure_ascii=False),
        "--command",
        command,
    )
    # WHY: argv is fixed; only bun and the filter path are named. The filter's
    # one-line verdict is protocol output, so it stays hidden and byte-exact.
    try:
        completed = stream.run(
            argv,
            display=stream.Display.HIDDEN,
            label=_LABEL,
            reason=stream.HiddenReason.PROTOCOL,
            input=payload,
            check=False,
        )
    except OSError:
        return _Verdict(
            "ask",
            f"{identifier} ({_FILTER_ERROR}): the filter could not run",
            identifier,
            _FILTER_ERROR,
        )
    # WHY the filter's stderr is forwarded rather than parsed: it is a diagnostic,
    # and merging it into the line would make it read as the verdict.
    if completed.stderr:
        stream.forward_text(sys.stderr, completed.stderr)
    if completed.returncode != 0:
        return _Verdict(
            "ask",
            f"{identifier} ({_FILTER_ERROR}): the filter exited non-zero",
            identifier,
            _FILTER_ERROR,
        )
    parsed = _parse_line(completed.stdout)
    if parsed is None:
        return _Verdict(
            "ask",
            f"{identifier} ({_FILTER_ERROR}): the filter printed no decision line",
            identifier,
            _FILTER_ERROR,
        )
    decision, rule, reason = parsed
    return _Verdict(decision, f"{identifier} ({rule}): {reason}", identifier, rule)


def _parse_line(stdout: str) -> tuple[str, str, str] | None:
    """Return the verdict a filter printed, or ``None`` when the protocol was broken.

    The protocol is one verdict per filter. A second line is an answer a harness
    reading the whole stdout could act on, and empty lines are dropped first so a
    blank line ahead of a verdict is not a second answer.
    """
    lines = [line for line in stdout.split("\n") if line]
    if len(lines) != 1:
        return None
    fields = lines[0].split("\t")
    if len(fields) != 3:
        return None
    decision, rule, reason = fields
    if decision not in ("allow", "deny"):
        decision = "ask"
    return decision, rule, reason


def render(harness: str, document: Mapping[str, JSON]) -> str:
    """Return ``document`` in the vocabulary ``harness`` parses."""
    decision = _text(document.get("decision"))
    if harness == "cursor":
        return json.dumps({"permission": decision}) + "\n"
    if harness in ("claude", "copilot"):
        return (
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": decision,
                        "permissionDecisionReason": _text(document.get("reason")),
                    }
                }
            )
            + "\n"
        )
    return json.dumps(document, ensure_ascii=False) + "\n"


def _finish(
    harness: str,
    outcome: Decision,
    *,
    rule: str,
    payload: str,
    description: str,
    started: int,
    filter_name: str = "",
    tool: str = "hook",
) -> int:
    """Audit the verdict, then print the document the harness parses.

    An ``allow`` or ``deny`` is final. Anything else is put to the approval
    resolver, because the runner never allows by omission.
    """
    _audit(
        harness,
        outcome.decision,
        filter_name=filter_name,
        rule=rule,
        payload=payload,
        description=description,
        started=started,
    )
    if outcome.decision in ("allow", "deny"):
        sys.stdout.write(render(harness, outcome.document()))
        return 0

    resolved = _resolve(harness, tool, description)
    sys.stdout.write(render(harness, (resolved or outcome).document()))
    return 0


def _resolve(harness: str, tool: str, description: str) -> Decision | None:
    """Ask the approval resolver, returning ``None`` when it cannot answer.

    The resolver owns the reason when it decides, so a source that timed out
    explains itself in the harness prompt.
    """

    resolved = request_approval.resolve(harness, tool, description)
    if resolved is None:
        _warn(
            "the approval resolver printed no valid decision document: asking locally"
        )
        return None
    if resolved.decision != "ask":
        return resolved
    return None


def _unused_validate(raw: str) -> Decision | None:
    """Return the resolver's document when it satisfies the contract, else ``None``.

    A document that fails any field of ``decision-contract.schema.json`` is not a
    decision, so the runner keeps the caller's own ``ask``.
    """
    try:
        parsed = loads(raw)
    except ValueError:
        return None
    if not isinstance(parsed, Mapping):
        return None
    document = cast("Mapping[str, JSON]", parsed)
    expected = sorted(
        ("version", "decision", "reason", "source", "timeouts", "timedOutSources")
    )
    if sorted(document) != expected:
        return None
    if document.get("version") != 1:
        return None
    decision = document.get("decision")
    if decision not in ("allow", "deny", "ask"):
        return None
    reason = document.get("reason")
    if not isinstance(reason, str):
        return None
    source = document.get("source")
    if source not in _SOURCES:
        return None
    timeouts = document.get("timeouts")
    if not isinstance(timeouts, Mapping):
        return None
    if dict(cast("Mapping[str, JSON]", timeouts)) != TIMEOUTS:
        return None
    timed_out = document.get("timedOutSources")
    if not isinstance(timed_out, (list, tuple)):
        return None
    names: list[str] = []
    for name in timed_out:
        if name not in ("hermes", "prompt"):
            return None
        names.append(cast("str", name))
    return Decision(
        cast("str", decision),
        reason,
        cast("str", source),
        tuple(names),
    )


def _audit(
    harness: str,
    decision: str,
    *,
    filter_name: str,
    rule: str,
    payload: str,
    description: str,
    started: int,
) -> None:
    """Record the verdict, warning rather than failing when the append fails."""
    try:
        harness_audit.record(
            context.log_dir(),
            kind="filter",
            harness=harness,
            decision=decision,
            source="filter" if filter_name else "none",
            filter_name=filter_name,
            rule=rule,
            latency_ms=harness_audit.now_ms() - started,
            text=harness_audit.summary(description),
            payload_digest=harness_audit.digest(payload),
        )
    except (OSError, ValueError, console.SvcError) as cause:
        _warn(f"could not write the harness audit log ({cause})")


def _describe(payload: str) -> tuple[str, str]:
    """Return the tool the harness named and a one-line description of the payload."""
    tool = "hook"
    description = payload[:_DESCRIPTION_CHARS].replace("\n", " ")
    stripped = payload.lstrip()
    if not stripped.startswith("{"):
        return tool, description
    try:
        parsed = loads(stripped)
    except ValueError:
        return tool, description
    if not isinstance(parsed, Mapping):
        return tool, description
    document = cast("Mapping[str, JSON]", parsed)
    for key in ("tool_name", "tool", "hook_event_name"):
        found = document.get(key)
        if isinstance(found, str) and found:
            return found, description
    return tool, description


def _command(payload: str) -> str:
    """Return the shell command the payload carries, or the empty string.

    A payload that is JSON behind leading whitespace is still JSON; reading it as
    raw text would hand the deletion patterns a string they cannot match, which
    reads as allow.
    """
    stripped = payload.lstrip()
    if not stripped:
        return ""
    if not stripped.startswith("{"):
        return payload
    try:
        parsed = loads(stripped)
    except ValueError:
        return ""
    if not isinstance(parsed, Mapping):
        return ""
    document = cast("Mapping[str, JSON]", parsed)
    found = document.get("command")
    if isinstance(found, str) and found:
        return found
    tool_input = document.get("tool_input")
    if isinstance(tool_input, Mapping):
        nested = cast("Mapping[str, JSON]", tool_input).get("command")
        if isinstance(nested, str):
            return nested
    return ""


def _entries(registry: Path) -> list[Mapping[str, JSON]] | None:
    """Return the enabled registry entries, or ``None`` when the file is unreadable."""
    try:
        raw = registry.read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        parsed = loads(raw)
    except ValueError:
        return None
    if not isinstance(parsed, Mapping):
        return None
    declared = cast("Mapping[str, JSON]", parsed).get("filters")
    if not isinstance(declared, (list, tuple)):
        return None
    enabled: list[Mapping[str, JSON]] = []
    for entry in declared:
        if not isinstance(entry, Mapping):
            continue
        item = cast("Mapping[str, JSON]", entry)
        if item.get("enabled") is True:
            enabled.append({"id": item.get("id"), "settings": item.get("settings")})
    return enabled


def _repository_root() -> Path | None:
    """Return the live checkout's root, or ``None`` when it cannot be resolved.

    The registry is data the runner reads from the live checkout rather than from
    the store, so a new filter takes effect without an apply.
    """
    for candidate in Path(__file__).resolve().parents:
        if (candidate / "src" / "nucleus_utils" / "configs").is_dir():
            return candidate
    return None


def _report_sandbox(harness: str, payload: str) -> None:
    """Record the sandbox state this turn saw, best effort.

    Recording must never change the filter decision, so the outcome is ignored.
    """
    if not harness:
        return

    _ = payload
    sandbox.run((harness, "--format", "check"))


def _text(value: JSON) -> str:
    """Return ``value`` as a string, or the empty string when it names nothing."""
    return value if isinstance(value, str) else ""


def _reason(token: str, detail: str) -> str:
    """Return the reason line a runner-level outcome carries."""
    return f"nucleus utils harness decide-call ({token}): {detail}"


def _warn(message: str) -> None:
    """Write one warning line to stderr, the channel a hook may use."""
    sys.stderr.write(f"decide-call: {message}\n")
