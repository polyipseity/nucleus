"""Behaviour of ``request-approval``: the gate, the sources, and the typed deny."""

import json
import os
import time
from pathlib import Path
from typing import cast

import pytest

from nucleus.core import process, stream
from nucleus.core.jsonio import JSON
from nucleus_logs.console import LogsError
from nucleus_utils.harness import contract, request_approval, send_notification
from tests.src.nucleus_utils.support import point_home

"""Public API of this test module (empty)."""
__all__ = ()


@pytest.fixture(name="home")
def fixture_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the config home and the user root at one temporary tree."""
    point_home(monkeypatch, tmp_path)
    state = tmp_path / ".local" / "state" / "nucleus"
    state.mkdir(parents=True)
    monkeypatch.setattr(request_approval.context, "user_root", lambda: tmp_path)
    monkeypatch.setattr(request_approval.context, "log_dir", lambda: tmp_path / "logs")
    (tmp_path / "logs").mkdir()
    return tmp_path


def _config(home: Path, section: dict[str, object]) -> None:
    """Write the harness-approval section the gate reads."""
    path = home / ".local" / "state" / "nucleus" / "config.json"
    path.write_text(json.dumps({"harness-approval": section}), encoding="utf-8")


def _approval(argv: tuple[str, ...], payload: str) -> int:
    """Run ``request-approval`` from its positional test argv."""
    harness = argv[0] if len(argv) > 0 else ""
    tool = argv[1] if len(argv) > 1 else ""
    summary = argv[2] if len(argv) > 2 else ""
    timeout = argv[3] if len(argv) > 3 else ""
    return request_approval.run(harness, tool, summary, timeout, payload)


def _run(capsys: pytest.CaptureFixture[str], *argv: str) -> dict[str, JSON]:
    """Run the verb and return the document it printed."""
    assert _approval(argv, "") == 0
    return dict(cast("dict[str, JSON]", json.loads(capsys.readouterr().out)))


def test_stdin_payload_supplies_missing_tool_and_summary(
    home: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A hook payload supplies tool and summary when positional values are absent."""
    del home
    seen: list[tuple[str, str, str, str]] = []
    tool = "bash & calc"
    summary = "project & rm 'x y' | echo %PATH%"
    monkeypatch.setattr(
        request_approval,
        "_resolve",
        lambda harness, tool_arg, summary_arg, timeout: (
            seen.append((harness, tool_arg, summary_arg, timeout))
            or contract.Decision("ask", "no answer")
        ),
    )

    payload = json.dumps({"tool": tool, "summary": summary})
    assert _approval(("opencode",), payload) == 0
    assert seen == [("opencode", tool, summary, "")]
    captured = capsys.readouterr()
    assert captured.err == ""
    document = cast("dict[str, JSON]", json.loads(captured.out))
    assert document["decision"] == "ask"


def test_positional_tool_and_summary_win_over_stdin_payload(
    home: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Existing positional callers keep their values even when stdin also carries JSON."""
    del home
    seen: list[tuple[str, str, str, str]] = []
    monkeypatch.setattr(
        request_approval,
        "_resolve",
        lambda harness, tool, summary, timeout: (
            seen.append((harness, tool, summary, timeout))
            or contract.Decision("ask", "no answer")
        ),
    )

    payload = json.dumps({"tool": "python", "summary": "ignored"})
    assert _approval(("opencode", "bash", "rm x", "5"), payload) == 0
    assert seen == [("opencode", "bash", "rm x", "5")]
    capsys.readouterr()


def test_stdin_payload_non_string_fields_are_ignored(
    home: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only valid string payload fields can replace missing positional values."""
    del home
    seen: list[tuple[str, str, str, str]] = []
    monkeypatch.setattr(
        request_approval,
        "_resolve",
        lambda harness, tool, summary, timeout: (
            seen.append((harness, tool, summary, timeout))
            or contract.Decision("ask", "no answer")
        ),
    )

    payload = json.dumps({"tool": 7, "summary": ["x"]})
    assert _approval(("opencode",), payload) == 0
    assert seen == [("opencode", "", "", "")]
    captured = capsys.readouterr()
    assert "usage:" not in captured.err


def test_no_sources_answers_ask(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The hooks stay wired while the gate decides nothing."""
    _config(home, {"sources": []})
    document = _run(capsys, "pi", "bash", "rm x")
    assert document["decision"] == "ask"
    assert document["source"] == "none"
    assert document["reason"] == "no approval sources enabled"


def test_a_rejected_audit_record_still_prints_the_document_and_warns(
    home: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A record the audit log rejects must warn, not fail the approval hook."""
    _config(home, {"sources": []})

    def reject(*_args: object, **_kwargs: object) -> None:
        """Refuse the record the way the schema-backed writer does."""
        raise LogsError("approval events do not carry filter or rule")

    monkeypatch.setattr(request_approval.harness_audit, "record", reject)

    assert _approval(("pi", "bash", "rm x"), "") == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["decision"] == "ask"
    assert "could not write the harness audit log" in captured.err


def test_disabled_notifications_answer_ask(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The outer toggle answers before any source is consulted."""
    path = home / ".local" / "state" / "nucleus" / "config.json"
    path.write_text('{"harness-notify": {"enable": false}}', encoding="utf-8")

    document = _run(capsys, "pi", "bash", "rm x")
    assert document["decision"] == "ask"
    assert document["reason"] == "harness notifications are disabled"


def test_disabled_approval_answers_ask(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The approval gate can be disabled independently of notifications."""
    _config(home, {"enable": False, "sources": ["smoke-signal"]})
    document = _run(capsys, "pi", "bash", "rm x")
    assert document["decision"] == "ask"
    assert document["source"] == "none"
    assert document["reason"] == "harness approval is disabled"


def test_an_unknown_source_is_a_typed_deny(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A source this gate cannot consult must not silently allow."""
    _config(home, {"sources": ["smoke-signal"]})
    document = _run(capsys, "pi", "bash", "rm x")
    assert document["decision"] == "deny"
    assert document["source"] == "resolver-error"


def test_a_bad_timeout_is_a_typed_deny(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A wait that is not a whole number of seconds cannot be honoured."""
    _config(home, {"sources": ["prompt"], "timeout-seconds": {"prompt": "soon"}})
    document = _run(capsys, "pi", "bash", "rm x")
    assert document["decision"] == "deny"
    assert "whole number of seconds" in cast("str", document["reason"])


def test_a_positional_override_replaces_every_wait(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A caller bounds the whole wait without knowing the sources."""
    _config(home, {"sources": ["prompt"], "timeout-seconds": {"prompt": 900}})
    seen: list[dict[str, int]] = []
    monkeypatch.setattr(
        request_approval,
        "_race",
        lambda *_a, **kwargs: (
            seen.append(dict(cast("dict[str, int]", kwargs["waits"])))
            or contract.Decision("ask", "no answer")
        ),
    )

    request_approval.resolve("pi", "bash", "rm x", "5")
    assert seen == [{"hermes": 5, "prompt": 5}]


def test_the_document_always_reports_the_contract_bounds() -> None:
    """A caller's override never rewrites the shape the schema declares."""
    document = contract.Decision("ask", "no source").document()
    assert document["timeouts"] == {"hermes": 300, "prompt": 600}
    assert document["version"] == 1


def test_a_terminal_answer_of_y_allows() -> None:
    """The prompt reads a line, and ``y`` is an answer."""
    assert _word("y") == "allow"


def test_a_terminal_answer_of_no_denies() -> None:
    """``n`` and its spelled-out form both deny."""
    assert _word("n") == "deny"
    assert _word("dont") == "deny"


def test_a_terminal_answer_of_anything_else_is_no_answer() -> None:
    """A stray Enter or a correction must not decide a command."""
    assert _word("") is None
    assert _word("what?") is None


def _word(text: str) -> str | None:
    """Return the decision a typed line carries, or ``None`` when it carries none."""
    folded = "".join(text.split()).casefold()
    if folded in request_approval._ALLOW:
        return "allow"
    if folded in request_approval._DENY:
        return "deny"
    return None


def test_the_bridge_publishes_an_atomic_request(home: Path) -> None:
    """The plugin lists requests with a glob, so one must never appear half-written."""
    bridge = request_approval._Bridge(
        harness="pi",
        tool="bash",
        summary="rm x",
        waits={"hermes": 300, "prompt": 600},
        sources={"hermes"},
    )
    bridge.publish()

    published = (
        home / "state" / "harness-bridge" / "requests" / f"{bridge.identifier}.json"
    )
    document = json.loads(published.read_text(encoding="utf-8"))
    assert document["harness"] == "pi"
    assert document["tool"] == "bash"
    assert not published.with_suffix(".json.tmp").exists()


def test_the_bridge_reads_a_published_answer(home: Path) -> None:
    """The chat plugin answers by writing one file."""
    bridge = request_approval._Bridge(
        harness="pi",
        tool="bash",
        summary="rm x",
        waits={"hermes": 300},
        sources={"hermes"},
    )
    bridge.publish()
    response = (
        home / "state" / "harness-bridge" / "responses" / f"{bridge.identifier}.json"
    )
    response.write_text(
        json.dumps({"decision": "allow", "reason": "operator said yes"}),
        encoding="utf-8",
    )

    reply = bridge.poll()
    assert reply is not None
    assert reply.answer == "allow"
    assert reply.reason == "operator said yes"


def test_the_bridge_reports_no_answer_while_the_request_is_pending(
    home: Path,
) -> None:
    """An unanswered request keeps the race going."""
    bridge = request_approval._Bridge(
        harness="pi",
        tool="bash",
        summary="rm x",
        waits={"hermes": 300},
        sources={"hermes"},
    )
    bridge.publish()
    assert bridge.poll() is None


def test_the_bridge_consumes_both_files(home: Path) -> None:
    """An answered or abandoned request must stop showing in ``/harness status``."""
    bridge = request_approval._Bridge(
        harness="pi",
        tool="bash",
        summary="rm x",
        waits={"hermes": 300},
        sources={"hermes"},
    )
    bridge.publish()
    bridge.consume()

    requests = home / "state" / "harness-bridge" / "requests"
    assert list(requests.iterdir()) == []


def test_the_sweep_window_follows_the_longest_wait(home: Path) -> None:
    """A zero window would sweep the very request this run waits on."""
    indefinite = request_approval._Bridge(
        harness="pi",
        tool="bash",
        summary="rm x",
        waits={"hermes": 0},
        sources={"hermes"},
    )
    bounded = request_approval._Bridge(
        harness="pi",
        tool="bash",
        summary="rm x",
        waits={"hermes": 300},
        sources={"hermes"},
    )

    assert indefinite._window == request_approval._SWEEP_CEILING_SECONDS
    assert bounded._window == 1200


def test_the_sweep_removes_only_stale_state(home: Path) -> None:
    """An interrupted publish leaves a companion that would otherwise live forever."""
    # WHY a wide window: publish() tries the real transports, and a narrow sweep
    # would delete the live request under a loaded machine instead of the stale one.
    bridge = request_approval._Bridge(
        harness="pi",
        tool="bash",
        summary="rm x",
        waits={"hermes": 600},
        sources={"hermes"},
    )
    bridge.publish()
    stale = bridge._requests / "stale.json"
    stale.write_text("{}", encoding="utf-8")
    stale.touch()

    ancient = time.time() - 100_000
    os.utime(stale, (ancient, ancient))

    bridge._sweep()
    assert not stale.exists()
    assert bridge._request.exists()


def test_a_missing_harness_name_is_a_typed_deny(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The gate cannot ask about nothing, but it must still print a document."""
    document = _run(capsys, "", "bash", "rm x")
    assert document["decision"] == "deny"
    assert document["source"] == "resolver-error"


def test_request_approval_prompt_streams_without_child_leak(
    home: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Approval publishes through a hidden child while stdout stays one JSON document."""
    path = home / ".local" / "state" / "nucleus" / "config.json"
    path.write_text(
        json.dumps(
            {
                "harness-approval": {
                    "enable": True,
                    "sources": ["hermes"],
                    "timeout-seconds": {"hermes": 5},
                },
                "harness-notify": {"enable": True, "channels": ["telegram"]},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        send_notification.shutil,
        "which",
        lambda name: "/fake/hermes" if name == "hermes" else None,
    )
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the hidden notifier child and return its protocol and diagnostic."""
        calls.append((tuple(argv), options))
        return process.Completed(
            argv=tuple(argv),
            returncode=0,
            stdout="CHILD-PROTOCOL-SENTINEL\n",
            stderr="CHILD-DIAGNOSTIC\n",
        )

    monkeypatch.setattr(send_notification.stream, "run", run)
    monkeypatch.setattr(
        request_approval._Bridge,
        "poll",
        lambda _self: request_approval._Reply("allow", "approved"),
    )

    assert _approval(("pi", "bash", "rm x", "5"), "") == 0

    captured = capsys.readouterr()
    document = cast("dict[str, JSON]", json.loads(captured.out))
    assert document["decision"] == "allow"
    assert document["source"] == "hermes"
    assert "CHILD-PROTOCOL-SENTINEL" not in captured.out
    assert "CHILD-PROTOCOL-SENTINEL" not in captured.err
    assert "CHILD-DIAGNOSTIC" in captured.err
    assert "reply /harness approve" not in captured.out
    assert "reply /harness approve" not in captured.err
    assert len(calls) == 1
    _command, options = calls[0]
    assert options["display"] is stream.Display.HIDDEN
    assert options["label"] == "harness"
    assert options["reason"] is stream.HiddenReason.PROTOCOL
    body = options["input"]
    assert isinstance(body, str)
    assert body.startswith("bash: rm x (reply /harness approve ")
