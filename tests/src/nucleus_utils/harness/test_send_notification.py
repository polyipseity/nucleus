"""Behaviour of ``send-notification``: the body it picks, the cap, and the outcome."""

import json
import sys
from pathlib import Path
from typing import cast

import pytest

from nucleus.core import process, stream
from nucleus.core.jsonio import JSON
from nucleus_utils.harness import send_notification
from tests.src.nucleus_utils.support import point_home


def _send(argv: tuple[str, ...], payload: str) -> int:
    """Run ``send-notification`` from its simple positional test argv."""
    words = [word for word in argv if word != "--json"]
    harness = words[0] if len(words) > 0 else ""
    event = words[1] if len(words) > 1 else ""
    text = words[2] if len(words) > 2 else ""
    return send_notification.run(harness, event, text, "--json" in argv, payload)


"""Public API of this test module (empty)."""
__all__ = ()


@pytest.fixture(name="home")
def fixture_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the config home at one temporary tree."""
    point_home(monkeypatch, tmp_path)
    (tmp_path / ".local" / "state" / "nucleus").mkdir(parents=True)
    return tmp_path


def _config(home: Path, section: dict[str, object]) -> None:
    """Write the harness-notify section the hook reads."""
    path = home / ".local" / "state" / "nucleus" / "config.json"
    path.write_text(json.dumps({"harness-notify": section}), encoding="utf-8")


def _document(capsys: pytest.CaptureFixture[str]) -> dict[str, JSON]:
    """Return the ``--json`` document this hook printed."""
    return dict(cast("dict[str, JSON]", json.loads(capsys.readouterr().out)))


def test_a_disabled_bridge_reports_disabled_and_delivers_nothing(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The outer gate answers before any transport is consulted."""
    _config(home, {"enable": False})

    assert _send(("pi", "done", "--json"), "") == 0
    assert _document(capsys)["status"] == "disabled"


def test_an_unknown_event_is_invalid_rather_than_delivered(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A harness typo must not reach a channel."""
    assert _send(("pi", "exploded", "--json"), "") == 0
    assert _document(capsys)["status"] == "invalid"


def test_a_missing_harness_name_is_an_invalid_document(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Runtime validation warns without printing manual usage text."""
    assert _send(("--json",), "") == 0
    captured = capsys.readouterr()
    assert "usage:" not in captured.err
    assert json.loads(captured.out)["status"] == "invalid"


def test_the_explicit_text_wins_over_the_payload(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An explicit body is what the caller meant; the payload is only a fallback."""
    assert _send(("pi", "done", "explicit", "--json"), '{"message": "ignored}') == 0
    assert _document(capsys)["message"] == "explicit"


def test_a_hook_payload_supplies_the_body_from_its_message_field(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every harness funnels its own payload shape through this one extraction."""
    payload = json.dumps({"message": "the build failed"})

    assert _send(("pi", "done", "--json"), payload) == 0
    assert _document(capsys)["message"] == "the build failed"


def test_a_payload_with_no_known_field_falls_back_to_the_raw_text(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Losing the body entirely would notify nothing useful."""
    payload = json.dumps({"unrelated": 1})

    assert _send(("pi", "done", "--json"), payload) == 0
    assert _document(capsys)["message"] == payload


def test_plain_text_payload_is_used_verbatim(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Not every harness sends JSON."""
    assert _send(("pi", "done", "--json"), "plain words") == 0
    assert _document(capsys)["message"] == "plain words"


def test_an_empty_body_becomes_the_event_label(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A notification with no body still says what happened."""
    assert _send(("pi", "needs-input", "  ", "--json"), "") == 0
    assert _document(capsys)["message"] == "needs input"


def test_the_body_is_capped_at_the_configured_length(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The cap is a config toggle, and it applies to the emitted document too."""
    _config(home, {"max-chars": 5})

    assert _send(("pi", "done", "abcdefgh", "--json"), "") == 0
    assert _document(capsys)["message"] == "abcde"


def test_a_missing_channel_names_the_failure_per_channel(
    home: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without a transport the channels are reported failed, not silently skipped."""
    monkeypatch.setattr(send_notification.shutil, "which", lambda _name: None)

    assert _send(("pi", "done", "--json"), "") == 0

    document = _document(capsys)
    assert document["status"] == "dropped"
    assert document["delivered"] == []
    assert document["channels"] == ["telegram", "ntfy", "discord"]


def test_stdout_stays_empty_without_the_json_flag(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A stop hook's stdout is its own protocol channel, so silence is the default."""
    assert _send(("pi", "done"), "") == 0
    assert capsys.readouterr().out == ""


def test_an_unparsable_config_reports_invalid(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A corrupt config must not leave the hook without an answer."""
    path = home / ".local" / "state" / "nucleus" / "config.json"
    path.write_text("{broken", encoding="utf-8")

    assert _send(("pi", "done", "--json"), "") == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["status"] == "invalid"
    assert "not notifying" in captured.err


@pytest.mark.skipif(sys.platform != "linux", reason="the Linux notifier is under test")
def test_the_desktop_channel_uses_notify_send_on_linux(
    home: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The desktop channel is the OS notifier, never Hermes."""
    _config(home, {"channels": ["desktop"]})
    seen: list[tuple[str, ...]] = []

    def which(name: str) -> str | None:
        """Report the Linux notifier as present and nothing else."""
        return "/usr/bin/notify-send" if name == "notify-send" else None

    def run(argv: tuple[str, ...], **_kwargs: object) -> object:
        """Record the invocation and report success."""

        class Completed:
            """A successful child."""

            stdout = ""
            stderr = ""
            returncode = 0

        seen.append(argv)
        return Completed()

    monkeypatch.setattr(send_notification.shutil, "which", which)
    monkeypatch.setattr(send_notification.stream, "run", run)

    assert _send(("pi", "done", "body", "--json"), "") == 0
    assert _document(capsys)["delivered"] == ["desktop"]
    assert seen == [("/usr/bin/notify-send", "[pi] finished", "body")]


def test_an_unresolvable_log_root_still_delivers_and_exits_0(
    home: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A host whose log root cannot be resolved must not fail the hook.

    WHY: a stop hook that exits non-zero is read as a denial, so the audit append
    warns and the notification's own outcome is what the document reports.
    """
    from nucleus_svc import console  # noqa: PLC0415 # WHY: the port is optional.

    def log_dir() -> Path:
        """Report an unresolvable host."""
        raise console.SvcError("no $logging entry for host 'Unknown'")

    monkeypatch.setattr(send_notification.shutil, "which", lambda _name: None)
    monkeypatch.setattr("nucleus_svc.context.log_dir", log_dir)

    assert _send(("pi", "done", "--json"), "") == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["status"] == "dropped"
    assert "could not write the harness audit log" in captured.err


def test_send_notification_protocol_stays_clean(
    home: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The hook prints one JSON document while the hidden child stays hidden."""
    _config(home, {"channels": ["telegram"]})
    logs = home / "logs"
    logs.mkdir()
    monkeypatch.setattr("nucleus_svc.context.log_dir", lambda: logs)
    monkeypatch.setattr(
        send_notification.shutil,
        "which",
        lambda name: "/fake/hermes" if name == "hermes" else None,
    )
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the notifier child and return its protocol and diagnostic streams."""
        calls.append((tuple(argv), options))
        return process.Completed(
            argv=tuple(argv),
            returncode=0,
            stdout="CHILD-PROTOCOL-SENTINEL\n",
            stderr="CHILD-DIAGNOSTIC\n",
        )

    monkeypatch.setattr(send_notification.stream, "run", run)

    assert _send(("pi", "approval", "approval body", "--json"), "") == 0

    captured = capsys.readouterr()
    assert json.loads(captured.out)["status"] == "delivered"
    assert "CHILD-PROTOCOL-SENTINEL" not in captured.out
    assert "CHILD-PROTOCOL-SENTINEL" not in captured.err
    assert "CHILD-DIAGNOSTIC" in captured.err
    audit_text = (logs / "harness.events.log").read_text(encoding="utf-8")
    assert "CHILD-PROTOCOL-SENTINEL" not in audit_text
    assert "approval body" not in audit_text
    audit_row = json.loads(audit_text)
    assert "summary" not in audit_row
    assert all(value is not None for value in audit_row.values())
    assert audit_row["decision"] == "delivered"
    assert len(audit_row["digest"]) == 16
    assert len(calls) == 1
    command, options = calls[0]
    assert command[:3] == ("/fake/hermes", "send", "--to")
    assert options["display"] is stream.Display.HIDDEN
    assert options["label"] == "harness"
    assert options["reason"] is stream.HiddenReason.PROTOCOL
    assert options["input"] == "approval body\n"
