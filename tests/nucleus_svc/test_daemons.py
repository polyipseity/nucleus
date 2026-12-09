"""Behaviour of ``daemons``: the argv each vendor binary receives."""

import pytest

from nucleus_svc import daemons

"""Public API of this test module (empty)."""
__all__ = ()


class _Completed:
    """A finished vendor process."""

    returncode = 0


def _record(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    """Capture the argv and report success."""
    seen: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        daemons.process, "run", lambda argv, **_k: seen.append(argv) or _Completed()
    )
    return seen


def test_caddy_keeps_its_state_under_the_service_root(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """The CA and the autosaved config belong to the service, not the operator."""
    monkeypatch.setattr(daemons.context, "user_root", lambda: tmp_path)
    monkeypatch.delenv("CADDYFILE_PATH", raising=False)
    seen = _record(monkeypatch)

    assert daemons.caddy(("/etc/caddy/Caddyfile",)) == 0
    assert daemons.os.environ["XDG_CONFIG_HOME"] == str(tmp_path / "caddy" / "config")
    assert seen == [
        (
            "caddy",
            "run",
            "--config",
            "/etc/caddy/Caddyfile",
            "--adapter",
            "caddyfile",
        )
    ]


def test_the_caddyfile_environment_wins_over_the_argument(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """A unit that sets the variable must not be overridden by its argv default."""
    monkeypatch.setattr(daemons.context, "user_root", lambda: tmp_path)
    monkeypatch.setenv("CADDYFILE_PATH", "/env/Caddyfile")
    seen = _record(monkeypatch)

    assert daemons.caddy(("/arg/Caddyfile",)) == 0
    assert seen[0][3] == "/env/Caddyfile"


def test_jellyfin_creates_every_directory_it_hands_over(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """The media server does not create them itself."""
    state = tmp_path / "state"
    logs = tmp_path / "logs"
    seen = _record(monkeypatch)

    assert daemons.jellyfin((str(state), str(logs), "/bin/jellyfin")) == 0
    assert (state / "config").is_dir()
    assert (state / "data").is_dir()
    assert (state / "cache").is_dir()
    assert logs.is_dir()
    assert seen == [
        (
            "/bin/jellyfin",
            "--configdir",
            str(state / "config"),
            "--datadir",
            str(state / "data"),
            "--cachedir",
            str(state / "cache"),
            "--logdir",
            str(logs),
        )
    ]


def test_a_replica_sync_without_an_id_is_a_usage_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A timer without the id would sync every replica."""
    monkeypatch.delenv("NUCLEUS_REPLICA_ID", raising=False)

    assert daemons.replica_sync(()) == 2
    assert "NUCLEUS_REPLICA_ID" in capsys.readouterr().err


def test_an_unknown_verb_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    """The list is the contract."""
    assert daemons.run(("nope",)) == 2
    assert "usage: nucleus-svc daemon" in capsys.readouterr().err


def test_a_missing_binary_is_reported_not_raised(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A unit whose binary vanished should log and exit, not traceback."""

    def run(_argv: tuple[str, ...], **_k: object) -> object:
        """Simulate a missing executable."""
        raise FileNotFoundError("caddy")

    monkeypatch.setattr(daemons.process, "run", run)
    monkeypatch.setattr(daemons.context, "user_root", lambda: daemons.Path())
    monkeypatch.setattr(daemons.Path, "mkdir", lambda _self, **_k: None)

    assert daemons.caddy(("/x",)) == 1
    assert "could not be started" in capsys.readouterr().err
