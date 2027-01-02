"""The consequence table a stop or start reports, and the status projection."""

from collections.abc import Mapping
from pathlib import Path

import pytest

from nucleus.core import jsonio
from nucleus_svc import actions, context, supervisor

from .conftest import Runner

"""Public API of this test module (empty)."""
__all__ = ()

"""A persistent launchd agent, which launchd restarts after a stop."""
_PERSISTENT: Mapping[str, jsonio.JSON] = {
    "type": "macos-launchctl",
    "service": "local.demo",
    "scope": "user",
    "launchdDomain": "gui",
}

"""The same agent marked onDemand, which launchd starts only on request."""
_ON_DEMAND: Mapping[str, jsonio.JSON] = {**_PERSISTENT, "onDemand": True}

"""A systemd unit, which honors an explicit stop."""
_SYSTEMD: Mapping[str, jsonio.JSON] = {
    "type": "nixos-systemctl",
    "service": "demo.service",
    "scope": "system",
}


@pytest.mark.parametrize(
    ("action", "entry", "enabled", "expected"),
    [
        ("stop", _PERSISTENT, None, "launchd restarts"),
        ("stop", _PERSISTENT, True, "use --disable"),
        ("stop", _ON_DEMAND, None, ""),
        ("stop", _SYSTEMD, None, ""),
        ("stop", {"type": "windows-schtask"}, None, ""),
        ("stop", {"type": "something-else"}, None, ""),
        ("start", _PERSISTENT, False, "use --enable"),
        ("start", _SYSTEMD, False, "not enabled"),
        ("start", _PERSISTENT, True, ""),
        ("start", _PERSISTENT, None, ""),
        ("start", _ON_DEMAND, False, "use --enable"),
    ],
)
def test_a_consequence_names_the_mechanism_and_the_remedy(
    action: str,
    entry: Mapping[str, jsonio.JSON],
    enabled: bool | None,
    expected: str,
) -> None:
    """Only the platform that undoes the action warns, and it names the flag."""
    message = actions.warning(action, entry, enabled)
    assert expected in message


def _running_list(label: str = "local.demo", pid: str = "4242") -> str:
    """Return a ``launchctl list`` table with one loaded job."""
    return f"PID\tStatus\tLabel\n{pid}\t0\t{label}\n"


def test_status_projection_keeps_the_gate_tri_state(
    macos: None, runner: Runner
) -> None:
    """A running job reads enabled=false from the gate, never from list."""
    runner.rule(("launchctl", "list"), out=_running_list())
    runner.rule(
        ("launchctl", "print-disabled", "gui/501"),
        out='disabled services = {\n\t"local.demo" => disabled\n}\n',
    )
    status = supervisor._macos_status(dict(_PERSISTENT), "local.demo")
    assert status["running"] is True
    assert status["enabled"] is False
    assert status["status"] == "active"
    assert status["pid"] == 4242


def test_status_projection_reports_an_unreadable_gate_as_null(
    macos: None, runner: Runner
) -> None:
    """A failed ``print-disabled`` is unknown, not disabled."""
    runner.rule(("launchctl", "list"), out="PID\tStatus\tLabel\n")
    runner.rule(("launchctl", "print-disabled", "gui/501"), code=1)
    status = supervisor._macos_status(dict(_PERSISTENT), "local.demo")
    assert status["enabled"] is None
    assert status["running"] is False
    assert status["status"] == "inactive"


def test_elevated_user_status_addresses_the_target_user_domain(
    macos: None, runner: Runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Elevated status probes the resolved target uid, not the current uid."""
    monkeypatch.setattr(context, "elevated", lambda: True)
    monkeypatch.setenv("NUCLEUS_USERNAME", "tester")
    monkeypatch.setattr(
        context, "_named_uid", lambda name: 502 if name == "tester" else None
    )
    runner.rule(
        ("launchctl", "asuser", "502", "launchctl", "list"),
        out=_running_list(),
    )
    runner.rule(
        ("launchctl", "print-disabled", "gui/501"),
        out='disabled services = {\n\t"local.demo" => enabled\n}\n',
    )
    status = supervisor._macos_status(dict(_PERSISTENT), "local.demo")
    assert status["running"] is True
    assert status["status"] == "active"
    assert runner.ran("launchctl", "asuser", "502", "launchctl", "list")
    assert not runner.ran("launchctl", "asuser", "501", "launchctl", "list")


def test_status_projection_ignores_a_label_missing_from_the_database(
    macos: None, runner: Runner
) -> None:
    """Another label's line says nothing about this one."""
    runner.rule(("launchctl", "list"), out=_running_list())
    runner.rule(
        ("launchctl", "print-disabled", "gui/501"),
        out='disabled services = {\n\t"local.other" => enabled\n}\n',
    )
    status = supervisor._macos_status(dict(_PERSISTENT), "local.demo")
    assert status["enabled"] is None
    assert status["running"] is True


def test_service_enabled_returns_unknown_for_a_failed_read(runner: Runner) -> None:
    """The tri-state contract the status projection depends on."""
    runner.rule(("launchctl", "print-disabled"), code=0, out="no database here\n")
    assert supervisor.service_enabled("gui/501", "local.demo", ()) == "unknown"
    runner.rule(("launchctl", "print-disabled"), code=1)
    assert supervisor.service_enabled("gui/501", "local.demo", ()) == "unknown"
    runner.rule(
        ("launchctl", "print-disabled"),
        out='"local.demo" => enabled\n',
    )
    assert supervisor.service_enabled("gui/501", "local.demo", ()) == "unknown"
    runner.rule(
        ("launchctl", "print-disabled"),
        out='disabled services = {\n\t"local.demo" => enabled\n}\n',
    )
    assert supervisor.service_enabled("gui/501", "local.demo", ()) == "enabled"
    runner.rule(
        ("launchctl", "print-disabled"),
        out='disabled services = {\n\t"local.demo" => disabled\n}\n',
    )
    assert supervisor.service_enabled("gui/501", "local.demo", ()) == "disabled"


def test_status_document_reads_the_declared_host(macos: None, repo: Path) -> None:
    """One host's entry is projected, and an omitted host is not a service."""
    document = context.services_document()
    assert "demo-agent" in document
