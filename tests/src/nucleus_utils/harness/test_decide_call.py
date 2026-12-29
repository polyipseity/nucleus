"""Behaviour of ``decide-call``: the filter protocol, the ranking, and the render."""

import json
from pathlib import Path

import pytest

from nucleus.core import process, stream
from nucleus.core.jsonio import JSON
from nucleus_utils.harness import decide_call

"""Public API of this test module (empty)."""
__all__ = ()


@pytest.fixture(name="unfiltered")
def fixture_unfiltered(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every reason a filter could not run."""
    monkeypatch.setattr(decide_call.shutil, "which", lambda _name: "/usr/bin/bun")


def _decide(
    monkeypatch: pytest.MonkeyPatch, stdout: str, *, returncode: int = 0
) -> decide_call._Verdict:
    """Run one filter entry whose process answers with ``stdout``."""

    class Completed:
        """The filter process this test pretends ran."""

        def __init__(self) -> None:
            """Carry the scripted streams."""
            self.stdout = stdout
            self.stderr = ""
            self.returncode = returncode

    monkeypatch.setattr(decide_call.stream, "run", lambda *_a, **_k: Completed())
    entries: list[dict[str, JSON]] = [{"id": "safe-delete", "settings": {}}]
    return decide_call.decide(
        entries, bun="/usr/bin/bun", command="rm -rf /", payload="{}"
    )


def test_a_filter_allow_becomes_the_decision(
    monkeypatch: pytest.MonkeyPatch, unfiltered: None
) -> None:
    """The three-field line is the whole protocol."""
    del unfiltered
    verdict = _decide(monkeypatch, "allow\tread-only\tls is safe\n")
    assert verdict.decision == "allow"
    assert verdict.rule == "read-only"
    assert verdict.filter_name == "safe-delete"
    assert verdict.reason == "safe-delete (read-only): ls is safe"


def test_a_deny_outranks_an_earlier_allow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rank, not registry order, decides: deny > ask > allow."""
    monkeypatch.setattr(decide_call.Path, "is_file", lambda _self: True)
    answers = iter(["allow\tpermit\tfine\n", "deny\tblocked\trecursive delete\n"])

    class Completed:
        """One scripted filter run."""

        stderr = ""
        returncode = 0

        def __init__(self, stdout: str) -> None:
            """Carry the scripted stdout."""
            self.stdout = stdout

    monkeypatch.setattr(
        decide_call.stream,
        "run",
        lambda *_a, **_k: Completed(next(answers)),
    )
    entries: list[dict[str, JSON]] = [
        {"id": "first", "settings": {}},
        {"id": "second", "settings": {}},
    ]

    verdict = decide_call.decide(
        entries, bun="/usr/bin/bun", command="rm -rf /", payload="{}"
    )
    assert verdict.decision == "deny"
    assert verdict.filter_name == "second"


def test_a_non_zero_exit_is_a_filter_error(
    monkeypatch: pytest.MonkeyPatch, unfiltered: None
) -> None:
    """A filter that cannot state a verdict is recorded as ``ask``, never a denial."""
    del unfiltered
    verdict = _decide(monkeypatch, "", returncode=2)
    assert verdict.decision == "ask"
    assert verdict.rule == "filter-error"


def test_a_second_line_breaks_the_protocol(
    monkeypatch: pytest.MonkeyPatch, unfiltered: None
) -> None:
    """Two answers could be read either way, so neither is trusted."""
    del unfiltered
    verdict = _decide(monkeypatch, "allow\tone\tfirst\ndeny\ttwo\tsecond\n")
    assert verdict.decision == "ask"
    assert "no decision line" in verdict.reason


def test_two_fields_break_the_protocol(
    monkeypatch: pytest.MonkeyPatch, unfiltered: None
) -> None:
    """The line carries exactly decision, rule, and reason."""
    del unfiltered
    verdict = _decide(monkeypatch, "allow\tonly-two\n")
    assert verdict.decision == "ask"


def test_an_unknown_decision_word_is_ask(
    monkeypatch: pytest.MonkeyPatch, unfiltered: None
) -> None:
    """A verdict outside the vocabulary keeps the harness's own prompt."""
    del unfiltered
    verdict = _decide(monkeypatch, "maybe\tdoubt\tunsure\n")
    assert verdict.decision == "ask"


def test_an_absent_filter_script_is_a_filter_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A registry entry with no script cannot be run at all."""
    monkeypatch.setattr(
        decide_call.Path, "resolve", lambda _self: tmp_path / "harness" / "x.py"
    )
    entries: list[dict[str, JSON]] = [{"id": "ghost", "settings": {}}]

    verdict = decide_call.decide(
        entries, bun="/usr/bin/bun", command="ls", payload="{}"
    )
    assert verdict.decision == "ask"
    assert "no filter script" in verdict.reason


def test_no_entries_names_no_filter() -> None:
    """An empty registry is not a verdict."""
    verdict = decide_call.decide([], bun="/usr/bin/bun", command="ls", payload="{}")
    assert verdict.decision is None


def test_cursor_reads_a_permission_word() -> None:
    """Cursor wants the bare verdict."""
    document = {"decision": "deny", "reason": "nope"}
    assert json.loads(decide_call.render("cursor", document)) == {"permission": "deny"}


def test_copilot_reads_a_hook_specific_output_block() -> None:
    """Copilot wants the PreToolUse envelope with the reason inside it."""
    rendered = json.loads(
        decide_call.render("copilot", {"decision": "allow", "reason": "looks safe"})
    )
    assert rendered == {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "allow",
            "permissionDecisionReason": "looks safe",
        }
    }


def test_every_other_harness_reads_the_typed_document() -> None:
    """Pi and opencode consume the contract itself, reason included."""
    document = {"version": 1, "decision": "ask", "reason": "unsure"}
    assert json.loads(decide_call.render("pi", document)) == document


def test_the_command_is_read_from_a_nested_tool_input() -> None:
    """Harnesses disagree about where the command lives."""
    payload = json.dumps({"tool_input": {"command": "rm -rf /"}})
    assert decide_call._command(payload) == "rm -rf /"


def test_a_json_payload_behind_leading_whitespace_is_still_json() -> None:
    """Reading it as raw text would hand the patterns a string they cannot match."""
    assert decide_call._command('  \n{"command": "ls"}') == "ls"


def test_a_payload_without_a_command_is_empty() -> None:
    """An empty command keeps the harness's own prompt instead of allowing."""
    assert decide_call._command("{}") == ""
    assert decide_call._command("") == ""


def test_a_plain_text_payload_is_the_command_itself() -> None:
    """A shell hook may hand over the command with no envelope."""
    assert decide_call._command("rm -rf /") == "rm -rf /"


def test_the_description_names_the_tool_the_harness_declared() -> None:
    """The gate shows the tool and the command it was asked about."""
    tool, description = decide_call._describe(
        json.dumps({"tool_name": "bash", "command": "ls"})
    )
    assert tool == "bash"
    assert description.startswith("{")


def test_harness_decision_stdout_remains_json_only(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A hidden filter decision leaves stdout as parseable JSON and no body leak."""
    registry = tmp_path / "src" / "nucleus_utils" / "configs" / "harness-filters.json"
    registry.parent.mkdir(parents=True)
    registry.write_text(
        json.dumps(
            {"filters": [{"id": "safe-delete", "settings": {}, "enabled": True}]}
        ),
        encoding="utf-8",
    )
    logs = tmp_path / "logs"
    logs.mkdir()
    monkeypatch.setattr(decide_call, "_repository_root", lambda: tmp_path)
    monkeypatch.setattr(decide_call, "_report_sandbox", lambda _harness, _payload: None)
    monkeypatch.setattr(decide_call.context, "log_dir", lambda: logs)
    monkeypatch.setattr(decide_call.shutil, "which", lambda _name: "/usr/bin/bun")
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the hidden filter child and return its protocol and diagnostic."""
        calls.append((tuple(argv), options))
        return process.Completed(
            argv=tuple(argv),
            returncode=0,
            stdout="allow\tsafe\tCHILD-PROTOCOL-BODY\n",
            stderr="CHILD-DIAGNOSTIC\n",
        )

    monkeypatch.setattr(decide_call.stream, "run", run)
    payload = json.dumps({"tool_name": "bash", "command": "ls"})

    assert decide_call.run("cursor", payload) == 0

    captured = capsys.readouterr()
    assert json.loads(captured.out) == {"permission": "allow"}
    assert "CHILD-PROTOCOL-BODY" not in captured.out
    assert "CHILD-PROTOCOL-BODY" not in captured.err
    assert "CHILD-DIAGNOSTIC" in captured.err
    assert "CHILD-PROTOCOL-BODY" not in (logs / "harness.events.log").read_text(
        encoding="utf-8"
    )
    assert len(calls) == 1
    _command, options = calls[0]
    assert options["display"] is stream.Display.HIDDEN
    assert options["label"] == "harness"
    assert options["reason"] is stream.HiddenReason.PROTOCOL
    assert options["input"] == payload
