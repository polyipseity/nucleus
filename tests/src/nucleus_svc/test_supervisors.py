"""The POSIX supervisor backends, exercised against a recorded manager."""

import pytest

from nucleus.core import process, stream
from nucleus_svc import supervisors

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
        {"type": "nixos-systemctl", "service": "redis.service"},
        sudo_prefix=(),
    )

    assert backend.kind == "systemd"
    assert backend.generation("redis.service") == 7


def test_systemd_treats_masked_as_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """A masked unit reads as switched off."""
    answers: dict[tuple[str, ...], str] = {
        ("systemctl", "--user", "is-enabled", "redis.service"): "masked\n",
    }
    monkeypatch.setattr(stream, "run", Recording(answers))
    backend = supervisors.adapter(
        {"type": "nixos-systemctl", "service": "redis.service"},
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
