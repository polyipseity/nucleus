"""Harness-bridge decisions land in the shared ``nucleus logs`` audit trail.

Each event kind is driven through its real entry point: an approval answered over
the Hermes file bridge, a notification, filter verdicts in both directions, a
review label read back by ``logs show --json``, and a failed audit write that
still leaves the hook's one decision document and exit 0.
"""

import json
import os
import shlex
import subprocess
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest

from tests.scripts_support import (
    REPO_ROOT,
    environment,
    nucleus_command,
    nucleus_command_argv,
    require_tool,
)

"""Public API of this test module (empty)."""
__all__ = ()


@dataclass(frozen=True, slots=True)
class _ApprovalResult:
    """The outcome of one approval hook run and the log it wrote."""

    audit: Path
    returncode: int
    stdout: str
    stderr: str


@dataclass(frozen=True, slots=True)
class _FilterResult:
    """The audit events written by the two filter verdict runs."""

    events: list[dict[str, object]]
    stdout: str
    stderr: str


def _write_config(home: Path, config: Mapping[str, object]) -> None:
    """Write the isolated nucleus config the hooks read through ``Path.home``."""
    config_dir = home / ".local" / "state" / "nucleus"
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "config.json").write_text(json.dumps(config) + "\n", encoding="utf-8")


def _reset_audit(log_dir: Path) -> Path:
    """Create an empty ``harness.events.log`` for one scenario and return its path."""
    log_dir.mkdir(parents=True, exist_ok=True)
    audit = log_dir / "harness.events.log"
    audit.write_text("", encoding="utf-8")
    return audit


def _write_hermes_stub(tmp_path: Path, bin_dir: Path) -> Path:
    """Write a fake ``hermes`` that records its argv and drains stdin."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    hermes_log = tmp_path / "hermes.log"
    hermes_log.write_text("", encoding="utf-8")
    stub = tmp_path / "hermes-stub.py"
    stub.write_text(
        "import os\n"
        "import sys\n"
        "from pathlib import Path\n"
        "data = sys.stdin.read()\n"
        "line = 'ARGV' + ''.join('\\x1f' + a for a in sys.argv[1:]) + '\\n'\n"
        "with Path(os.environ['HARNESS_LOGS_LOG']).open('a', encoding='utf-8') as f:\n"
        "    f.write(line)\n",
        encoding="utf-8",
    )
    if sys.platform == "win32":
        wrapper = bin_dir / "hermes.cmd"
        wrapper.write_text(
            f'@echo off\r\n"{sys.executable}" "{stub}" %*\r\n',
            encoding="utf-8",
            newline="",
        )
    else:
        wrapper = bin_dir / "hermes"
        wrapper.write_text(
            "#!/bin/sh\n"
            f'exec {shlex.quote(sys.executable)} {shlex.quote(str(stub))} "$@"\n',
            encoding="utf-8",
        )
        wrapper.chmod(0o755)
    return hermes_log


def _setup(
    tmp_path: Path, *, with_hermes: bool
) -> tuple[dict[str, str], Path, Path, Path]:
    """Build an isolated home, log root, and environment for one scenario."""
    home = tmp_path / "home"
    log_dir = tmp_path / "logs"
    user_root = home / ".local" / "share" / "nucleus"
    home.mkdir(parents=True)
    log_dir.mkdir(parents=True)
    user_root.mkdir(parents=True)
    bin_dir = tmp_path / "bin"
    if with_hermes:
        hermes_log = _write_hermes_stub(tmp_path, bin_dir)
    else:
        hermes_log = tmp_path / "hermes.log"
        hermes_log.write_text("", encoding="utf-8")
    base_path = os.environ.get("PATH", "")
    path = f"{bin_dir}{os.pathsep}{base_path}" if with_hermes else base_path
    env = environment(
        HOME=str(home),
        USERPROFILE=str(home),
        NUCLEUS_USER_ROOT=str(user_root),
        NUCLEUS_LOG_DIR=str(log_dir),
        NUCLEUS_REPO_ROOT=str(REPO_ROOT),
        PATH=path,
        HARNESS_LOGS_LOG=str(hermes_log),
    )
    return env, home, log_dir, user_root


def _read_events(audit: Path) -> list[dict[str, object]]:
    """Parse the non-empty JSON lines of one live audit log."""
    events: list[dict[str, object]] = []
    for line in audit.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        parsed: object = json.loads(line)
        assert isinstance(parsed, dict), line
        events.append(cast("dict[str, object]", parsed))
    return events


def _events_of(audit: Path, kind: str) -> list[dict[str, object]]:
    """Return the audit events whose ``kind`` equals ``kind``."""
    return [event for event in _read_events(audit) if event.get("kind") == kind]


def _only_field(audit: Path, kind: str, field: str) -> object:
    """Return one field of the single event of a kind, failing on a count mismatch."""
    events = _events_of(audit, kind)
    assert len(events) == 1, f"expected exactly one {kind} event, got {len(events)}"
    return events[0].get(field)


def _json_object(text: str) -> dict[str, object]:
    """Parse ``text`` as a JSON object."""
    parsed: object = json.loads(text)
    assert isinstance(parsed, dict), text
    return cast("dict[str, object]", parsed)


def _json_array(text: str) -> list[object]:
    """Parse ``text`` as a JSON array."""
    parsed: object = json.loads(text)
    assert isinstance(parsed, list), text
    return cast("list[object]", parsed)


def _run_approval(env: Mapping[str, str], user_root: Path) -> _ApprovalResult:
    """Run request-approval, answer its published request, and wait for exit."""
    argv = nucleus_command_argv(
        "utils",
        ("harness", "request-approval", "pi", "bash", "rm -rf build", "30"),
    )
    child_env = dict(env)
    child_env.pop("VIRTUAL_ENV", None)
    process = subprocess.Popen(
        list(argv),
        cwd=REPO_ROOT,
        env=child_env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    requests_dir = user_root / "state" / "harness-bridge" / "requests"
    request: Path | None = None
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if requests_dir.is_dir():
            candidates = sorted(
                path
                for path in requests_dir.iterdir()
                if path.is_file() and path.name.endswith(".json")
            )
            if candidates:
                request = candidates[0]
                break
        if process.poll() is not None:
            break
        time.sleep(0.1)
    audit = Path(env["NUCLEUS_LOG_DIR"]) / "harness.events.log"
    if request is None:
        if process.poll() is None:
            process.kill()
        out, err = process.communicate()
        return _ApprovalResult(audit=audit, returncode=1, stdout=out, stderr=err)
    responses_dir = user_root / "state" / "harness-bridge" / "responses"
    responses_dir.mkdir(parents=True, exist_ok=True)
    (responses_dir / request.name).write_text(
        json.dumps({"decision": "allow", "decided_by": "test"}),
        encoding="utf-8",
    )
    try:
        out, err = process.communicate(timeout=30)
    except subprocess.TimeoutExpired:
        process.kill()
        out, err = process.communicate()
        return _ApprovalResult(audit=audit, returncode=1, stdout=out, stderr=err)
    return _ApprovalResult(
        audit=audit,
        returncode=0 if process.returncode is None else process.returncode,
        stdout=out,
        stderr=err,
    )


@pytest.fixture(scope="module")
def approval_result(tmp_path_factory: pytest.TempPathFactory) -> _ApprovalResult:
    """Run one Hermes-approved request through the real hook entry point."""
    tmp_path = tmp_path_factory.mktemp("harness-log-approval")
    env, home, log_dir, user_root = _setup(tmp_path, with_hermes=True)
    _write_config(
        home,
        {
            "harness-notify": {"channels": ["telegram"]},
            "harness-approval": {
                "sources": ["hermes"],
                "timeout-seconds": {"hermes": 30},
            },
        },
    )
    _reset_audit(log_dir)
    return _run_approval(env, user_root)


@pytest.fixture(scope="module")
def filter_result(tmp_path_factory: pytest.TempPathFactory) -> _FilterResult:
    """Run a deny and an allow filter verdict through the real decide-call hook."""
    tmp_path = tmp_path_factory.mktemp("harness-log-filter")
    env, home, log_dir, _ = _setup(tmp_path, with_hermes=False)
    _write_config(home, {"harness-approval": {"sources": []}})
    audit = _reset_audit(log_dir)
    require_tool("bun")
    outputs: list[str] = []
    for command in ("/bin/rm -rf x", "ls -la"):
        completed = nucleus_command(
            "utils",
            ("harness", "decide-call", "pi"),
            env=env,
            input_text=json.dumps({"command": command}),
        )
        assert completed.returncode == 0, completed.stdout + completed.stderr
        outputs.append(completed.stderr)
    return _FilterResult(
        events=_events_of(audit, "filter"), stdout="", stderr="".join(outputs)
    )


def test_approval_prints_the_typed_decision_with_its_source(
    approval_result: _ApprovalResult,
) -> None:
    """An answered approval prints the typed decision document."""
    assert approval_result.returncode == 0, (
        f"rc={approval_result.returncode} err={approval_result.stderr}"
    )
    document = _json_object(approval_result.stdout)
    assert document.get("version") == 1, document
    assert document.get("decision") == "allow", document
    assert document.get("reason") == "hermes decision", document
    assert document.get("source") == "hermes", document
    assert document.get("timeouts") == {"hermes": 300, "prompt": 600}, document
    assert document.get("timedOutSources") == [], document


def test_approval_writes_one_event_with_its_source(
    approval_result: _ApprovalResult,
) -> None:
    """One approval decision writes exactly one event with its source."""
    assert len(_events_of(approval_result.audit, "approval")) == 1
    assert _only_field(approval_result.audit, "approval", "decision") == "allow"
    assert _only_field(approval_result.audit, "approval", "source") == "approval"
    assert _only_field(approval_result.audit, "approval", "filter") is None
    assert _only_field(approval_result.audit, "approval", "rule") is None


def test_notification_writes_one_notify_event(tmp_path: Path) -> None:
    """A notification records operation, outcome, and hash with no payload text."""
    env, home, log_dir, _ = _setup(tmp_path, with_hermes=True)
    _write_config(home, {"harness-notify": {"channels": ["telegram"]}})
    audit = _reset_audit(log_dir)
    completed = nucleus_command(
        "utils",
        ("harness", "send-notification", "pi", "done", "turn finished"),
        env=env,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert _only_field(audit, "notify", "harness") == "pi"
    assert _only_field(audit, "notify", "decision") == "delivered"
    assert _only_field(audit, "notify", "summary") is None
    digest = _only_field(audit, "notify", "digest")
    assert isinstance(digest, str) and len(digest) == 16
    assert "turn finished" not in audit.read_text(encoding="utf-8")


def test_filter_verdict_writes_its_identity_and_allow_included(
    filter_result: _FilterResult,
) -> None:
    """Filter verdicts record filter, rule, source, id, digest, ts, and latency."""
    deny = next(
        (event for event in filter_result.events if event.get("decision") == "deny"),
        None,
    )
    allow = next(
        (event for event in filter_result.events if event.get("decision") == "allow"),
        None,
    )
    assert deny is not None and allow is not None, filter_result.events
    assert deny.get("filter") == "safe-delete", deny
    assert deny.get("rule") == "native-path", deny
    assert deny.get("source") == "filter", deny
    assert allow.get("decision") == "allow", allow
    assert isinstance(deny.get("latency_ms"), (int, float)) and not isinstance(
        deny.get("latency_ms"), bool
    ), deny
    assert isinstance(deny.get("digest"), str) and deny.get("digest"), deny
    assert isinstance(deny.get("timestamp"), str) and deny.get("timestamp"), deny
    assert "ts" not in deny, deny
    assert deny.get("$schema"), deny
    assert isinstance(allow.get("latency_ms"), (int, float)) and not isinstance(
        allow.get("latency_ms"), bool
    ), allow
    assert isinstance(allow.get("digest"), str) and allow.get("digest"), allow
    assert isinstance(allow.get("timestamp"), str) and allow.get("timestamp"), allow
    assert "ts" not in allow, allow
    assert allow.get("$schema"), allow


def test_filter_runs_write_exactly_two_events(filter_result: _FilterResult) -> None:
    """Each of the two filter runs writes exactly one filter event."""
    assert len(filter_result.events) == 2, filter_result.events


def test_review_label_is_visible_through_logs_show(tmp_path: Path) -> None:
    """A review label lands in the same log and ``show --json`` reports it."""
    env, home, log_dir, _ = _setup(tmp_path, with_hermes=False)
    _write_config(home, {"harness-approval": {"sources": []}})
    audit = _reset_audit(log_dir)
    require_tool("bun")
    decided = nucleus_command(
        "utils",
        ("harness", "decide-call", "pi"),
        env=env,
        input_text=json.dumps({"command": "/bin/rm -rf x"}),
    )
    assert decided.returncode == 0, decided.stdout + decided.stderr
    events = _events_of(audit, "filter")
    assert events, "no filter event before labeling"
    raw_id = events[0].get("id")
    label_id = raw_id if isinstance(raw_id, str) and raw_id else ""
    assert label_id and label_id != "null", f"bad id: {raw_id!r}"
    labeled = nucleus_command(
        "logs",
        ("label", label_id, "false-allow", "--note", "allowed a deletion"),
        env=env,
    )
    assert labeled.returncode == 0, labeled.stdout + labeled.stderr
    shown = nucleus_command("logs", ("show", "harness.events", "--json"), env=env)
    assert shown.returncode == 0, shown.stdout + shown.stderr
    rows = _json_array(shown.stdout)
    found = any(
        isinstance(row, Mapping)
        and cast("Mapping[str, object]", row).get("kind") == "label"
        and cast("Mapping[str, object]", row).get("id") == label_id
        and cast("Mapping[str, object]", row).get("verdict") == "false-allow"
        for row in rows
    )
    assert found, shown.stdout


def test_failed_audit_write_still_prints_one_document_and_exits_zero(
    tmp_path: Path,
) -> None:
    """A log root that cannot be written still leaves the deny document and exit 0."""
    env, home, _, _ = _setup(tmp_path, with_hermes=False)
    _write_config(home, {"harness-approval": {"sources": []}})
    blocked = tmp_path / "blocked"
    blocked.write_text("not a directory\n", encoding="utf-8")
    blocked_env = dict(env)
    blocked_env["NUCLEUS_LOG_DIR"] = str(blocked / "logs")
    require_tool("bun")
    completed = nucleus_command(
        "utils",
        ("harness", "decide-call", "copilot"),
        env=blocked_env,
        input_text=json.dumps({"command": "/bin/rm -rf x"}),
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    document = _json_object(completed.stdout)
    hook = document.get("hookSpecificOutput")
    assert isinstance(hook, Mapping), completed.stdout
    assert cast("Mapping[str, object]", hook).get("permissionDecision") == "deny"
