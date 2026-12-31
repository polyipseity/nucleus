"""The ``nucleus svc health`` verbs: one record operation per invocation."""

from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core import sudo
from nucleus.core.command import command_argv
from nucleus_svc import cli, context, health_cli, health_records

from .conftest import Runner

"""Public API of this test module (empty)."""
__all__ = ()


def _run(*args: str) -> int:
    """Run ``nucleus svc health`` with ``args``."""
    return cli.main(Invocation("svc", ("health", *args), frozenset(), {}))


@pytest.fixture
def root(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    repo: Path,
    macos: None,
) -> Path:
    """Point both scope roots under ``tmp_path`` and return the USER record directory."""
    monkeypatch.setattr(health_records.context, "user_root", lambda: tmp_path)
    monkeypatch.setattr(
        health_records.context, "system_root", lambda: tmp_path / "system"
    )
    monkeypatch.setattr(health_records, "boot_id", lambda **kwargs: "boot-1")
    return tmp_path / "state" / "service-stats"


def test_set_blocked_then_is_blocked_answers_by_status(root: Path) -> None:
    """A blocked instance answers 0, and a cleared one answers 1."""
    assert _run("set-blocked", "demo-agent", "crash-loop", "restart storm") == 0
    assert _run("is-blocked", "demo-agent") == 0
    assert _run("clear", "demo-agent") == 0
    assert _run("is-blocked", "demo-agent") == 1


def test_state_file_prints_the_record_path(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``state-file`` prints the file the record lives in."""
    assert _run("state-file", "demo-agent") == 0
    assert capsys.readouterr().out.strip() == str(root / "demo-agent.json")


def test_field_prints_the_stored_class(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The class a block recorded is what an operator is shown."""
    health_records.HealthStore.for_scope("user").set_blocked(
        "demo-agent", "fskit-provider", "stale marker"
    )
    assert _run("field", "demo-agent", "class") == 0
    assert capsys.readouterr().out.strip() == "fskit-provider"


def test_an_unknown_verb_is_a_usage_error(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unknown verb exits 2 and names the error."""
    assert _run("nonsense", "demo-agent") == 2
    message = capsys.readouterr().err
    assert "unknown command 'nonsense'" in message


def test_a_missing_verb_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    """``nucleus svc health`` with nothing after it prints help."""
    assert _run() == 0
    assert "usage: nucleus svc health" in capsys.readouterr().out


def test_a_wrong_argument_count_is_a_usage_error(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``field`` needs both an instance and a field name."""
    assert _run("field", "demo-agent") == 2
    assert "missing required argument 'field'" in capsys.readouterr().err


def test_health_cli_resolves_system_row_to_system_root(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    repo: Path,
    macos: None,
) -> None:
    """A system-scoped row writes only the SYSTEM store."""
    monkeypatch.setattr(context, "user_root", lambda: tmp_path / "user")
    monkeypatch.setattr(context, "system_root", lambda: tmp_path / "system")
    monkeypatch.setattr(health_records, "boot_id", lambda **kwargs: "boot-1")
    monkeypatch.setattr(context, "elevated", lambda: True)

    assert _run("set-blocked", "demo-daemon", "crash-loop", "restart-loop") == 0
    assert _run("is-blocked", "demo-daemon") == 0
    assert not (tmp_path / "user" / "state" / "service-stats").exists()
    assert (
        tmp_path / "system" / "state" / "service-stats" / "demo-daemon.json"
    ).is_file()


def test_health_cli_rejects_conflicting_scope_flag(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    repo: Path,
    macos: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A scope flag that contradicts the registry row is refused without writing."""
    monkeypatch.setattr(context, "user_root", lambda: tmp_path / "user")
    monkeypatch.setattr(context, "system_root", lambda: tmp_path / "system")
    monkeypatch.setattr(health_records, "boot_id", lambda **kwargs: "boot-1")
    monkeypatch.setattr(context, "elevated", lambda: True)

    assert _run("set-blocked", "demo-daemon", "crash-loop", "restart-loop") == 0
    assert _run("clear", "demo-daemon", "--user") == 2
    assert "contradicts" in capsys.readouterr().err
    assert _run("is-blocked", "demo-daemon") == 0


def test_health_cli_mutations_and_clears_touch_only_the_row_scope_store(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    repo: Path,
    macos: None,
) -> None:
    """Each command writes only its row's scope root, never the other one."""
    user_root = tmp_path / "user"
    system_root = tmp_path / "system"
    monkeypatch.setattr(context, "user_root", lambda: user_root)
    monkeypatch.setattr(context, "system_root", lambda: system_root)
    monkeypatch.setattr(health_records, "boot_id", lambda **kwargs: "boot-1")
    monkeypatch.setattr(context, "elevated", lambda: True)
    user_store = health_records.HealthStore(scope="user", root=user_root)
    system_store = health_records.HealthStore(scope="system", root=system_root)

    assert _run("set-blocked", "demo-agent", "crash-loop", "restart-loop") == 0
    assert _run("set-blocked", "demo-daemon", "crash-loop", "restart-loop") == 0
    assert user_store.is_blocked("demo-agent") is True
    assert system_store.is_blocked("demo-agent") is False
    assert system_store.is_blocked("demo-daemon") is True
    assert user_store.is_blocked("demo-daemon") is False

    assert _run("clear", "demo-agent") == 0
    assert user_store.is_blocked("demo-agent") is False
    assert system_store.is_blocked("demo-daemon") is True

    assert _run("clear", "demo-daemon") == 0
    assert system_store.is_blocked("demo-daemon") is False


def test_run_elevated_uses_central_strict_prefix_and_environment(
    monkeypatch: pytest.MonkeyPatch,
    repo: Path,
    runner: Runner,
) -> None:
    """Elevated re-entry uses ``sudo -n`` and always marks the child strict."""
    del repo
    for name in health_cli._FORWARDED_ENV:
        monkeypatch.delenv(name, raising=False)
    runner.rule(("sudo", "-n", "env"), code=0)
    assert health_cli.run_elevated(("reset-health", "--system")) == 0
    expected = (
        *sudo.SUDO_PREFIX,
        "env",
        f"{sudo.NONINTERACTIVE_ENV}=1",
        *command_argv(
            context.repository_root() / "src", "svc", "reset-health", "--system"
        ),
    )
    assert runner.calls == [expected]
    assert runner.options[0]["label"] == ""


def test_forwarded_env_includes_the_strict_marker() -> None:
    """The re-entry environment forwards ``NUCLEUS_NONINTERACTIVE``."""
    assert sudo.NONINTERACTIVE_ENV in health_cli._FORWARDED_ENV
