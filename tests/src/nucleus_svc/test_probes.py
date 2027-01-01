"""Seam tests for the probes, the mount table, the port cleaner, and health."""

import json
import socket
from collections.abc import Sequence
from pathlib import Path
from typing import override

import pytest

from nucleus.core import jsonio, process, services, stream
from nucleus_svc import (
    context,
    entries,
    health_records,
    liveness,
    mounts,
    ports,
    registry,
    supervisor,
)

from .conftest import Runner

"""Public API of this test module (empty)."""
__all__ = ()


def test_tcp_probe_reports_live_and_dead(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A refused connection is dead, not unknown."""

    def accepted(_address: tuple[str, int], timeout: float) -> socket.socket:
        """Pretend the port accepted the connection."""
        del timeout
        return socket.socket()

    monkeypatch.setattr(socket, "create_connection", accepted)
    assert liveness._tcp("127.0.0.1", "9000", 5) is True

    def refused(_address: tuple[str, int], timeout: float) -> None:
        """Refuse the connection the way the OS does."""
        del timeout
        raise ConnectionRefusedError

    monkeypatch.setattr(socket, "create_connection", refused)
    assert liveness._tcp("127.0.0.1", "9000", 5) is False


def test_http_probe_honours_the_declared_status_and_subset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 503 is dead, and a 200 still has to carry the declared JSON subset."""

    def reply(code: str, body: str):
        """Return a curl stand-in that writes ``body`` and answers ``code``."""

        def run(argv: Sequence[str], **_options: object) -> process.Completed:
            """Write the response body where curl would have written it."""
            target = Path(argv[argv.index("-o") + 1])
            target.write_text(body, encoding="utf-8")
            return process.Completed(
                argv=tuple(argv), returncode=0, stdout=code, stderr=""
            )

        return run

    endpoint = {
        "host": "127.0.0.1",
        "port": 9000,
        "protocol": "http",
        "health": {"path": "/health", "expect": {"bodyJsonSubset": {"ok": True}}},
    }
    monkeypatch.setattr(stream, "run", reply("200", '{"ok": true, "extra": 1}'))
    assert liveness._http("http://127.0.0.1:9000/health", 5, endpoint["health"]) is True
    monkeypatch.setattr(stream, "run", reply("200", '{"ok": false}'))
    assert (
        liveness._http("http://127.0.0.1:9000/health", 5, endpoint["health"]) is False
    )
    monkeypatch.setattr(stream, "run", reply("503", "{}"))
    assert (
        liveness._http("http://127.0.0.1:9000/health", 5, endpoint["health"]) is False
    )


def test_http_probe_timeout_is_unknown_not_dead(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A timed-out probe must never read as a confident false negative."""

    def timeout(argv: Sequence[str], **_options: object) -> process.Completed:
        """Fail the way curl reports a timeout."""
        return process.Completed(
            argv=tuple(argv), returncode=28, stdout="000", stderr=""
        )

    monkeypatch.setattr(stream, "run", timeout)
    assert (
        liveness._http("http://127.0.0.1:9000/health", 5, {"path": "/health"}) is None
    )


def test_mount_table_states(runner: Runner) -> None:
    """The four table verdicts stay apart, including the unreadable one."""
    runner.rule(("mount",), out="/dev/disk4s1 on /mnt/clouds (nfs, nodev)\n")
    assert mounts.state("/mnt/clouds") == "present"
    runner.rule(("mount",), out="")
    assert mounts.state("/mnt/clouds") == "absent:empty"
    runner.rule(("mount",), code=1)
    assert mounts.state("/mnt/clouds") == "unknown:mount-status-1"
    runner.rule(("mount",), out="/dev/disk4s1 on /other (nfs)\n")
    assert mounts.state("/mnt/clouds") == "absent:not-listed"


def test_mount_table_timeout_is_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A bounded read that expires cannot claim the volume is absent."""

    def expire(_argv: Sequence[str], **_options: object) -> process.Completed:
        """Refuse to answer within the bound."""
        raise TimeoutError

    monkeypatch.setattr(stream, "run", expire)
    assert mounts.state("/mnt/clouds") == "unknown:probe-bound"
    assert mounts.contains("/mnt/clouds") is True


def test_an_empty_mount_table_warns_before_saying_not_mounted(
    runner: Runner, capsys: pytest.CaptureFixture[str]
) -> None:
    """The empty table is a known blind spot, so it says so."""
    runner.rule(("mount",), out="")
    assert mounts.contains("/mnt/clouds") is False
    assert capsys.readouterr().err == (
        "svc-instances: warning: the mount table is empty, "
        "assuming '/mnt/clouds' is not mounted\n"
    )


def test_wait_released_returns_once_the_volume_leaves(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The wait polls until the table stops listing the mount."""
    answers = iter([True, True, False])
    monkeypatch.setattr(mounts, "contains", lambda _mount, **_options: next(answers))
    assert mounts.wait_released("/mnt/clouds") is True


def test_wait_released_stops_at_its_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A volume that never leaves is reported, not waited on forever."""
    monkeypatch.setattr(mounts, "contains", lambda _mount, **_options: True)
    assert mounts.wait_released("/mnt/clouds", timeout=0.002) is False


def test_terminate_escalates_and_reports_the_port_clear(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stray listener gets SIGTERM, and the port clears."""
    calls: list[tuple[str, ...]] = []
    pids = iter([("12",), ()])

    def run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Record the call and answer the two lsof reads differently."""
        calls.append(tuple(argv))
        if argv[:2] == ("lsof", "-ti"):
            found = next(pids)
            return process.Completed(
                argv=tuple(argv), returncode=0, stdout="\n".join(found), stderr=""
            )
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(stream, "run", run)
    monkeypatch.setattr("nucleus_svc.ports.shutil.which", lambda _name: "/usr/bin/lsof")
    assert ports.terminate("9000") is True
    assert calls[1] == ("kill", "-TERM", "12")


def test_health_status_reads_the_restart_window(home: Path) -> None:
    """The crash-loop column is computed from the recorded restart stamps."""
    store = health_records.HealthStore.for_scope("user")
    record = home / "nucleus" / "state" / "service-stats" / "demo-agent.json"
    record.parent.mkdir(parents=True)
    record.write_text(
        json.dumps({"restarts": [0.0, 0.0, 0.0, 0.0, 0.0, 0.0]}), encoding="utf-8"
    )
    assert store.status("demo-agent") == "OK"
    record.write_text(json.dumps({"restarts": "bad"}), encoding="utf-8")
    assert store.status("demo-agent", quiet=True) == "OK"


def test_clear_absent_record_is_not_an_error(home: Path) -> None:
    """Clearing a service that never recorded anything succeeds without writing."""
    assert health_records.HealthStore.for_scope("user").clear("demo-agent") is True
    assert not (
        home / "nucleus" / "state" / "service-stats" / "demo-agent.json"
    ).exists()


def test_bootstrap_retries_the_asynchronous_unload_race(
    runner: Runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The known "Bootstrap failed: 5" race is retried once before giving up."""

    class Sequenced(Runner):
        """A runner whose bootstrap answers differ per attempt."""

        def __init__(self) -> None:
            """Start with one failure to play."""
            super().__init__()
            self.attempts = 0

        @override
        def __call__(
            self, argv: Sequence[str], **_options: object
        ) -> process.Completed:
            """Fail the first bootstrap, accept the second."""
            key = tuple(argv)
            self.calls.append(key)
            if key[:2] == ("launchctl", "bootstrap"):
                self.attempts += 1
                if self.attempts == 1:
                    return process.Completed(
                        argv=key,
                        returncode=5,
                        stdout="Bootstrap failed: 5: Input/output error",
                        stderr="",
                    )
                return process.Completed(argv=key, returncode=0, stdout="", stderr="")
            if key[:2] == ("launchctl", "print"):
                return process.Completed(argv=key, returncode=1, stdout="", stderr="")
            return process.Completed(argv=key, returncode=0, stdout="", stderr="")

    sequenced = Sequenced()
    monkeypatch.setattr(stream, "run", sequenced)
    loaded, output = supervisor.bootstrap_plist(
        "gui/501", "/tmp/x.plist", "gui/501/local.demo-agent", ()
    )
    assert loaded is True
    assert output == ""
    assert sequenced.attempts == 2

    monkeypatch.setattr(stream, "run", runner)
    runner.rule(("launchctl", "bootstrap"), code=1, out="Bootstrap failed: 5: x")
    loaded, output = supervisor.bootstrap_plist(
        "gui/501", "/tmp/x.plist", "gui/501/local.demo-agent", ()
    )
    assert loaded is False
    assert "Bootstrap failed" in output


def test_an_unload_spawns_only_the_manager(runner: Runner) -> None:
    """No host-specific binary sits on the unload path.

    A probe that spawns an absolute path this host lacks raises instead of
    answering, and the raise takes the whole action with it, so an aggregate
    disable stopped after its first instance.
    """
    target = "gui/501/local.cloud-mount.iCloud"
    assert supervisor.bootout_wait(target, ()) is True
    assert [call[0] for call in runner.calls] == ["launchctl", "launchctl"]
    assert runner.ran("launchctl", "bootout")
    assert runner.ran("launchctl", "print", target)


def test_the_unload_waits_only_where_launchctl_takes_the_flag(
    runner: Runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The flag follows the host's macOS version, and a host without one gets the plain verb."""
    target = "gui/501/local.cloud-mount.iCloud"
    for release in ("26.1", "15.6", ""):
        runner.calls.clear()
        monkeypatch.setattr(
            "nucleus_svc.supervisor.platform.mac_ver",
            lambda release=release: (release, ("", "", ""), "arm64"),
        )
        assert supervisor.bootout_wait(target, ()) is True
        assert runner.ran("launchctl", "bootout", "--wait", target) is (
            release == "26.1"
        )
        assert runner.ran("launchctl", "bootout", target) is (release != "26.1")


def test_registry_reports_an_unknown_instance_with_the_prefix(
    macos: None, repo: Path, runner: Runner
) -> None:
    """The error names the prefix the caller could have used."""
    runner.rule(("launchctl", "list"), out="PID\tStatus\tLabel\n")
    loaded = registry.Registry.load("MacBook", sudo_prefix=())
    row = loaded.resolve(("local.cloud-mount.Nope",))[0]
    assert row.is_error
    assert row.error == (
        "no such instance with prefix 'local.cloud-mount.', run 'nucleus svc list'"
    )


def test_instance_suffix_and_log_dirs() -> None:
    """The suffix is the bare mount id, and the template replaces ``<instance>``."""
    entry = {
        "service": "local.cloud-mount.",
        "type": "macos-launchctl",
        "logging": {"instanceDirs": {"user": ["cloud-drive-mount-<instance>"]}},
    }
    assert services.instance_suffix(entry, "local.cloud-mount.iCloud") == "iCloud"
    assert entries.instance_log_dirs(
        entry, "/logs", "/system/logs", "local.cloud-mount.iCloud"
    ) == ("/logs/cloud-drive-mount-iCloud",)


def test_liveness_column_is_na_for_a_configured_row(repo: Path) -> None:
    """A row nothing probed never claims a liveness verdict."""
    document = context.services_document()
    assert liveness.column(document, "demo-agent", "configured") == "n/a"


def test_object_of_rejects_a_sequence() -> None:
    """A list is not an object, however JSON-shaped it is."""
    assert context.object_of([1]) is None
    assert context.object_of({"a": 1}) == {"a": 1}


def test_systemd_argv_puts_the_binary_first(runner: Runner) -> None:
    """``--user`` is an argument to systemctl, never the argv[0] the runner execs."""
    supervisor.systemd_state(("--user",), "is-active", "demo.service")
    supervisor.systemd_show(("--user",), "demo.service", "MainPID")
    supervisor.systemd_run(("--user",), "restart", "demo.service")
    supervisor._systemd_instances(
        {"type": "nixos-systemctl", "scope": "user", "service": "cloud-mount@"},
        "cloud-mount@",
    )
    for call in runner.calls:
        assert call[0] == "systemctl", call
    assert runner.calls[0] == ("systemctl", "--user", "is-active", "demo.service")
    assert runner.calls[3][:3] == ("systemctl", "--user", "--no-pager")


def test_liveness_column_maps_the_probe_answer(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The column keeps live, dead, unknown, and no-endpoint apart."""
    document = context.services_document()
    monkeypatch.setattr(liveness, "probe", lambda _endpoint: True)
    assert liveness.column(document, "demo-agent", "live") == "live"
    monkeypatch.setattr(liveness, "probe", lambda _endpoint: False)
    assert liveness.column(document, "demo-agent", "live") == "dead"
    monkeypatch.setattr(liveness, "probe", lambda _endpoint: None)
    assert liveness.column(document, "demo-agent", "live") == "unknown"
    assert liveness.column(document, "demo-daemon", "live") == "-"
    assert liveness.column(document, "missing", "live") == "-"
    assert liveness.column(document, "demo-agent", "configured") == "n/a"


# --- live instance enumeration ------------------------------------------------


def _prefix_entry(
    svc_type: str, service: str, scope: str = "user"
) -> dict[str, jsonio.JSON]:
    """Return one prefix-match host entry of the given supervisor kind."""
    return {
        "type": svc_type,
        "service": service,
        "scope": scope,
        "prefixMatch": True,
    }


def test_launchd_instances_match_the_literal_prefix_only(
    macos: None, runner: Runner
) -> None:
    """A label the prefix does not start with is not one of its instances.

    WHY literal: registry prefixes carry literal dots, so a regex would treat
    them as wildcards and match unrelated labels.

    WHY the host: the enumeration asks ``launchctl`` for the invoking user's
    domain when the process has no uid, so the fixture pins a real one.
    """
    runner.rule(
        ("launchctl", "list"),
        out=(
            "PID\tStatus\tLabel\n"
            "4242\t0\tlocal.cloud-mount.a\n"
            "4242\t0\txlocal.cloud-mount.b\n"
            "4242\t0\tlocal.cloud-mount.c\n"
            "4242\t0\tunrelated\n"
        ),
    )
    assert supervisor.live_instances(
        _prefix_entry("macos-launchctl", "local.cloud-mount.")
    ) == ("local.cloud-mount.a", "local.cloud-mount.c")
    assert runner.ran("launchctl", "list")


def test_no_live_instance_is_an_empty_tuple_not_an_error(
    macos: None, runner: Runner
) -> None:
    """A manager that knows nothing matching answers empty, which callers accept."""
    runner.rule(("launchctl", "list"), out="PID\tStatus\tLabel\n")
    assert supervisor.live_instances(_prefix_entry("macos-launchctl", "local.x.")) == ()
    assert runner.ran("launchctl", "list")


def test_systemd_instances_match_the_literal_prefix_only(runner: Runner) -> None:
    """The systemd half applies the same literal comparison to unit names."""
    runner.rule(
        ("systemctl",),
        out=(
            "cloud-mount-b.service loaded active running fake\n"
            "xcloud-mount-c.service loaded active running fake\n"
        ),
    )
    assert supervisor.live_instances(
        _prefix_entry("nixos-systemctl", "cloud-mount-", "system")
    ) == ("cloud-mount-b.service",)


def test_an_entry_with_no_prefix_enumerates_nothing(runner: Runner) -> None:
    """Without a prefix the comparison would match every row, so it is refused.

    WHY: an empty prefix makes a ``startswith`` test true of every label the
    manager knows, which is the one input the enumeration must never expand.
    """
    runner.rule(("launchctl", "list"), out="PID\tStatus\tLabel\n4242\t0\tother\n")
    assert supervisor.live_instances(_prefix_entry("macos-launchctl", "")) == ()


def test_a_non_prefix_entry_names_only_itself(runner: Runner) -> None:
    """A plain row stands for one id, so it has no instances to enumerate."""
    assert (
        supervisor.live_instances({"type": "macos-launchctl", "service": "one"}) == ()
    )
