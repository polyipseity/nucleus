"""The POSIX supervisor backends, exercised against a recorded manager."""

from collections.abc import Sequence

import pytest

from nucleus.core import process, stream
from nucleus_svc import context, supervisor, supervisors

"""Public API of this test module."""
__all__ = ()

"""A launchd ``print`` reply for a running job on its fourth run."""
_RUNNING = """\
\tstate = running
\truns = 4
\tlast exit code = 78: EX_CONFIG
"""

"""A launchd ``print`` reply for a job that never exited."""
_NEVER = """\
\tstate = not running
\truns = 0
\tlast exit code = (never exited)
"""


class Recording:
    """A ``stream.run`` stand-in that answers from a scripted table."""

    def __init__(self, answers: dict[tuple[str, ...], str]) -> None:
        """Bind the answers each exact argv produces."""
        self.answers = answers
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Record the call and return ``argv``'s scripted answer."""
        self.calls.append(tuple(argv))
        return process.Completed(tuple(argv), 0, self.answers.get(tuple(argv), ""), "")


def _capture_stream(
    monkeypatch: pytest.MonkeyPatch, *, stdout: str
) -> list[dict[str, object]]:
    """Record each ``stream.run`` option set and answer ``stdout`` with success."""
    calls: list[dict[str, object]] = []

    def fake(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the options and answer ``stdout``."""
        calls.append(options)
        return process.Completed(
            argv=tuple(argv), returncode=0, stdout=stdout, stderr=""
        )

    monkeypatch.setattr(stream, "run", fake)
    return calls


@pytest.fixture
def launchd(monkeypatch: pytest.MonkeyPatch) -> Recording:
    """Stub the manager and the plist probe so the backend reads a running job."""
    answers: dict[tuple[str, ...], str] = {
        ("launchctl", "print", "gui/501/local.redis"): _RUNNING,
        (
            "launchctl",
            "print-disabled",
            "gui/501",
        ): 'disabled services = {\n\t"local.redis" => enabled\n}',
    }
    recorder = Recording(answers)
    monkeypatch.setattr(stream, "run", recorder)
    monkeypatch.setattr(supervisors, "_launchd_plist", lambda _scope, _label: _Plist())
    monkeypatch.setattr(supervisors.supervisor, "session_uid", lambda **kwargs: 501)
    return recorder


class _Plist:
    """A plist path that claims to exist, for the enabled probe."""

    def is_file(self) -> bool:
        """Report the job as installed."""
        return True


def test_launchd_binds_the_domain_target(launchd: Recording) -> None:
    """The per-user gui job resolves to ``gui/<uid>/<label>``."""
    backend = supervisors.adapter(
        {"type": "macos-launchctl", "service": "local.redis", "scope": "user"},
        sudo_prefix=(),
    )

    assert backend.kind == "launchd"
    assert backend.live("local.redis") is True
    assert ("launchctl", "print", "gui/501/local.redis") in launchd.calls


def test_launchd_reports_the_run_count(launchd: Recording) -> None:
    """``runs =`` is read as the generation token."""
    backend = supervisors.adapter(
        {"type": "macos-launchctl", "service": "local.redis", "scope": "user"},
        sudo_prefix=(),
    )

    assert backend.generation("local.redis") == 4


def test_launchd_reads_the_leading_exit_integer(launchd: Recording) -> None:
    """``78: EX_CONFIG`` reads as 78, which is what makes the repair reachable."""
    backend = supervisors.adapter(
        {"type": "macos-launchctl", "service": "local.redis", "scope": "user"},
        sudo_prefix=(),
    )

    assert backend.last_exit("local.redis") == 78


def test_system_launchd_reads_carry_the_session_prefix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Live, generation, and last-exit probes all carry the system sudo prefix."""
    answers: dict[tuple[str, ...], str] = {
        ("sudo", "-n", "launchctl", "print", "system/local.redis"): _RUNNING,
    }
    recorder = Recording(answers)
    monkeypatch.setattr(stream, "run", recorder)
    monkeypatch.setattr(supervisors, "_launchd_plist", lambda _scope, _label: _Plist())
    monkeypatch.setattr(supervisors.supervisor, "session_uid", lambda **kwargs: 501)
    backend = supervisors.adapter(
        {"type": "macos-launchctl", "service": "local.redis", "scope": "system"},
        sudo_prefix=("sudo", "-n"),
    )

    assert backend.live("local.redis") is True
    assert backend.generation("local.redis") == 4
    assert backend.last_exit("local.redis") == 78
    assert recorder.calls == [
        ("sudo", "-n", "launchctl", "print", "system/local.redis"),
        ("sudo", "-n", "launchctl", "print", "system/local.redis"),
        ("sudo", "-n", "launchctl", "print", "system/local.redis"),
    ]


def test_launchd_reads_a_never_exited_job_as_zero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A job that never exited has no status, and zero is the truthful reading."""
    answers: dict[tuple[str, ...], str] = {
        ("launchctl", "print", "gui/501/local.redis"): _NEVER
    }
    monkeypatch.setattr(stream, "run", Recording(answers))
    monkeypatch.setattr(supervisors.supervisor, "session_uid", lambda **kwargs: 501)
    backend = supervisors.adapter(
        {"type": "macos-launchctl", "service": "local.redis", "scope": "user"},
        sudo_prefix=(),
    )

    assert backend.last_exit("local.redis") == 0


def test_launchd_start_addresses_the_bare_gui_domain(
    launchd: Recording, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Recovery takes the gui domain, never the composed gui/<uid> domain target."""
    recorded: list[tuple[str, str, int]] = []

    def fake_recover(
        domain: str,
        label: str,
        prefix: Sequence[str],
        uid: int,
        **_options: object,
    ) -> bool:
        """Record the addressed domain and report a converged reload."""
        del prefix
        recorded.append((domain, label, uid))
        return True

    monkeypatch.setattr(supervisor, "recover", fake_recover)
    backend = supervisors.adapter(
        {
            "type": "macos-launchctl",
            "service": "local.redis",
            "scope": "user",
            "launchdDomain": "gui",
        },
        sudo_prefix=(),
    )

    assert backend.enabled("local.redis") is True
    assert backend.start("local.redis") is True
    assert recorded == [("gui", "local.redis", 501)]
    assert ("launchctl", "print-disabled", "gui/501") in launchd.calls


def test_launchd_enabled_requires_the_plist(
    launchd: Recording, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An uninstalled job reads as not enabled, so the watchdog reports it."""
    monkeypatch.setattr(
        supervisors, "_launchd_plist", lambda _scope, _label: _Missing()
    )

    backend = supervisors.adapter(
        {"type": "macos-launchctl", "service": "local.redis", "scope": "user"},
        sudo_prefix=(),
    )

    assert backend.enabled("local.redis") is False


class _Missing:
    """A plist path that claims not to exist."""

    def is_file(self) -> bool:
        """Report the job as uninstalled."""
        return False


def test_systemd_reads_the_restart_counter(monkeypatch: pytest.MonkeyPatch) -> None:
    """``NRestarts`` is the generation token on NixOS."""
    answers: dict[tuple[str, ...], str] = {
        ("systemctl", "--user", "show", "-p", "NRestarts", "redis.service"): "7\n",
    }
    monkeypatch.setattr(stream, "run", Recording(answers))
    backend = supervisors.adapter(
        {"type": "nixos-systemctl", "service": "redis.service", "scope": "user"},
        sudo_prefix=(),
    )

    assert backend.kind == "systemd"
    assert backend.generation("redis.service") == 7


def test_a_stopped_user_job_probe_stays_hidden(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stopped per-user job's ``launchctl print`` answer is parsed, never shown."""
    calls = _capture_stream(monkeypatch, stdout="state = exited\nlast exit code = 1\n")
    monkeypatch.setattr(context, "elevated", lambda: False)
    monkeypatch.setattr(supervisor, "session_uid", lambda **kwargs: 501)
    monkeypatch.setattr(
        supervisor, "service_enabled", lambda *args, **kwargs: "enabled"
    )
    monkeypatch.setattr(supervisor, "_launchctl_list_line", lambda *args: "")
    entry = {"type": "macos-launchctl", "service": "local.example", "scope": "user"}

    supervisor._macos_status(entry, "local.example")

    (call,) = calls
    assert call["display"] is stream.Display.HIDDEN
    assert call["reason"] is stream.HiddenReason.PROTOCOL
    assert call["label"] == "svc"


def test_a_system_job_print_dump_stays_out_of_the_log(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The system-scope print dump is a machine-read answer, never archived."""
    calls = _capture_stream(monkeypatch, stdout="state = running\npid = 4242\n")
    monkeypatch.setattr(supervisor, "_launchctl_list_line", lambda *args: "")
    monkeypatch.setattr(
        supervisor, "service_enabled", lambda *args, **kwargs: "enabled"
    )
    entry = {"type": "macos-launchctl", "service": "local.example", "scope": "system"}

    supervisor._macos_status(entry, "local.example")

    (call,) = calls
    assert call["display"] is stream.Display.HIDDEN
    assert call["reason"] is stream.HiddenReason.PROTOCOL
    assert call["label"] == "svc"


def test_a_failed_instance_list_reports_what_failed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed ``launchctl list`` names the prefix and its status, then answers empty."""
    monkeypatch.setattr(
        stream,
        "run",
        lambda *args, **kwargs: process.Completed(
            argv=(), returncode=1, stdout="", stderr="Bad request"
        ),
    )
    entry = {
        "type": "macos-launchctl",
        "service": "local.",
        "scope": "user",
        "prefixMatch": True,
    }

    assert supervisor.live_instances(entry) == ()
    assert (
        capsys.readouterr().err
        == "svc: error: local. — launchctl list failed with status 1\n"
    )


def test_systemd_treats_masked_as_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """A masked unit reads as switched off."""
    answers: dict[tuple[str, ...], str] = {
        ("systemctl", "--user", "is-enabled", "redis.service"): "masked\n",
    }
    monkeypatch.setattr(stream, "run", Recording(answers))
    backend = supervisors.adapter(
        {"type": "nixos-systemctl", "service": "redis.service", "scope": "user"},
        sudo_prefix=(),
    )

    assert backend.enabled("redis.service") is False


def test_systemd_system_scope_uses_the_system_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A system-scope unit is addressed with ``--system``."""
    recorder = Recording(
        {
            (
                "systemctl",
                "--system",
                "show",
                "-p",
                "ExecMainStatus",
                "redis.service",
            ): "1\n"
        }
    )
    monkeypatch.setattr(stream, "run", recorder)
    backend = supervisors.adapter(
        {"type": "nixos-systemctl", "service": "redis.service", "scope": "system"},
        sudo_prefix=(),
    )

    assert backend.last_exit("redis.service") == 1
    assert (
        "systemctl",
        "--system",
        "show",
        "-p",
        "ExecMainStatus",
        "redis.service",
    ) in (recorder.calls)


def test_unknown_type_has_no_backend() -> None:
    """A type neither host owns raises instead of resolving to a guess."""
    with pytest.raises(supervisors.SupervisorError):
        supervisors.adapter({"type": "windows-schtask"}, sudo_prefix=())


def test_supervisor_refuses_a_launchd_row_without_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A missing scope is an error, never an implicit system-scope launchd row."""
    monkeypatch.setattr(
        stream,
        "run",
        lambda *_args, **_kwargs: pytest.fail("probed before scope validation"),
    )
    entry = {"type": "macos-launchctl", "service": "local.x"}

    with pytest.raises(supervisor.console.SvcError, match="declares scope"):
        supervisor.diagnostic(entry)
    with pytest.raises(supervisor.console.SvcError, match="declares scope"):
        supervisor._macos_status(entry, "local.x")


@pytest.mark.parametrize(
    ("scope", "flag", "prefix"),
    (("system", "--system", ("sudo", "-n")), ("user", "--user", ())),
)
def test_systemd_backend_threads_scope_prefix_through_every_operation(
    monkeypatch: pytest.MonkeyPatch,
    scope: str,
    flag: str,
    prefix: tuple[str, ...],
) -> None:
    """All seven systemd operations use the prefix only for system scope."""
    unit = "redis.service"
    base = (*prefix, "systemctl", flag)
    answers: dict[tuple[str, ...], str] = {
        (*base, "is-enabled", unit): "enabled\n",
        (*base, "status", unit): "Active: active (running)\n",
        (*base, "show", "-p", "NRestarts", unit): "3\n",
        (*base, "show", "-p", "ExecMainStatus", unit): "1\n",
    }
    for verb in ("start", "stop", "restart"):
        answers[(*base, verb, unit)] = ""
    recorder = Recording(answers)
    monkeypatch.setattr(stream, "run", recorder)
    backend = supervisors.systemd(scope, unit, sudo_prefix=("sudo", "-n"))

    assert backend.enabled(unit) is True
    assert backend.live(unit) is True
    assert backend.generation(unit) == 3
    assert backend.last_exit(unit) == 1
    assert backend.start(unit) is True
    assert backend.stop(unit) is True
    assert backend.repair(unit) is True
    assert recorder.calls == [
        (*base, "is-enabled", unit),
        (*base, "status", unit),
        (*base, "show", "-p", "NRestarts", unit),
        (*base, "show", "-p", "ExecMainStatus", unit),
        (*base, "start", unit),
        (*base, "stop", unit),
        (*base, "restart", unit),
    ]
    if prefix:
        assert all(call[: len(prefix)] == prefix for call in recorder.calls)
    else:
        assert all(call[:1] == ("systemctl",) for call in recorder.calls)


def test_supervisor_probes_and_reload_stay_hidden_and_commands_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Read-only probes and the reload hide, a parsed dump stays out of the log, commands stream."""
    seen: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record each call and answer print as absent, everything else ok."""
        seen.append((tuple(argv), options))
        absent = tuple(argv)[-1].startswith("system/")
        if absent:
            return process.Completed(
                argv=tuple(argv), returncode=1, stdout="", stderr="not found"
            )
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(stream, "run", run)
    monkeypatch.setattr(context, "uid", lambda: 0)
    monkeypatch.setattr(supervisor.platform, "mac_ver", lambda: ("15.6", (), ""))
    supervisor.session_uid()
    supervisor.job_loaded("system/local.x", ("sudo", "-n"))
    supervisor.service_enabled("system", "local.x", ())
    supervisor.diagnostic(
        {"type": "macos-launchctl", "service": "local.x", "scope": "system"},
        ("sudo", "-n"),
    )
    supervisor.diagnostic(
        {"type": "nixos-systemctl", "service": "x.service", "scope": "system"},
        ("sudo", "-n"),
    )
    supervisor.systemd_state((), "is-active", "x.service")
    supervisor.systemd_show((), "x.service", "MainPID")
    supervisor.live_instances(
        {
            "type": "macos-launchctl",
            "service": "local.",
            "scope": "system",
            "prefixMatch": True,
        }
    )
    supervisor.live_instances(
        {
            "type": "nixos-systemctl",
            "service": "x.",
            "scope": "system",
            "prefixMatch": True,
        }
    )
    supervisor._launchctl_list_line(("launchctl", "list"), "local.x")
    assert len(seen) == 10
    for argv, options in seen:
        assert options["display"] is stream.Display.HIDDEN, argv
        assert options["label"] == "svc", argv
        expected = (
            stream.HiddenReason.PROTOCOL
            if argv == ("launchctl", "list")
            else stream.HiddenReason.BACKGROUND
        )
        assert options["reason"] is expected, argv
    assert sum(argv == ("launchctl", "list") for argv, _options in seen) == 2

    seen.clear()
    supervisor.service_enable("system/local.x", ("sudo", "-n"))
    supervisor.bootout_wait("system/local.x", ("sudo", "-n"))
    supervisor.bootstrap_plist(
        "system",
        "/Library/LaunchDaemons/local.x.plist",
        "system/local.x",
        ("sudo", "-n"),
    )
    supervisor.systemd_run((), "restart", "x.service")
    assert [argv for argv, _options in seen] == [
        ("sudo", "-n", "launchctl", "enable", "system/local.x"),
        ("sudo", "-n", "launchctl", "bootout", "system/local.x"),
        ("sudo", "-n", "launchctl", "print", "system/local.x"),
        ("sudo", "-n", "launchctl", "print", "system/local.x"),
        (
            "sudo",
            "-n",
            "launchctl",
            "bootstrap",
            "system",
            "/Library/LaunchDaemons/local.x.plist",
        ),
        ("systemctl", "restart", "x.service"),
    ]
    assert seen[0][1]["display"] is stream.Display.LIVE
    assert seen[1][1]["display"] is stream.Display.HIDDEN
    assert seen[1][1]["reason"] is stream.HiddenReason.BACKGROUND
    assert seen[2][1]["display"] is stream.Display.HIDDEN
    assert seen[3][1]["display"] is stream.Display.HIDDEN
    assert seen[4][1]["display"] is stream.Display.HIDDEN
    assert seen[4][1]["reason"] is stream.HiddenReason.BACKGROUND
    assert seen[5][1]["display"] is stream.Display.LIVE
    assert all(options["label"] == "svc" for _argv, options in seen)
