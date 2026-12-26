"""The ``nucleus svc health`` verbs: one record operation per invocation."""

from pathlib import Path

import pytest

from nucleus_svc import health, health_cli, health_records

"""Public API of this test module (empty)."""
__all__ = ()


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the shared USER root at ``tmp_path`` and return the record directory."""
    monkeypatch.setattr(health_records.context, "user_root", lambda: tmp_path)
    monkeypatch.setattr(health.context, "user_root", lambda: tmp_path)
    monkeypatch.setattr(health.context, "boot_id", lambda **kwargs: "boot-1")
    monkeypatch.setattr(health_records, "boot_id", lambda **kwargs: "boot-1")
    return tmp_path / "state" / "service-stats"


def test_set_blocked_then_is_blocked_answers_by_status(root: Path) -> None:
    """A blocked instance answers 0, and a cleared one answers 1."""
    assert health_cli.run(("set-blocked", "demo", "crash-loop", "restart storm")) == 0
    assert health_cli.run(("is-blocked", "demo")) == 0
    assert health_cli.run(("clear", "demo")) == 0
    assert health_cli.run(("is-blocked", "demo")) == 1


def test_state_file_prints_the_record_path(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``state-file`` prints the file the record lives in."""
    assert health_cli.run(("state-file", "demo")) == 0
    assert capsys.readouterr().out.strip() == str(root / "demo.json")


def test_field_prints_the_stored_class(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The class a block recorded is what an operator is shown."""
    health_records.set_blocked("demo", "fskit-provider", "stale marker")
    assert health_cli.run(("field", "demo", "class")) == 0
    assert capsys.readouterr().out.strip() == "fskit-provider"


def test_an_unknown_verb_is_a_usage_error(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unknown verb exits 2 and names the verbs that exist."""
    assert health_cli.run(("nonsense", "demo")) == 2
    message = capsys.readouterr().err
    assert "unknown health verb 'nonsense'" in message
    assert "is-blocked" in message


def test_a_missing_verb_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    """``nucleus svc health`` with nothing after it exits 2."""
    assert health_cli.run(()) == 2
    assert "health needs a verb" in capsys.readouterr().err


def test_a_wrong_argument_count_is_a_usage_error(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``field`` needs both an instance and a field name."""
    assert health_cli.run(("field", "demo")) == 2
    assert "takes 2 argument(s), got 1" in capsys.readouterr().err
