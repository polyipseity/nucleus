"""Behaviour of ``nucleus utils harness report-sandbox``: records, transitions, and formats."""

import io
import json
import os
import sys
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import pytest

from nucleus import Invocation
from nucleus.core import jsonio
from nucleus.core.jsonio import JSON
from nucleus_utils import main

"""Public API of this test module (empty)."""
__all__ = ()

"""The block a first observation inside the sandbox emits."""
_SANDBOXED = (
    "You are inside the srt sandbox. The repo and the granted scratch paths work "
    "normally, but the fence is real: network destinations and Unix sockets are "
    "allowlisted, some paths are read-only, git config hooks and secrets are "
    "protected, and deletions land in the Trash through the safe wrapper (Finder "
    "'Put Back' is unavailable because Apple Events are denied). If a command "
    "fails with a permission or socket error, assume the fence before assuming a "
    "bug, say what you need, and use `pi-unrestricted` only when the task "
    "genuinely needs the unsandboxed host.\n"
)

"""The block a first observation outside the sandbox emits."""
_UNSANDBOXED = (
    "You are outside the srt sandbox, so the full host is reachable. That is more "
    "power than the sandboxed default, so treat deletions, secrets, and network "
    "calls with extra care; the safe-delete rules still apply, and a command that "
    "worked here may be blocked in the sandbox when you switch back.\n"
)
"""The exact notice a transition from sandboxed to unsandboxed emits."""
_TRANSITION_TO_UNSANDBOXED = (
    "Sandbox state changed: sandboxed -> unsandboxed. "
    "You are outside the srt sandbox, so the full host is reachable. That is more "
    "power than the sandboxed default, so treat deletions, secrets, and network "
    "calls with extra care; the safe-delete rules still apply, and a command that "
    "worked here may be blocked in the sandbox when you switch back.\n"
)

"""The exact notice a transition from unsandboxed to sandboxed emits."""
_TRANSITION_TO_SANDBOXED = (
    "Sandbox state changed: unsandboxed -> sandboxed. "
    "You are inside the srt sandbox. The repo and the granted scratch paths work "
    "normally, but the fence is real: network destinations and Unix sockets are "
    "allowlisted, some paths are read-only, git config hooks and secrets are "
    "protected, and deletions land in the Trash through the safe wrapper (Finder "
    "'Put Back' is unavailable because Apple Events are denied). If a command "
    "fails with a permission or socket error, assume the fence before assuming a "
    "bug, say what you need, and use `pi-unrestricted` only when the task "
    "genuinely needs the unsandboxed host.\n"
)


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolate ``HOME`` and the Windows USER root for one case."""
    home_dir = tmp_path / "home"
    home_dir.mkdir()
    monkeypatch.setenv("HOME", str(home_dir))
    monkeypatch.setenv("USERPROFILE", str(home_dir))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path / "programdata"))
    return home_dir


def _user_root() -> Path:
    """Return the USER root of the current test host the way the host defines it."""
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "nucleus"
    if sys.platform == "win32":
        return Path(os.environ["LOCALAPPDATA"]) / "nucleus"
    return Path.home() / ".local" / "share" / "nucleus"


def _record(harness: str) -> Path:
    """Return the record file for one harness."""
    return _user_root() / "state" / "harness-bridge" / "sandbox" / f"{harness}.json"


def _run(
    monkeypatch: pytest.MonkeyPatch,
    *args: str,
    runtime: str | None = None,
    payload: str = "",
) -> int:
    """Call ``report-sandbox`` in-process with an isolated environment and stdin."""
    if runtime is None:
        monkeypatch.delenv("SANDBOX_RUNTIME", raising=False)
    else:
        monkeypatch.setenv("SANDBOX_RUNTIME", runtime)
    monkeypatch.setattr(sys, "stdin", io.StringIO(payload))
    return main(
        Invocation("utils", ("harness", "report-sandbox", *args), frozenset(), {})
    )


def _state(path: Path, session: str) -> str:
    """Return the recorded state for ``session``, or ``missing``."""
    document = cast("Mapping[str, JSON]", jsonio.read(path))
    sessions = cast("Mapping[str, JSON]", document["sessions"])
    entry = sessions.get(session)
    if not isinstance(entry, Mapping):
        return "missing"
    return str(cast("Mapping[str, JSON]", entry)["state"])


def _config(home: Path, document: str) -> None:
    """Write the runtime config the gate reads."""
    path = home / ".local" / "state" / "nucleus" / "config.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(document, encoding="utf-8")


def test_an_unknown_sandboxed_session_emits_the_full_block_and_records(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A first observation inside the sandbox emits the sandboxed block and stores it."""
    assert (
        _run(monkeypatch, "pi", "--format", "text", "--session-id", "s1", runtime="1")
        == 0
    )

    assert capsys.readouterr().out == _SANDBOXED
    assert _state(_record("pi"), "s1") == "sandboxed"


def test_an_unknown_unsandboxed_session_emits_the_full_block_and_records(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A first observation outside the sandbox emits the unsandboxed block."""
    assert _run(monkeypatch, "pi", "--format", "text", "--session-id", "s1") == 0

    assert capsys.readouterr().out == _UNSANDBOXED
    assert _state(_record("pi"), "s1") == "unsandboxed"


def test_a_transition_names_both_states_and_the_consequence(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Sandboxed to unsandboxed emits exactly one notice ending in one newline."""
    assert (
        _run(monkeypatch, "pi", "--format", "text", "--session-id", "s1", runtime="1")
        == 0
    )
    capsys.readouterr()

    assert _run(monkeypatch, "pi", "--format", "text", "--session-id", "s1") == 0

    assert capsys.readouterr().out == _TRANSITION_TO_UNSANDBOXED


def test_a_transition_back_to_the_sandbox_names_the_fence(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Unsandboxed to sandboxed emits exactly one notice ending in one newline."""
    assert _run(monkeypatch, "pi", "--format", "text", "--session-id", "s1") == 0
    capsys.readouterr()

    assert (
        _run(monkeypatch, "pi", "--format", "text", "--session-id", "s1", runtime="1")
        == 0
    )

    assert capsys.readouterr().out == _TRANSITION_TO_SANDBOXED


def test_an_unchanged_state_emits_nothing_and_does_not_rewrite(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unchanged observation leaves stdout empty and the record byte-identical."""
    assert (
        _run(monkeypatch, "pi", "--format", "text", "--session-id", "s1", runtime="1")
        == 0
    )
    capsys.readouterr()
    path = _record("pi")
    before = path.read_bytes()

    assert (
        _run(monkeypatch, "pi", "--format", "text", "--session-id", "s1", runtime="1")
        == 0
    )

    assert capsys.readouterr().out == ""
    assert path.read_bytes() == before


def test_a_corrupt_record_is_reported_unknown_and_replaced(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unreadable record warns, counts as unknown, and is replaced with a valid one."""
    path = _record("pi")
    path.parent.mkdir(parents=True)
    path.write_text("{not json", encoding="utf-8")

    assert (
        _run(monkeypatch, "pi", "--format", "text", "--session-id", "s1", runtime="1")
        == 0
    )

    captured = capsys.readouterr()
    assert "corrupt or unreadable record" in captured.err
    assert captured.out == _SANDBOXED
    assert _state(path, "s1") == "sandboxed"


def test_pruning_drops_stale_sessions_and_caps_the_map(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Sessions older than 30 days disappear and a 61-entry map keeps the newest 50."""
    path = _record("pi")
    path.parent.mkdir(parents=True)
    old = (datetime.now(UTC) - timedelta(days=40)).strftime("%Y-%m-%dT%H:%M:%SZ")
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    sessions: dict[str, JSON] = {
        "old-session": {"state": "sandboxed", "evidence": "e", "observedAt": old}
    }
    for index in range(60):
        sessions[f"s{index:02d}"] = {
            "state": "sandboxed",
            "evidence": "e",
            "observedAt": now,
        }
    jsonio.write_atomic(path, {"version": 1, "sessions": sessions})

    assert (
        _run(
            monkeypatch,
            "pi",
            "--format",
            "text",
            "--session-id",
            "new",
            runtime="1",
        )
        == 0
    )
    assert capsys.readouterr().out == _SANDBOXED

    document = cast("Mapping[str, JSON]", jsonio.read(path))
    written = cast("Mapping[str, JSON]", document["sessions"])
    assert len(written) <= 50
    assert "old-session" not in written
    assert _state(path, "new") == "sandboxed"


def test_the_config_gate_records_but_does_not_inject(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``inject-on-change: false`` still advances the record while emitting nothing."""
    _config(home, '{"sandbox-context":{"inject-on-change":false}}')

    assert (
        _run(monkeypatch, "pi", "--format", "text", "--session-id", "s1", runtime="1")
        == 0
    )
    capsys.readouterr()
    assert _state(_record("pi"), "s1") == "sandboxed"

    assert _run(monkeypatch, "pi", "--format", "text", "--session-id", "s1") == 0
    assert capsys.readouterr().out == ""
    assert _state(_record("pi"), "s1") == "unsandboxed"


def test_the_claude_format_emits_a_user_prompt_submit_envelope(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The claude format wraps the block in the hook protocol document."""
    assert (
        _run(
            monkeypatch,
            "claude",
            "--format",
            "claude",
            "--session-id",
            "s1",
            runtime="1",
        )
        == 0
    )

    document = json.loads(capsys.readouterr().out)
    output = document["hookSpecificOutput"]
    assert output["hookEventName"] == "UserPromptSubmit"
    assert "inside the srt sandbox" in output["additionalContext"]


def test_the_check_format_records_without_emitting(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The check format stores the observation and prints nothing."""
    assert (
        _run(
            monkeypatch,
            "copilot",
            "--format",
            "check",
            "--session-id",
            "s1",
            runtime="1",
        )
        == 0
    )

    assert capsys.readouterr().out == ""
    assert _state(_record("copilot"), "s1") == "sandboxed"


def test_the_session_id_comes_from_the_payload_when_not_given(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A hook payload's ``session_id`` names the recorded session."""
    assert (
        _run(
            monkeypatch,
            "claude",
            "--format",
            "check",
            runtime="1",
            payload='{"session_id":"sess-123","prompt":"hi"}',
        )
        == 0
    )

    assert capsys.readouterr().out == ""
    assert _state(_record("claude"), "sess-123") == "sandboxed"


def test_a_missing_session_id_uses_the_default_key(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """No explicit and no payload identifier records under the literal ``default``."""
    assert _run(monkeypatch, "pi", "--format", "check", runtime="1") == 0

    assert capsys.readouterr().out == ""
    assert _state(_record("pi"), "default") == "sandboxed"


def test_an_unknown_format_is_refused(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unsupported output format exits non-zero and names the format."""
    assert _run(monkeypatch, "pi", "--format", "bogus") == 1

    assert "unknown report-sandbox format: bogus" in capsys.readouterr().err


def test_a_missing_harness_name_is_refused(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The verb needs a harness name to address a record."""
    assert _run(monkeypatch) == 1

    assert "report-sandbox requires a harness name" in capsys.readouterr().err
