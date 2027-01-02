"""Parse, flag, listing, and action tests for the ``nucleus svc`` entry point."""

import json
import os
import time
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core.cli import Parsed, UsageError, render_help
from nucleus.core.command import command_argv
from nucleus_svc import (
    cli,
    context,
    health_records,
    listing,
    liveness,
    registry,
    supervisor,
)

from .conftest import Runner

"""Public API of this test module (empty)."""
__all__ = ()

"""The listing header and rule ``list`` prints."""
_HEADER = (
    "ID                   Name                     Status     Running  "
    "PID        CrashLoop  Liveness\n"
)


def _run(*arguments: str) -> int:
    """Run the command with ``arguments`` and return its status."""
    return cli.main(Invocation("svc", arguments, frozenset(), {}))


def _running_agent(runner: Runner) -> None:
    """Make the demo user agent look loaded, running, and healthy."""
    runner.rule(
        ("launchctl", "list"),
        out="PID\tStatus\tLabel\n4242\t0\tlocal.demo-agent\n",
    )
    runner.rule(
        ("launchctl", "print", "gui/501/local.demo-agent"),
        out="state = running\n\tpid = 4242\n",
    )
    runner.rule(("launchctl", "bootstrap", "gui/501"), out="")
    runner.rule(
        ("lsof", "-i", ":9000"),
        out="COMMAND PID USER FD TYPE NAME\nnode 4242 me 3u LISTEN\n",
    )


def test_help_prints_the_usage_contract_and_exits_zero(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--help`` prints the shared contract with no registry read."""
    assert _run("--help") == 0
    captured = capsys.readouterr()
    assert captured.out == render_help(cli.COMMAND_SPEC)
    assert "--list-services" in captured.out
    assert "--list-endpoints" in captured.out
    assert captured.err == ""
    assert _run("-h") == 0
    assert capsys.readouterr().out == render_help(cli.COMMAND_SPEC)


def test_unsupported_argument_reports_it_and_the_usage(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unknown leading token is a caller mistake, not a service name."""
    assert _run("--nope") == 2
    captured = capsys.readouterr()
    assert captured.err.startswith("svc: error: unknown option '--nope'\n")
    assert "usage: nucleus svc " in captured.err


def test_missing_action_reports_it_and_the_usage(
    macos: None, capsys: pytest.CaptureFixture[str]
) -> None:
    """A bare invocation names every action it could have taken.

    WHY the host: the parse is the same on every host, but a host the command
    does not serve is refused before the usage is chosen, so the fixture pins a
    served host and the sudo binary the run looks for.
    """
    assert _run("--json") == 2
    captured = capsys.readouterr()
    assert "missing action, list, status, start, stop" in captured.err
    assert "usage: nucleus svc " in captured.err


@pytest.mark.parametrize(
    ("flags", "action", "message"),
    [
        (("--disable",), "start", "--disable is only valid with stop"),
        (("--enable",), "stop", "--enable is only valid with start"),
        (("--unblock",), "stop", "--unblock is only valid with start and restart"),
    ],
)
def test_a_remedy_flag_is_refused_on_the_wrong_action(
    flags: tuple[str, ...],
    action: str,
    message: str,
    macos: None,
    repo: Path,
    runner: Runner,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Each remedy flag names the action it belongs to."""
    assert _run(action, "demo-agent", *flags) == 2
    assert f"unknown option '{flags[0]}'" in capsys.readouterr().err


def test_svc_domain_filter_is_validated(
    macos: None,
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unknown ``SVC_DOMAIN_FILTER`` is a hard error before any probe."""
    monkeypatch.setenv("SVC_DOMAIN_FILTER", "bogus")
    assert _run("list") == 1
    assert "SVC_DOMAIN_FILTER=bogus: must be user, system, or all" in (
        capsys.readouterr().err
    )


def test_list_prints_the_fixed_column_table(
    macos: None, repo: Path, runner: Runner, capsys: pytest.CaptureFixture[str]
) -> None:
    """The text table keeps its seven columns and footer."""
    _running_agent(runner)
    assert _run("list") == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] + "\n" == _HEADER
    assert lines[1] == "-" * 102
    row = lines[2].split()
    assert row == [
        "demo-agent",
        "Demo",
        "Agent",
        "active",
        "true",
        "4242",
        "OK",
        "unknown",
    ]


def test_list_json_is_one_compact_document(
    macos: None, repo: Path, runner: Runner, capsys: pytest.CaptureFixture[str]
) -> None:
    """The JSON document carries the typed service fields."""
    _running_agent(runner)
    assert _run("list", "--json") == 0
    out = capsys.readouterr().out
    assert "\n" not in out.rstrip("\n")
    document = json.loads(out)
    assert document["version"] == 1
    assert document["services"]["demo-agent"] == {
        "status": "active",
        "running": True,
        "enabled": None,
        "pid": 4242,
        "state": None,
        "exitCode": None,
        "blocked": None,
        "blockedRemedy": None,
        "crashLoop": "OK",
        "liveness": "unknown",
    }
    assert document["services"]["demo-daemon"]["status"] == "unknown"
    assert document["services"]["local.cloud-mount.iCloud"] == {
        "status": "not-loaded",
        "running": False,
        "enabled": False,
        "pid": None,
        "configured": True,
        "crashLoop": "-",
        "liveness": "n/a",
    }


def test_list_json_carries_a_dead_liveness_verdict(
    macos: None,
    repo: Path,
    runner: Runner,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A probe that answered dead reaches the document as dead, not as unknown.

    The probe itself is covered in ``test_probes.py``; this pins the projection,
    so a refused endpoint can never be softened into a missing verdict.
    """
    _running_agent(runner)
    monkeypatch.setattr(liveness, "probe", lambda _endpoint: False)

    assert _run("list", "--json") == 0
    document = json.loads(capsys.readouterr().out)
    assert document["services"]["demo-agent"]["liveness"] == "dead"
    assert document["services"]["local.cloud-mount.iCloud"]["liveness"] == "n/a"


def test_status_json_reuses_the_list_document(
    macos: None, repo: Path, runner: Runner, capsys: pytest.CaptureFixture[str]
) -> None:
    """``status --json`` and ``list --json`` print the same document."""
    _running_agent(runner)
    assert _run("status", "--json") == 0
    status = capsys.readouterr().out
    assert _run("list", "--json") == 0
    assert status == capsys.readouterr().out


def test_status_text_names_an_unknown_service_and_fails(
    macos: None, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An errored row is a warning with the exit code that marks it."""
    assert _run("status", "nope") == 1
    captured = capsys.readouterr()
    assert captured.err == "svc: warning: nope — service not found in registry\n"


def test_user_filter_keeps_user_rows_and_notes_the_narrowing(
    macos: None, repo: Path, runner: Runner, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--user`` hides the system daemon and says so in the footer."""
    runner.rule(("launchctl", "list"), out="PID\tStatus\tLabel\n")
    assert _run("list", "--user") == 0
    captured = capsys.readouterr()
    assert "demo-daemon" not in captured.out
    assert "demo-agent" in captured.out
    assert captured.err == "svc: warning: listing user-domain services only\n"


def test_system_filter_keeps_system_rows(
    macos: None, repo: Path, runner: Runner, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--system`` shows only the system daemon."""
    runner.rule(("launchctl", "list"), out="PID\tStatus\tLabel\n")
    assert _run("status", "--system") == 0
    captured = capsys.readouterr()
    assert "demo-daemon" in captured.out
    assert "demo-agent" not in captured.out
    assert captured.err == ""


def test_list_services_prints_live_targets_one_per_line(
    macos: None, repo: Path, runner: Runner, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--list-services`` prints each concrete id, expanding live prefix matches."""
    runner.rule(
        ("launchctl", "list"),
        out=(
            "PID\tStatus\tLabel\n"
            "1\t0\tlocal.demo-agent\n"
            "2\t0\tlocal.cloud-mount.iCloud\n"
            "3\t0\tlocal.cloud-mount.OneDrive\n"
        ),
    )
    assert _run("--list-services") == 0
    assert capsys.readouterr().out.splitlines() == [
        "demo-agent",
        "demo-daemon",
        "local.cloud-mount.OneDrive",
        "local.cloud-mount.iCloud",
    ]


def test_list_services_honours_a_domain_filter(
    macos: None, repo: Path, runner: Runner, capsys: pytest.CaptureFixture[str]
) -> None:
    """A narrowed ``--list-services`` keeps only the matching scope."""
    assert _run("--list-services", "--system") == 0
    assert capsys.readouterr().out.splitlines() == ["demo-daemon"]


def test_prefix_key_without_instances_is_a_pseudo_row(
    macos: None,
    repo: Path,
    runner: Runner,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A prefix key with nothing live and nothing configured reports n/a."""
    monkeypatch.setattr("nucleus_svc.registry.configured_mounts", lambda _host: ())
    assert _run("list", "--json") == 0
    document = json.loads(capsys.readouterr().out)
    assert document["services"]["cloud-drive"] == {
        "status": "n/a",
        "running": False,
        "enabled": False,
        "pid": None,
        "crashLoop": "-",
        "liveness": "n/a",
    }


def test_start_loads_a_stopped_job_and_polls_until_running(
    macos: None, repo: Path, runner: Runner, capsys: pytest.CaptureFixture[str]
) -> None:
    """A loaded job takes ``launchctl start``, and the poll confirms it."""
    _running_agent(runner)
    runner.rule(("launchctl", "start", "local.demo-agent"), code=0)
    assert _run("start", "demo-agent") == 0
    assert ("launchctl", "start", "local.demo-agent") in runner.calls
    assert not runner.ran("launchctl", "bootstrap")
    assert capsys.readouterr().err == ""


def test_start_reports_a_failed_launchctl_start(
    macos: None, repo: Path, runner: Runner, capsys: pytest.CaptureFixture[str]
) -> None:
    """A start the supervisor refuses is an error and a failed action."""
    _running_agent(runner)
    assert _run("start", "demo-agent") == 1
    captured = capsys.readouterr()
    assert "demo-agent — launchctl start failed:" in captured.err
    assert "demo-agent — action start failed" in captured.err


def test_start_warns_when_the_job_is_not_enabled(
    macos: None, repo: Path, runner: Runner, capsys: pytest.CaptureFixture[str]
) -> None:
    """A disabled job still starts, with the consequence spelled out."""
    _running_agent(runner)
    runner.rule(
        ("launchctl", "print-disabled", "gui/501"),
        out='disabled services = {\n\t"local.demo-agent" => disabled\n}\n',
    )
    runner.rule(("launchctl", "start", "local.demo-agent"), code=0)
    assert _run("start", "demo-agent") == 0
    assert (
        "the service is not enabled, so it will not start on its own, use --enable"
        in capsys.readouterr().err
    )


def test_start_enable_runs_the_enable_first(
    macos: None, repo: Path, runner: Runner, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--enable`` clears the gate before the start."""
    _running_agent(runner)
    runner.rule(("launchctl", "enable", "gui/501/local.demo-agent"), code=0)
    runner.rule(("launchctl", "start", "local.demo-agent"), code=0)
    assert _run("start", "demo-agent", "--enable") == 0
    assert runner.calls.index(
        ("launchctl", "enable", "gui/501/local.demo-agent")
    ) < runner.calls.index(("launchctl", "start", "local.demo-agent"))
    assert capsys.readouterr().err == ""


def test_stop_warns_that_launchd_restarts_a_persistent_job(
    macos: None, repo: Path, runner: Runner, capsys: pytest.CaptureFixture[str]
) -> None:
    """A plain stop of a persistent job names the remedy."""
    assert _run("stop", "demo-agent") == 1
    captured = capsys.readouterr()
    assert (
        "launchd restarts a persistent job after a stop, use --disable" in captured.err
    )
    assert runner.ran("launchctl", "kill", "SIGTERM", "gui/501/local.demo-agent")


def test_stop_disable_disables_after_the_stop(
    macos: None, repo: Path, runner: Runner, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--disable`` runs after the stop and stays silent about the restart."""
    runner.rule(("launchctl", "kill", "SIGTERM", "gui/501/local.demo-agent"), code=0)
    runner.rule(("launchctl", "disable", "gui/501/local.demo-agent"), code=0)
    assert _run("stop", "demo-agent", "--disable") == 0
    assert runner.ran("launchctl", "disable", "gui/501/local.demo-agent")
    assert "launchd restarts" not in capsys.readouterr().err


def test_restart_reloads_through_bootout_and_bootstrap(
    macos: None, repo: Path, runner: Runner, capsys: pytest.CaptureFixture[str]
) -> None:
    """A restart that cannot reuse the job boots it out and back in."""
    _running_agent(runner)
    runner.rule(("launchctl", "print", "gui/501/local.demo-agent"), code=1)
    assert _run("restart", "demo-agent") == 0
    assert ("launchctl", "kill", "SIGTERM", "gui/501/local.demo-agent") in runner.calls
    assert runner.ran("launchctl", "bootout", "gui/501/local.demo-agent")
    assert runner.ran("launchctl", "bootstrap", "gui/501")


def test_enable_and_disable_report_their_result(
    macos: None, repo: Path, runner: Runner, capsys: pytest.CaptureFixture[str]
) -> None:
    """The two gate verbs print one line each and reach launchctl."""
    runner.rule(("launchctl", "enable", "gui/501/local.demo-agent"), code=0)
    runner.rule(("launchctl", "disable", "gui/501/local.demo-agent"), code=0)
    runner.rule(("launchctl", "bootout", "gui/501/local.demo-agent"), code=0)
    assert _run("enable", "demo-agent") == 0
    assert capsys.readouterr().out == "svc: demo-agent — enabled\n"
    assert _run("disable", "demo-agent") == 0
    assert capsys.readouterr().out == "svc: demo-agent — disabled and unloaded\n"


def test_unblock_clears_health_and_says_so(
    macos: None, repo: Path, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``unblock`` clears the record without probing the supervisor."""
    record = home / "nucleus" / "state" / "service-stats" / "demo-agent.json"
    record.parent.mkdir(parents=True)
    record.write_text(
        json.dumps({"state": "blocked", "class": "crash-loop", "restarts": []}),
        encoding="utf-8",
    )
    assert _run("unblock", "demo-agent") == 0
    assert capsys.readouterr().out == "svc: unblocked demo-agent\n"
    assert json.loads(record.read_text())["state"] == "stopped"


def test_unblock_reports_an_unknown_name_and_fails(
    macos: None, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A name the registry does not hold is a warning that changes the exit code."""
    assert _run("unblock", "nope") == 1
    assert (
        capsys.readouterr().err
        == "svc: warning: nope — service not found in registry\n"
    )


def test_verify_counts_inactive_rows_and_exits_one(
    macos: None, repo: Path, runner: Runner, capsys: pytest.CaptureFixture[str]
) -> None:
    """``verify`` is the health gate: an inactive row makes it non-zero."""
    assert _run("verify") == 1
    captured = capsys.readouterr()
    assert "demo-agent — inactive" in captured.err
    assert "verify summary: 3 inactive, 0 active" in captured.out
    assert "all services active" not in captured.out


def test_verify_reports_all_active(
    macos: None, repo: Path, runner: Runner, capsys: pytest.CaptureFixture[str]
) -> None:
    """The zero exit is the promise a cron wrapper reads."""
    _running_agent(runner)
    assert _run("verify", "demo-agent") == 0
    captured = capsys.readouterr()
    assert "verify summary: 0 inactive, 1 active" in captured.out
    assert "all services active" in captured.out


def test_verify_treats_an_unconfigured_prefix_as_not_a_service(
    macos: None,
    repo: Path,
    runner: Runner,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A pseudo row is noticed, never counted as an instance."""
    monkeypatch.setattr("nucleus_svc.registry.configured_mounts", lambda _host: ())
    assert _run("verify") == 1
    captured = capsys.readouterr()
    assert (
        "cloud-drive — no instances found for prefix 'local.cloud-mount.'"
        in captured.out
    )
    assert "verify summary: 2 inactive, 0 active" in captured.out


def test_verify_reports_resolved_cloud_mount_instances_under_elevation(
    macos: None,
    repo: Path,
    runner: Runner,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An elevated verify resolves the exported target user's mount instances."""
    monkeypatch.setenv("NUCLEUS_USERNAME", "tester")
    monkeypatch.setattr(context, "elevated", lambda: True)
    monkeypatch.setattr(
        context, "_named_uid", lambda name: 501 if name == "tester" else None
    )
    runner.rule(
        ("launchctl", "asuser", "501", "launchctl", "list"),
        out="PID\tStatus\tLabel\n",
    )

    assert _run("verify", "cloud-drive") == 1
    captured = capsys.readouterr()
    assert "local.cloud-mount.iCloud — configured but not loaded" in captured.err
    assert "no instances found for prefix" not in captured.out
    assert "cannot resolve the invoking user" not in captured.err
    assert "verify summary: 1 inactive, 0 active" in captured.out
    assert runner.ran("launchctl", "asuser", "501", "launchctl", "list")


def _add_timer_service(repo: Path) -> None:
    """Add a timer-firing service to the fixture registry."""
    path = repo / "src" / "nucleus_svc" / "services.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    document["demo-timer"] = {
        "displayName": "Demo Timer",
        "firing": "timer",
        "logging": {"capture": "none"},
        "hosts": {
            "MacBook": {
                "type": "macos-launchctl",
                "service": "local.demo-timer",
                "scope": "user",
                "launchdDomain": "gui",
            }
        },
    }
    path.write_text(json.dumps(document), encoding="utf-8")


def test_verify_treats_an_idle_timer_as_active(
    macos: None, repo: Path, runner: Runner, capsys: pytest.CaptureFixture[str]
) -> None:
    """A periodic oneshot between runs is idle by design, not a verify failure."""
    _add_timer_service(repo)
    assert _run("verify", "demo-timer") == 0
    captured = capsys.readouterr()
    assert "demo-timer" not in captured.err
    assert "all services active" in captured.out


def test_endpoint_prints_one_or_every_endpoint(
    macos: None, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``endpoint`` pretty-prints the registry's network block."""
    assert _run("endpoint", "demo-agent", "default") == 0
    assert json.loads(capsys.readouterr().out) == {
        "host": "127.0.0.1",
        "port": 9000,
        "protocol": "tcp",
    }
    assert _run("endpoint", "demo-agent", "--list-endpoints") == 0
    assert capsys.readouterr().out == "default\n"
    assert _run("endpoint", "--list-endpoints", "demo-agent") == 0
    assert capsys.readouterr().out == "default\n"


def test_endpoint_reports_an_unknown_service_and_missing_endpoint(
    macos: None, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Both mistakes name what was wrong."""
    assert _run("endpoint", "nope") == 1
    assert capsys.readouterr().err == "svc: error: unknown service: nope\n"
    assert _run("endpoint", "demo-agent", "nope") == 1
    assert (
        capsys.readouterr().err
        == 'svc: error: demo-agent — endpoint "nope" not found\n'
    )


def test_verbose_start_reports_the_active_pid(
    macos: None, repo: Path, runner: Runner, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--verbose`` adds the one-line result summary a start produced."""
    _running_agent(runner)
    runner.rule(("launchctl", "start", "local.demo-agent"), code=0)
    assert _run("start", "demo-agent", "--verbose") == 0
    assert "svc: start demo-agent → active, pid 4242" in capsys.readouterr().out


def test_start_unblock_clears_the_record_first(
    macos: None,
    repo: Path,
    home: Path,
    runner: Runner,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--unblock`` clears blocked state before the action."""
    record = home / "nucleus" / "state" / "service-stats" / "demo-agent.json"
    record.parent.mkdir(parents=True)
    record.write_text(
        json.dumps({"state": "blocked", "class": "crash-loop", "restarts": []}),
        encoding="utf-8",
    )
    _running_agent(runner)
    runner.rule(("launchctl", "start", "local.demo-agent"), code=0)
    assert _run("start", "demo-agent", "--unblock") == 0
    assert json.loads(record.read_text())["state"] == "stopped"
    assert capsys.readouterr().err == ""


def test_verbose_is_declared_only_on_start_and_restart(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--verbose`` is scoped to the actions that emit its summaries."""
    assert _run("list", "--verbose") == 2
    assert "unknown option '--verbose'" in capsys.readouterr().err
    assert _run("start", "demo-agent", "--help") == 0
    out = capsys.readouterr().out
    assert "--verbose" in out
    assert _run("restart", "demo-agent", "--help") == 0
    assert "--verbose" in capsys.readouterr().out
    assert _run("list", "--help") == 0
    assert "--verbose" not in capsys.readouterr().out


"""Every concrete svc action that reaches the privileged dispatch path."""
_ACTIONS = (
    "list",
    "status",
    "start",
    "stop",
    "restart",
    "enable",
    "disable",
    "unblock",
    "verify",
    "endpoint",
    "logs",
    "log-paths",
    "log-config",
)


def test_needs_session_table_covers_every_privileged_action() -> None:
    """The table matches every subcommand except health, reset-health, and daemon."""
    expected = tuple(
        sub.handler
        for sub in cli.COMMAND_SPEC.subcommands
        if isinstance(sub.handler, str)
        and sub.handler not in ("health", "reset-health", "daemon")
    )
    assert tuple(sorted(expected)) == tuple(sorted(_ACTIONS))


@pytest.mark.parametrize("action", _ACTIONS)
def test_needs_session_covers_every_action_and_nonprivileged_variant(
    action: str, macos: None, repo: Path
) -> None:
    """System names need one session; user-only, elevated, and no-sudo do not."""
    loaded = registry.Registry.load("MacBook", sudo_prefix=())
    system = cli._Options(action=action, names=("demo-daemon",))
    assert cli._needs_session(system, loaded, elevated=False, sudo_available=True)
    user = cli._Options(action=action, names=("demo-agent",))
    assert not cli._needs_session(user, loaded, elevated=False, sudo_available=True)
    all_rows = cli._Options(action=action)
    assert cli._needs_session(all_rows, loaded, elevated=False, sudo_available=True)
    user_only = cli._Options(
        action=action, names=("demo-daemon",), domain_filter="user"
    )
    assert not cli._needs_session(
        user_only, loaded, elevated=False, sudo_available=True
    )
    assert not cli._needs_session(system, loaded, elevated=True, sudo_available=True)
    assert not cli._needs_session(system, loaded, elevated=False, sudo_available=False)


@pytest.mark.parametrize(
    ("action", "flags"),
    [
        ("list", {"list_services": True}),
        ("status", {"list_services": True}),
        ("list", {"as_json": True}),
        ("start", {"start_enable": True}),
        ("start", {"action_unblock": True}),
        ("start", {"verbose": True}),
        ("stop", {"stop_disable": True}),
        ("restart", {"verbose": True}),
        ("restart", {"action_unblock": True}),
        ("endpoint", {"listing": True}),
    ],
)
def test_needs_session_covers_every_flag_variant(
    action: str, flags: dict[str, bool], macos: None, repo: Path
) -> None:
    """Flag variants keep system rows privileged and user rows unprivileged."""
    loaded = registry.Registry.load("MacBook", sudo_prefix=())
    system = cli._Options(
        action=action,
        names=("demo-daemon",),
        list_services=flags.get("list_services", False),
        as_json=flags.get("as_json", False),
        verbose=flags.get("verbose", False),
        stop_disable=flags.get("stop_disable", False),
        start_enable=flags.get("start_enable", False),
        action_unblock=flags.get("action_unblock", False),
        listing=flags.get("listing", False),
    )
    assert cli._needs_session(system, loaded, elevated=False, sudo_available=True)
    user = cli._Options(
        action=action,
        names=("demo-agent",),
        list_services=flags.get("list_services", False),
        as_json=flags.get("as_json", False),
        verbose=flags.get("verbose", False),
        stop_disable=flags.get("stop_disable", False),
        start_enable=flags.get("start_enable", False),
        action_unblock=flags.get("action_unblock", False),
        listing=flags.get("listing", False),
    )
    assert not cli._needs_session(user, loaded, elevated=False, sudo_available=True)


def test_needs_session_covers_the_bare_listing_flag(macos: None, repo: Path) -> None:
    """A bare listing invocation has no action but still resolves all rows."""
    loaded = registry.Registry.load("MacBook", sudo_prefix=())
    listing = cli._Options(list_services=True)
    assert cli._needs_session(listing, loaded, elevated=False, sudo_available=True)
    user_listing = cli._Options(list_services=True, domain_filter="user")
    assert not cli._needs_session(
        user_listing, loaded, elevated=False, sudo_available=True
    )


def test_needs_session_health_mutation_covers_non_launchd_system_row(
    repo: Path,
) -> None:
    """A health mutation on a system row needs a session without launchd involvement."""
    loaded = registry.Registry.load("NixOS", sudo_prefix=())
    system = cli._Options(health_verb="clear", names=("demo-daemon",))
    assert cli._needs_session(system, loaded, elevated=False, sudo_available=True)
    user = cli._Options(health_verb="clear", names=("demo-agent",))
    assert not cli._needs_session(user, loaded, elevated=False, sudo_available=True)
    read = cli._Options(health_verb="field", names=("demo-daemon",))
    assert not cli._needs_session(read, loaded, elevated=False, sudo_available=True)


def test_reset_health_requires_exactly_one_scope(
    repo: Path,
    macos: None,
    runner: Runner,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Neither or both of --user and --system is a usage error."""
    assert _run("reset-health") == 2
    assert "exactly one of --user or --system" in capsys.readouterr().err
    assert _run("reset-health", "--user", "--system") == 2
    assert "exactly one of --user or --system" in capsys.readouterr().err
    assert not any(call and call[0] == "sudo" for call in runner.calls)


def test_reset_health_user_clears_user_store_without_sudo(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    macos: None,
    repo: Path,
    runner: Runner,
) -> None:
    """--user clears only the USER store and never starts a sudo session."""
    monkeypatch.setattr(context, "user_root", lambda: tmp_path / "user")
    monkeypatch.setattr(context, "system_root", lambda: tmp_path / "system")
    monkeypatch.setattr(health_records, "boot_id", lambda **_kwargs: "boot-1")
    user_store = health_records.HealthStore(scope="user", root=tmp_path / "user")
    system_store = health_records.HealthStore(scope="system", root=tmp_path / "system")
    user_store.set_blocked("demo-agent", "crash-loop", "restart-loop")
    system_store.set_blocked("demo-daemon", "crash-loop", "restart-loop")

    assert _run("reset-health", "--user") == 0
    assert user_store.is_blocked("demo-agent") is False
    assert system_store.is_blocked("demo-daemon") is True
    assert not any(call and call[0] == "sudo" for call in runner.calls)


def test_reset_health_system_root_calls_store_without_sudo(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    macos: None,
    repo: Path,
    runner: Runner,
) -> None:
    """An elevated --system reset clears the SYSTEM store directly."""
    monkeypatch.setattr(context, "user_root", lambda: tmp_path / "user")
    monkeypatch.setattr(context, "system_root", lambda: tmp_path / "system")
    monkeypatch.setattr(health_records, "boot_id", lambda **_kwargs: "boot-1")
    monkeypatch.setattr(context, "elevated", lambda: True)
    user_store = health_records.HealthStore(scope="user", root=tmp_path / "user")
    system_store = health_records.HealthStore(scope="system", root=tmp_path / "system")
    user_store.set_blocked("demo-agent", "crash-loop", "restart-loop")
    system_store.set_blocked("demo-daemon", "crash-loop", "restart-loop")

    assert _run("reset-health", "--system") == 0
    assert system_store.is_blocked("demo-daemon") is False
    assert user_store.is_blocked("demo-agent") is True
    assert not any(call and call[0] == "sudo" for call in runner.calls)


def test_reset_health_system_nonroot_reenters_same_command_with_sudo_and_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    macos: None,
    repo: Path,
    runner: Runner,
) -> None:
    """--system non-root re-enters reset-health under one sudo session with its env."""
    monkeypatch.setattr(context, "user_root", lambda: tmp_path / "user")
    monkeypatch.setattr(context, "system_root", lambda: tmp_path / "system")
    monkeypatch.setattr(health_records, "boot_id", lambda **_kwargs: "boot-1")
    forward = (
        "NUCLEUS_HOST",
        "NUCLEUS_SERVICES_JSON",
        "NUCLEUS_REPO_ROOT",
        "NUCLEUS_USER_ROOT",
        "NUCLEUS_LOG_DIR",
        "NUCLEUS_SYSTEM_LOG_DIR",
        "NUCLEUS_NONINTERACTIVE",
    )
    for name in forward:
        monkeypatch.setenv(
            name, "1" if name == "NUCLEUS_NONINTERACTIVE" else f"value-{name}"
        )
    monkeypatch.setattr(cli.sudo, "is_interactive", lambda: False)
    system_store = health_records.HealthStore(scope="system", root=tmp_path / "system")
    system_store.set_blocked("demo-daemon", "crash-loop", "restart-loop")
    runner.rule(("sudo", "-n", "env"), code=0)

    assert _run("reset-health", "--system") == 0
    expected = (
        "sudo",
        "-n",
        "env",
        *(f"{name}={os.environ[name]}" for name in forward),
        *command_argv(repo / "src", "svc", "reset-health", "--system"),
    )
    assert runner.calls == [("sudo", "-n", "-v"), expected]
    assert system_store.is_blocked("demo-daemon") is True


def test_reset_health_system_missing_sudo_is_a_concrete_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    macos: None,
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A missing sudo names the command and leaves the SYSTEM store blocked."""
    monkeypatch.setattr(context, "user_root", lambda: tmp_path / "user")
    monkeypatch.setattr(context, "system_root", lambda: tmp_path / "system")
    monkeypatch.setattr(health_records, "boot_id", lambda **_kwargs: "boot-1")
    monkeypatch.setattr(cli.shutil, "which", lambda _name: None)
    system_store = health_records.HealthStore(scope="system", root=tmp_path / "system")
    system_store.set_blocked("demo-daemon", "crash-loop", "restart-loop")

    assert _run("reset-health", "--system") == 1
    error = capsys.readouterr().err
    assert "nucleus svc reset-health --system" in error
    assert "requires elevation" in error
    assert system_store.is_blocked("demo-daemon") is True


def test_system_health_mutation_reenters_same_command_under_sudo(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    macos: None,
    repo: Path,
    runner: Runner,
) -> None:
    """A system health clear re-enters the identical health command under sudo."""
    monkeypatch.setattr(context, "user_root", lambda: tmp_path / "user")
    monkeypatch.setattr(context, "system_root", lambda: tmp_path / "system")
    monkeypatch.setattr(health_records, "boot_id", lambda **_kwargs: "boot-1")
    monkeypatch.setattr(cli.sudo, "is_interactive", lambda: False)
    for name in (
        "NUCLEUS_HOST",
        "NUCLEUS_SERVICES_JSON",
        "NUCLEUS_REPO_ROOT",
        "NUCLEUS_USER_ROOT",
        "NUCLEUS_LOG_DIR",
        "NUCLEUS_SYSTEM_LOG_DIR",
        "NUCLEUS_NONINTERACTIVE",
    ):
        monkeypatch.delenv(name, raising=False)
    system_store = health_records.HealthStore(scope="system", root=tmp_path / "system")
    system_store.set_blocked("demo-daemon", "crash-loop", "restart-loop")
    runner.rule(("sudo", "-n", "env"), code=0)

    assert _run("health", "clear", "demo-daemon") == 0
    expected = (
        "sudo",
        "-n",
        "env",
        "NUCLEUS_NONINTERACTIVE=1",
        *command_argv(repo / "src", "svc", "health", "clear", "demo-daemon"),
    )
    assert runner.calls == [("sudo", "-n", "-v"), expected]
    assert system_store.is_blocked("demo-daemon") is True


def test_health_scope_contradiction_is_refused_before_sudo_session(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    macos: None,
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A flag contradicting the row scope is a usage error before any sudo prompt."""
    monkeypatch.setattr(context, "user_root", lambda: tmp_path / "user")
    monkeypatch.setattr(context, "system_root", lambda: tmp_path / "system")
    monkeypatch.setattr(cli, "_needs_session", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(
        cli.sudo.SudoSession,
        "start",
        lambda _self: pytest.fail("SudoSession started before scope validation"),
    )

    assert _run("health", "clear", "--user", "demo-daemon") == 2
    assert "--user contradicts" in capsys.readouterr().err
    assert _run("health", "clear", "--system", "demo-agent") == 2
    assert "--system contradicts" in capsys.readouterr().err


def test_malformed_health_command_is_refused_before_sudo_session(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A mutating health verb with no instance never starts a sudo session."""
    monkeypatch.setattr(
        cli,
        "_needs_session",
        lambda *_args, **_kwargs: pytest.fail("session needed for malformed health"),
    )
    monkeypatch.setattr(
        cli.sudo.SudoSession,
        "start",
        lambda _self: pytest.fail("SudoSession started before health validation"),
    )

    assert _run("health", "clear") == 2
    assert "missing required argument 'instance'" in capsys.readouterr().err
    with pytest.raises(UsageError, match="missing required argument 'instance'"):
        cli._run(
            Parsed(command=("health", "clear"), values={}),
            Invocation("svc", ("health", "clear"), frozenset(), {}),
        )


def test_unprivileged_system_health_read_succeeds(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    macos: None,
    repo: Path,
    runner: Runner,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unprivileged system health read needs no session and answers the record."""
    monkeypatch.setattr(context, "user_root", lambda: tmp_path / "user")
    monkeypatch.setattr(context, "system_root", lambda: tmp_path / "system")
    monkeypatch.setattr(health_records, "boot_id", lambda **_kwargs: "boot-1")
    system_store = health_records.HealthStore(scope="system", root=tmp_path / "system")
    system_store.set_blocked("demo-daemon", "crash-loop", "restart-loop")

    assert _run("health", "field", "demo-daemon", "class") == 0
    assert capsys.readouterr().out.strip() == "crash-loop"
    assert _run("health", "is-blocked", "demo-daemon") == 0
    assert not any(call and call[0] == "sudo" for call in runner.calls)


def test_listing_and_supervisor_read_row_scope_store(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    macos: None,
    repo: Path,
    runner: Runner,
) -> None:
    """Listing and supervisor read a system row's health from the SYSTEM store."""
    monkeypatch.setattr(context, "user_root", lambda: tmp_path / "user")
    monkeypatch.setattr(context, "system_root", lambda: tmp_path / "system")
    monkeypatch.setattr(health_records, "boot_id", lambda **_kwargs: "boot-1")
    system_store = health_records.HealthStore(scope="system", root=tmp_path / "system")
    system_store.set_blocked("demo-daemon", "crash-loop", "restart-loop")
    system_store.set_field("demo-daemon", "restarts", [int(time.time())] * 10)
    status = supervisor.status(
        "demo-daemon",
        {
            "type": "macos-launchctl",
            "service": "local.demo-daemon",
            "scope": "system",
            "launchdDomain": "system",
        },
        (),
    )
    loaded = registry.Registry.load("MacBook", sudo_prefix=())
    row = loaded.resolve(("demo-daemon",))[0]

    listed = listing.status_json(loaded, row, sudo_prefix=())

    assert status["blocked"] == "crash-loop"
    assert listed["blocked"] == "crash-loop"
    assert listed["crashLoop"] == "LOOP"
