"""Behaviour of the ``continue-turn`` hook: queue draining and the documents it prints."""

import json
from pathlib import Path

import pytest

from nucleus_utils.harness import continue_turn

"""Public API of this test module (empty)."""
__all__ = ()


@pytest.fixture(name="wired")
def fixture_wired(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, bool]]:
    """Connect the seams and record every notification this hook sends."""
    sent: list[tuple[str, bool]] = []

    def notify(harness: str, *, piped: bool) -> int:
        """Record one notification and report success."""
        sent.append((harness, piped))
        return 0

    def sandbox(harness: str) -> object:
        """Record one sandbox observation and report success."""
        return 0

    continue_turn.wire(notify=notify, sandbox=sandbox)
    return sent


@pytest.fixture(name="roots")
def fixture_roots(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the user root and the home directory at one temporary tree."""
    monkeypatch.setattr(continue_turn, "_user_root", lambda: tmp_path / "nucleus")
    monkeypatch.setattr(continue_turn, "_home", lambda: tmp_path / "home")
    (tmp_path / "home" / ".local" / "state" / "nucleus").mkdir(parents=True)
    return tmp_path


def _queue(roots: Path, harness: str, name: str, text: str) -> Path:
    """Write one queued prompt as the plugin would."""
    directory = roots / "nucleus" / continue_turn._QUEUE / harness
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(json.dumps({"text": text}), encoding="utf-8")
    return path


def test_cursor_receives_the_followup_message(
    roots: Path, wired: list[tuple[str, bool]], capsys: pytest.CaptureFixture[str]
) -> None:
    """A queued prompt becomes the one document Cursor acts on."""
    _queue(roots, "cursor", "1-a.json", "keep going")

    assert continue_turn.run(("cursor",), "") == 0
    assert json.loads(capsys.readouterr().out) == {"followup_message": "keep going"}


def test_copilot_receives_the_block_decision(
    roots: Path, wired: list[tuple[str, bool]], capsys: pytest.CaptureFixture[str]
) -> None:
    """VS Code continues only on the documented block decision."""
    _queue(roots, "copilot", "1-a.json", "keep going")

    assert continue_turn.run(("copilot",), "") == 0
    document = json.loads(capsys.readouterr().out)
    assert document["hookSpecificOutput"] == {
        "hookEventName": "Stop",
        "decision": "block",
        "reason": "keep going",
    }


def test_an_empty_queue_still_prints_the_empty_document(
    roots: Path, wired: list[tuple[str, bool]], capsys: pytest.CaptureFixture[str]
) -> None:
    """Nothing queued is not a failure; the harness gets a valid document."""
    assert continue_turn.run(("cursor",), "") == 0
    assert json.loads(capsys.readouterr().out) == {}


def test_only_the_newest_prompt_is_consumed(
    roots: Path, wired: list[tuple[str, bool]], capsys: pytest.CaptureFixture[str]
) -> None:
    """The queue drains one entry per turn, newest first by file name."""
    older = _queue(roots, "cursor", "1-a.json", "first")
    newer = _queue(roots, "cursor", "2-b.json", "second")

    assert continue_turn.run(("cursor",), "") == 0
    assert json.loads(capsys.readouterr().out) == {"followup_message": "second"}
    assert not newer.exists()
    assert older.exists()


def test_an_empty_prompt_is_discarded_rather_than_injected(
    roots: Path, wired: list[tuple[str, bool]], capsys: pytest.CaptureFixture[str]
) -> None:
    """A blank prompt would block the turn on nothing, so it is consumed."""
    path = _queue(roots, "cursor", "1-a.json", "   ")

    assert continue_turn.run(("cursor",), "") == 0
    assert json.loads(capsys.readouterr().out) == {}
    assert not path.exists()


def test_driving_disabled_drops_the_queue_instead_of_delivering_it(
    roots: Path, wired: list[tuple[str, bool]], capsys: pytest.CaptureFixture[str]
) -> None:
    """A prompt queued while driving is off could arrive hours later; drop it."""
    config = roots / "home" / ".local" / "state" / "nucleus" / "config.json"
    config.write_text(
        json.dumps({"harness-drive": {"enable": False}}), encoding="utf-8"
    )
    path = _queue(roots, "cursor", "1-a.json", "keep going")

    assert continue_turn.run(("cursor",), "") == 0
    assert json.loads(capsys.readouterr().out) == {}
    assert not path.exists()


def test_a_turn_is_still_announced_when_driving_is_disabled(
    roots: Path, wired: list[tuple[str, bool]], capsys: pytest.CaptureFixture[str]
) -> None:
    """Driving has its own gate, so the completion notification is unaffected."""
    config = roots / "home" / ".local" / "state" / "nucleus" / "config.json"
    config.write_text(
        json.dumps({"harness-drive": {"enable": False}}), encoding="utf-8"
    )

    assert continue_turn.run(("pi",), "") == 0
    capsys.readouterr()
    assert wired == [("pi", False)]


def test_notify_disabled_skips_the_notification_and_the_drive(
    roots: Path, wired: list[tuple[str, bool]], capsys: pytest.CaptureFixture[str]
) -> None:
    """The outer gate disables the whole bridge, so nothing is announced or drained."""
    config = roots / "home" / ".local" / "state" / "nucleus" / "config.json"
    config.write_text(
        json.dumps({"harness-notify": {"enable": False}}), encoding="utf-8"
    )
    path = _queue(roots, "cursor", "1-a.json", "keep going")

    assert continue_turn.run(("cursor",), "") == 0
    assert json.loads(capsys.readouterr().out) == {}
    assert wired == []
    assert path.exists()


def test_a_missing_harness_name_is_a_usage_line_and_exit_zero(
    roots: Path, wired: list[tuple[str, bool]], capsys: pytest.CaptureFixture[str]
) -> None:
    """A stop hook may not fail the turn, so a usage mistake still exits 0."""
    assert continue_turn.run((), "") == 0
    assert "usage:" in capsys.readouterr().err


def test_an_unparsable_config_still_prints_a_document(
    roots: Path, wired: list[tuple[str, bool]], capsys: pytest.CaptureFixture[str]
) -> None:
    """A corrupt config must not leave the harness without a document."""
    config = roots / "home" / ".local" / "state" / "nucleus" / "config.json"
    config.write_text("{not json", encoding="utf-8")

    assert continue_turn.run(("cursor",), "") == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {}
    assert "not driving" in captured.err


def test_pi_and_opencode_receive_no_document(
    roots: Path, wired: list[tuple[str, bool]], capsys: pytest.CaptureFixture[str]
) -> None:
    """These harnesses are driven through their own APIs, so stdout stays empty."""
    _queue(roots, "pi", "1-a.json", "keep going")

    assert continue_turn.run(("pi",), "") == 0
    assert capsys.readouterr().out == ""
