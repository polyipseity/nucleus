"""Behaviour of ``caddy_trust``: the endpoint gate, the restart, the one failure line."""

import os

import pytest

from nucleus.core import stream
from nucleus_svc import caddy_trust

"""Public API of this test module (empty)."""
__all__ = ()


class _Completed:
    """A finished ``caddy trust``."""

    def __init__(self, ok: bool) -> None:
        """Record whether the command succeeded."""
        self.ok = ok


def _no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove the poll delay, which is the only real time in this module."""
    monkeypatch.setattr(caddy_trust.time, "sleep", lambda _s: None)


def _stub_caddy(monkeypatch: pytest.MonkeyPatch) -> None:
    """Answer the caddy and endpoint lookups so a test reaches the step's own logic."""
    monkeypatch.setattr(caddy_trust.shutil, "which", lambda _name: "/bin/caddy")
    monkeypatch.setattr(caddy_trust, "admin_address", lambda: "127.0.0.1:2019")


def test_the_address_comes_from_the_service_registry(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """The admin endpoint is declared, so it must not be hard-coded in the step."""
    services = tmp_path / "src" / "nucleus_svc" / "services.json"
    services.parent.mkdir(parents=True)
    services.write_text(
        '{"caddy": {"network": {"admin": {"host": "10.0.0.2", "port": 9999}}}}'
    )
    monkeypatch.setattr(caddy_trust.context, "repository_root", lambda: tmp_path)

    assert caddy_trust.admin_address() == "10.0.0.2:9999"


def test_the_admin_address_reads_the_registry_override(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """The step follows NUCLEUS_SERVICES_JSON instead of the checkout path."""
    services = tmp_path / "custom" / "services.json"
    services.parent.mkdir()
    services.write_text(
        '{"caddy": {"network": {"admin": {"host": "10.0.0.9", "port": 1234}}}}'
    )
    monkeypatch.setenv("NUCLEUS_SERVICES_JSON", str(services))
    monkeypatch.setattr(
        caddy_trust.context,
        "repository_root",
        lambda: pytest.fail("the override must not read the checkout"),
    )

    assert caddy_trust.admin_address() == "10.0.0.9:1234"


def test_an_unreadable_registry_falls_back_to_the_loopback_endpoint(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """GC and apply run before the registry exists on a fresh checkout."""
    monkeypatch.setattr(caddy_trust.context, "repository_root", lambda: tmp_path)

    assert caddy_trust.admin_address() == caddy_trust._FALLBACK


def test_the_sudo_path_elevates_with_the_live_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An elevated child without the caller's PATH cannot find caddy."""
    monkeypatch.setenv("PATH", "/custom/bin")
    seen: list[tuple[str, ...]] = []

    def run(argv: tuple[str, ...], **options: object) -> _Completed:
        """Record the invocation and succeed."""
        assert options["check"] is False
        assert options["display"] is stream.Display.HIDDEN
        assert options["reason"] is stream.HiddenReason.PROTOCOL
        assert options["label"] == "caddy-trust"
        seen.append(argv)
        return _Completed(True)

    monkeypatch.setattr(caddy_trust.stream, "run", run)

    assert caddy_trust._attempt("sudo", "127.0.0.1:2019", ("sudo", "-n"))
    assert seen == [
        (
            "sudo",
            "-n",
            "env",
            f"PATH={os.environ['PATH']}",
            "caddy",
            "trust",
            "--address",
            "127.0.0.1:2019",
        )
    ]


def test_a_dead_endpoint_restarts_the_service_once(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A proxy that never answers must be restarted, not retried for a minute."""
    _no_sleep(monkeypatch)
    _stub_caddy(monkeypatch)
    monkeypatch.setattr(caddy_trust, "_answering", lambda address: False)
    restarts: list[str] = []
    monkeypatch.setattr(
        caddy_trust,
        "_restart",
        lambda prefix, **kwargs: restarts.append("restart") or True,
    )
    monkeypatch.setattr(caddy_trust, "_attempt", lambda *a, **k: False)

    assert caddy_trust.run(("sudo",), sudo_prefix=("sudo",)) != 0
    assert restarts == ["restart"]
    assert "admin endpoint is down, restarting the service" in capsys.readouterr().out


def test_a_failed_trust_prints_one_line_not_one_per_attempt(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Twenty attempts used to reach the console; the log carries one line now."""
    _stub_caddy(monkeypatch)
    monkeypatch.setattr(caddy_trust, "_answering", lambda address: True)
    monkeypatch.setattr(caddy_trust, "_attempt", lambda *a, **k: False)

    assert caddy_trust.run(("sudo",), sudo_prefix=("sudo",)) != 0
    lines = [line for line in capsys.readouterr().err.splitlines() if line.strip()]
    assert len(lines) == 1
    assert lines[0].endswith(
        "local CA trust did not take, run 'sudo caddy trust --address "
        "127.0.0.1:2019' to redo it"
    )
    assert ";" not in lines[0] and "(" not in lines[0]


def test_a_working_endpoint_is_never_restarted(monkeypatch: pytest.MonkeyPatch) -> None:
    """A proxy that answers is left alone, however the trust itself goes."""
    _stub_caddy(monkeypatch)
    monkeypatch.setattr(caddy_trust, "_answering", lambda address: True)
    restarts: list[str] = []
    monkeypatch.setattr(
        caddy_trust, "_restart", lambda *a, **k: restarts.append("restart")
    )
    monkeypatch.setattr(caddy_trust, "_attempt", lambda *a, **k: True)

    assert caddy_trust.run(("sudo",), sudo_prefix=("sudo",)) == 0

    monkeypatch.setattr(caddy_trust, "_attempt", lambda *a, **k: False)
    assert caddy_trust.run(("sudo",), sudo_prefix=("sudo",)) != 0
    assert restarts == []


def test_a_failed_restart_prints_one_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A restart that fails must not add a second line to the one failure report."""
    _no_sleep(monkeypatch)
    _stub_caddy(monkeypatch)
    monkeypatch.setattr(caddy_trust, "_answering", lambda address: False)
    monkeypatch.setattr(
        caddy_trust.supervisor, "bootout_wait", lambda target, prefix, **kwargs: False
    )
    monkeypatch.setattr(caddy_trust, "_attempt", lambda *a, **k: True)

    assert caddy_trust.run(("sudo",), sudo_prefix=("sudo",)) != 0
    lines = [line for line in capsys.readouterr().err.splitlines() if line.strip()]
    assert len(lines) == 1
    assert "local CA trust did not take" in lines[0]


def test_a_slow_proxy_on_the_user_path_is_waited_for(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A proxy that is still starting is waited for on either path, not reported."""
    _no_sleep(monkeypatch)
    _stub_caddy(monkeypatch)
    state = {"polls": 0, "up": False}

    def answering(_address: str) -> bool:
        """Come up only once the poll has given the proxy time to start."""
        state["polls"] += 1
        state["up"] = state["polls"] >= 3
        return state["up"]

    restarts: list[str] = []
    monkeypatch.setattr(caddy_trust, "_answering", answering)
    monkeypatch.setattr(
        caddy_trust, "_restart", lambda *a, **k: restarts.append("restart") or True
    )
    monkeypatch.setattr(caddy_trust, "_attempt", lambda *a, **k: state["up"])

    assert caddy_trust.run(("user",), sudo_prefix=()) == 0
    assert restarts == []


def test_the_user_path_never_restarts_the_system_job(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only the elevated path may unload the job, which is a system daemon."""
    _no_sleep(monkeypatch)
    _stub_caddy(monkeypatch)
    monkeypatch.setattr(caddy_trust, "_answering", lambda address: False)
    restarts: list[str] = []
    monkeypatch.setattr(
        caddy_trust, "_restart", lambda *a, **k: restarts.append("restart")
    )
    monkeypatch.setattr(caddy_trust, "_attempt", lambda *a, **k: False)

    assert caddy_trust.run(("user",), sudo_prefix=()) == 2
    assert restarts == []


def test_the_restart_passes_the_session_prefix_to_supervisor_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bootout and bootstrap both receive the active noninteractive prefix."""
    seen: list[tuple[str, tuple[str, ...]]] = []
    monkeypatch.setattr(
        caddy_trust.supervisor,
        "bootout_wait",
        lambda target, prefix, **kwargs: (
            seen.append((f"bootout:{target}", prefix)) or True
        ),
    )
    monkeypatch.setattr(
        caddy_trust.supervisor,
        "bootstrap_plist",
        lambda scope, plist, target, prefix, **kwargs: (
            seen.append((f"bootstrap:{scope}:{plist}:{target}", prefix)) or (True, "")
        ),
    )
    assert caddy_trust._restart(("sudo", "-n")) is True
    assert seen == [
        (f"bootout:{caddy_trust.PROXY_TARGET}", ("sudo", "-n")),
        (
            f"bootstrap:system:{caddy_trust.PROXY_PLIST}:{caddy_trust.PROXY_TARGET}",
            ("sudo", "-n"),
        ),
    ]


def test_a_missing_caddy_is_a_notice_not_a_failure(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A host without the proxy installed should not report an error."""
    monkeypatch.setattr(caddy_trust.shutil, "which", lambda _name: None)

    assert caddy_trust.run(("user",), sudo_prefix=()) == 1
    out = capsys.readouterr().out
    assert "skipping local CA trust" in out
    assert ";" not in out
    assert "local CA trust did not take" not in out


def test_an_untrusted_user_ca_reports_the_manual_command(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Trust is best effort: the step reports the redo command and apply continues."""
    _stub_caddy(monkeypatch)
    monkeypatch.setattr(caddy_trust, "_answering", lambda address: True)
    monkeypatch.setattr(caddy_trust, "_attempt", lambda *a, **k: False)

    assert caddy_trust.run(("user",), sudo_prefix=()) == 2
    assert "local CA trust did not take" in capsys.readouterr().err


def test_the_child_json_is_a_hidden_protocol_child_and_the_status_line_remains(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The caddy trust JSON answer is hidden, while success still reports one line."""
    _stub_caddy(monkeypatch)
    monkeypatch.setattr(caddy_trust, "_answering", lambda address: True)
    seen: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fake_run(argv: tuple[str, ...], **options: object) -> _Completed:
        """Record one hidden child invocation and succeed."""
        seen.append((tuple(argv), options))
        return _Completed(True)

    monkeypatch.setattr(caddy_trust.stream, "run", fake_run)

    assert caddy_trust.run(("sudo",), sudo_prefix=("sudo",)) == 0
    assert "local CA trusted successfully" in capsys.readouterr().out
    assert seen[0][1]["display"] is stream.Display.HIDDEN
    assert seen[0][1]["reason"] is stream.HiddenReason.PROTOCOL
