"""Behaviour of ``daemons``: the argv each vendor binary receives."""

from collections.abc import Sequence

import pytest

from nucleus import Invocation
from nucleus.core import cli as core_cli
from nucleus.core import stream
from nucleus.core.cli import Parsed
from nucleus_svc import cli, daemons, watchdog_cli

"""Public API of this test module (empty)."""
__all__ = ()


def _parsed(verb: str, *arguments: str) -> Parsed:
    """Parse one daemon route through the production ``nucleus svc`` grammar."""
    return core_cli.parse(
        cli.COMMAND_SPEC, ("daemon", verb, *arguments), allow_hidden=True
    )


class _Completed:
    """A finished vendor process."""

    returncode = 0

    def __init__(self, returncode: int = 0) -> None:
        """Keep the scripted exit status."""
        self.returncode = returncode


def _record(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    """Capture the argv and report success."""
    seen: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        daemons.stream, "run", lambda argv, **_k: seen.append(argv) or _Completed()
    )
    return seen


def test_caddy_keeps_its_state_under_the_service_root(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """The CA and the autosaved config belong to the service, not the operator."""
    monkeypatch.setattr(daemons.context, "user_root", lambda: tmp_path)
    monkeypatch.delenv("CADDYFILE_PATH", raising=False)
    seen = _record(monkeypatch)

    assert daemons.caddy(_parsed("caddy", "/etc/caddy/Caddyfile")) == 0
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

    assert daemons.caddy(_parsed("caddy", "/arg/Caddyfile")) == 0
    assert seen[0][3] == "/env/Caddyfile"


def test_jellyfin_creates_every_directory_it_hands_over(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """The media server does not create them itself."""
    state = tmp_path / "state"
    logs = tmp_path / "logs"
    seen = _record(monkeypatch)

    assert (
        daemons.jellyfin(_parsed("jellyfin", str(state), str(logs), "/bin/jellyfin"))
        == 0
    )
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

    assert daemons.replica_sync(_parsed("replica-sync")) == 2
    assert "NUCLEUS_REPLICA_ID" in capsys.readouterr().err


def test_an_unknown_verb_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    """The list is the contract."""
    assert cli.main(Invocation("svc", ("daemon", "nope"), frozenset(), {})) == 2
    error = capsys.readouterr().err
    assert "unknown command 'nope'" in error
    assert "usage: nucleus svc daemon [options] <command>" in error


def test_watchdog_forwards_its_arguments_and_returns_the_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The hidden watchdog route hands its parsed options to the watchdog entry."""
    seen: list[Parsed] = []

    def watchdog_run(parsed: Parsed, **_kwargs: object) -> int:
        """Record the parsed options and return a distinct status."""
        seen.append(parsed)
        return 4

    monkeypatch.setattr(watchdog_cli, "run", watchdog_run)
    assert daemons.run(_parsed("watchdog", "--scope", "system")) == 4
    assert len(seen) == 1
    assert seen[0].command == ("daemon", "watchdog")
    assert seen[0].values == {"scope": "system"}


def test_a_missing_binary_is_reported_not_raised(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A unit whose binary vanished should log and exit, not traceback."""

    def run(_argv: tuple[str, ...], **_k: object) -> object:
        """Simulate a missing executable."""
        raise FileNotFoundError("caddy")

    monkeypatch.setattr(daemons.stream, "run", run)
    monkeypatch.setattr(daemons.context, "user_root", lambda: daemons.Path())
    monkeypatch.setattr(daemons.Path, "mkdir", lambda _self, **_k: None)

    assert daemons.caddy(_parsed("caddy", "/x")) == 1
    assert "could not be started" in capsys.readouterr().err


def _exec_recorder(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    """Capture each argv the daemon asks to replace itself with."""
    seen: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        daemons, "_replace", lambda argv, _label: seen.append(argv) or 0
    )
    return seen


def test_camilladsp_defaults_name_the_state_and_log_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """No flags means the managed state path and the per-daemon log.

    WHY both home variables: the default state file hangs off ``Path.home()``,
    which POSIX expands from ``HOME`` and ``ntpath`` from ``USERPROFILE``.
    """
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.delenv("WS_PORT", raising=False)
    monkeypatch.setattr(daemons.shutil, "which", lambda _name: "/bin/camilladsp")
    monkeypatch.setattr(daemons.context, "log_dir", lambda: tmp_path / "logs")
    seen = _exec_recorder(monkeypatch)

    assert daemons.camilladsp_run(_parsed("camilladsp-run")) == 0

    state = home / ".local/state/camilladsp/statefile.yml"
    log = tmp_path / "logs" / "camilladsp" / "camilladsp.log"
    assert state.parent.is_dir()
    assert log.parent.is_dir()
    assert seen == [
        (
            "camilladsp",
            "-p",
            "1234",
            "--statefile",
            str(state),
            "-w",
            "--no_config",
            "-o",
            str(log),
        )
    ]


def test_camilladsp_flags_override_the_port_state_and_log(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """The unit passes the port, and the two path flags replace the defaults."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.setattr(daemons.shutil, "which", lambda _name: "/bin/camilladsp")
    seen = _exec_recorder(monkeypatch)

    assert (
        daemons.camilladsp_run(
            _parsed(
                "camilladsp-run",
                "--port",
                "4321",
                "--statefile",
                str(tmp_path / "s.yml"),
                "--logfile",
                str(tmp_path / "l.log"),
            )
        )
        == 0
    )

    assert seen[0][2] == "4321"
    assert seen[0][4] == str(tmp_path / "s.yml")
    assert seen[0][-1] == str(tmp_path / "l.log")


def test_camilladsp_rejects_an_unknown_argument(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path
) -> None:
    """An unknown flag is a shared usage error and exits 2."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr(daemons.shutil, "which", lambda _name: "/bin/camilladsp")

    assert (
        cli.main(
            Invocation("svc", ("daemon", "camilladsp-run", "--bogus"), frozenset(), {})
        )
        == 2
    )
    assert "unknown option '--bogus'" in capsys.readouterr().err


def test_camilladsp_reports_a_missing_binary(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path
) -> None:
    """A unit whose camilladsp vanished must log, not traceback."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr(daemons.context, "log_dir", lambda: tmp_path / "logs")
    monkeypatch.setattr(daemons.shutil, "which", lambda _name: None)

    assert daemons.camilladsp_run(_parsed("camilladsp-run")) == 1
    assert "not found in PATH" in capsys.readouterr().err


def test_litellm_exports_a_keyfile_and_execs_the_gateway(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """The key file's value reaches the variable named by the pair."""
    keyfile = tmp_path / "key"
    keyfile.write_text("secret\n", encoding="utf-8")
    monkeypatch.delenv("LITELLM_CONFIG", raising=False)
    monkeypatch.delenv("LITELLM_EVAL_TIMEOUT", raising=False)
    monkeypatch.delenv("LITELLM_LOG_CONFIG", raising=False)
    monkeypatch.delenv("LITELLM_REDIS_POLL_TICKS", raising=False)
    for name in (
        "LITELLM_POSTGRES_HOST",
        "LITELLM_POSTGRES_PORT",
        "LITELLM_POSTGRES_DATABASE",
        "LITELLM_POSTGRES_USER",
        "POSTGRES_PASSWORD",
    ):
        monkeypatch.delenv(name, raising=False)
    seen = _exec_recorder(monkeypatch)

    assert (
        daemons.litellm_daemon(
            _parsed(
                "litellm-daemon",
                str(tmp_path / "config.yml"),
                "0",
                f"{keyfile}:TEST_TOKEN",
            )
        )
        == 0
    )

    assert daemons.os.environ["TEST_TOKEN"] == "secret"
    assert seen == [
        (
            "litellm",
            "--config",
            str(tmp_path / "config.yml"),
            "--port",
            "4000",
            "--host",
            "127.0.0.1",
            "--drop_params",
        )
    ]


def test_litellm_appends_the_log_config_only_when_set(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """The macOS path contains a space and must stay one argument."""
    log_config = tmp_path / "dir with space" / "logging config.py"
    log_config.parent.mkdir()
    log_config.write_text("", encoding="utf-8")
    monkeypatch.setenv("LITELLM_LOG_CONFIG", str(log_config))
    monkeypatch.delenv("LITELLM_CONFIG", raising=False)
    monkeypatch.delenv("LITELLM_EVAL_TIMEOUT", raising=False)
    seen = _exec_recorder(monkeypatch)

    assert (
        daemons.litellm_daemon(
            _parsed("litellm-daemon", str(tmp_path / "config.yml"), "0")
        )
        == 0
    )

    assert seen[0][-2:] == ("--log_config", str(log_config))


def test_litellm_missing_log_config_is_a_hard_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path
) -> None:
    """A config that did not converge must not be silently dropped."""
    absent = tmp_path / "absent-logging-config.py"
    monkeypatch.setenv("LITELLM_LOG_CONFIG", str(absent))
    monkeypatch.setenv("LITELLM_LOG_CONFIG_WAIT_SECONDS", "0")
    monkeypatch.delenv("LITELLM_CONFIG", raising=False)
    monkeypatch.delenv("LITELLM_EVAL_TIMEOUT", raising=False)
    seen = _exec_recorder(monkeypatch)

    assert (
        daemons.litellm_daemon(
            _parsed("litellm-daemon", str(tmp_path / "config.yml"), "0")
        )
        == 1
    )
    assert seen == []
    error = capsys.readouterr().err
    assert "does not exist after" in error
    assert str(absent) in error


def test_litellm_waits_for_a_missing_keyfile_for_every_tick(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path
) -> None:
    """A poll count is the number of five-second waits before giving up."""
    sleeps: list[float] = []
    monkeypatch.setattr(daemons.time, "sleep", sleeps.append)

    assert daemons._wait_for_keyfile(str(tmp_path / "missing"), 2) is None
    assert sleeps == [5, 5]
    assert "continuing without it" in capsys.readouterr().err


def test_litellm_builds_database_url_only_when_every_part_is_present(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A password from the keyfile loop completes the static connection parts."""
    for name, value in (
        ("LITELLM_POSTGRES_HOST", "127.0.0.1"),
        ("LITELLM_POSTGRES_PORT", "5432"),
        ("LITELLM_POSTGRES_DATABASE", "litellm"),
        ("LITELLM_POSTGRES_USER", "litellm"),
        ("POSTGRES_PASSWORD", "pw"),
    ):
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("DATABASE_URL", raising=False)

    daemons._database_url()

    assert (
        daemons.os.environ["DATABASE_URL"]
        == "postgresql://litellm:pw@127.0.0.1:5432/litellm"
    )


def test_litellm_redis_poll_warns_after_its_ticks(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unreachable Redis is a warning, and litellm still starts."""
    sleeps: list[float] = []
    monkeypatch.setenv("LITELLM_REDIS_POLL_TICKS", "1")
    monkeypatch.setattr(daemons, "_redis_reachable", lambda _host, _port: False)
    monkeypatch.setattr(daemons.time, "sleep", sleeps.append)

    assert daemons._wait_for_redis() is True
    assert sleeps == [5]
    assert "not reachable" in capsys.readouterr().err


def test_rclone_clean_skips_the_unmount_when_not_mounted(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """An unmounted path still gets its directory recreated."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(daemons, "_posix_tools", lambda: True)
    monkeypatch.setattr(daemons, "_mounted", lambda _point: False)
    monkeypatch.setattr(
        daemons.stream,
        "run",
        lambda argv, **_k: calls.append(argv) or _Completed(),
    )
    mount_point = tmp_path / "clouds" / "iCloud"

    assert daemons.rclone_mount(_parsed("rclone-mount", "clean", str(mount_point))) == 0

    assert calls == [("rmdir", str(mount_point))]
    assert mount_point.is_dir()


def test_rclone_clean_force_unmounts_and_polls(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """A stale entry is unmounted, and the poll waits for the table to clear."""
    answers = iter((True, True, False))
    calls: list[tuple[str, ...]] = []
    sleeps: list[float] = []
    monkeypatch.setattr(daemons, "_posix_tools", lambda: True)
    monkeypatch.setattr(daemons, "_mounted", lambda _point: next(answers))
    monkeypatch.setenv("NUCLEUS_TEST_POLL_INTERVAL", "1")
    monkeypatch.setattr(
        daemons.stream,
        "run",
        lambda argv, **_k: calls.append(argv) or _Completed(),
    )
    monkeypatch.setattr(daemons.time, "sleep", sleeps.append)

    assert (
        daemons.rclone_mount(_parsed("rclone-mount", "clean", str(tmp_path / "mnt")))
        == 0
    )

    assert ("umount", "-f", str(tmp_path / "mnt")) in calls
    assert sleeps == [1.0]


def test_rclone_mount_cleans_then_forwards_every_argument(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """The rclone argv is the remote, the mount point, then the flags verbatim."""
    cleaned: list[str] = []
    executed: list[tuple[tuple[str, ...], object]] = []
    monkeypatch.setattr(daemons, "_windows", lambda: False)
    monkeypatch.setattr(daemons, "_posix_tools", lambda: True)
    monkeypatch.setattr(daemons, "_clean_mount_point", cleaned.append)
    monkeypatch.setattr(
        daemons,
        "_exec_with_log",
        lambda argv, log: executed.append((argv, log)) or 0,
    )
    log = tmp_path / "logs" / "mount.log"

    assert (
        daemons.rclone_mount(
            _parsed(
                "rclone-mount",
                "mount",
                "inst",
                str(log),
                str(tmp_path / "mnt"),
                "remote:",
                "--read-only",
            )
        )
        == 0
    )

    assert cleaned == [str(tmp_path / "mnt")]
    assert executed == [
        (("rclone", "mount", "remote:", str(tmp_path / "mnt"), "--read-only"), log)
    ]
    assert log.parent.is_dir()


def test_rclone_windows_mount_retries_after_each_exit(
    monkeypatch: pytest.MonkeyPatch, tmp_path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The task, not a service manager, owns revival on Windows."""
    exit_codes = iter((7, 9))

    class _Stop(Exception):
        """Ends the otherwise infinite loop after the second attempt."""

    def stop(_seconds: float) -> None:
        """Record the retry delay and stop the loop."""
        raise _Stop

    monkeypatch.setattr(daemons, "_stream", lambda _argv, _log: next(exit_codes))
    monkeypatch.setattr(daemons.time, "sleep", stop)
    log = tmp_path / "logs" / "mount.log"

    with pytest.raises(_Stop):
        daemons._windows_mount("inst", log, ("remote:", str(tmp_path / "mnt")))

    output = capsys.readouterr().out
    assert "exited with status 7" in output
    assert log.is_file()


def test_stream_uses_the_live_logging_runner(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """The stream hands rclone to the live engine with the log and status."""
    options_seen: list[dict[str, object]] = []
    log = tmp_path / "mount.log"

    def run(_argv: Sequence[str], **options: object) -> _Completed:
        """Record the stream options and answer a failed exit."""
        options_seen.append(options)
        return _Completed(7)

    monkeypatch.setattr(daemons.stream, "run", run)
    assert daemons._stream(("rclone", "mount", "remote:", "/mnt"), log) == 7
    assert options_seen[0]["display"] is stream.Display.LIVE
    assert options_seen[0]["label"] == daemons._RCLONE
    assert options_seen[0]["merge"] is True
    assert options_seen[0]["log"] == log
    assert options_seen[0]["check"] is False


def test_a_keyfile_path_with_a_colon_still_names_its_variable(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """The pair splits at the last colon, so a drive letter is part of the path.

    WHY: on Windows the keyfile starts with ``C:``, and a split at the first
    colon read the drive letter as the file and the rest as the variable name, so
    the variable was never exported.
    """
    keyfile = tmp_path / "key:one"
    keyfile.write_text("secret\n", encoding="utf-8")
    monkeypatch.delenv("LITELLM_CONFIG", raising=False)
    monkeypatch.delenv("LITELLM_EVAL_TIMEOUT", raising=False)
    monkeypatch.delenv("LITELLM_LOG_CONFIG", raising=False)
    monkeypatch.delenv("LITELLM_REDIS_POLL_TICKS", raising=False)
    monkeypatch.delenv("TEST_TOKEN", raising=False)
    _exec_recorder(monkeypatch)

    assert (
        daemons.litellm_daemon(
            _parsed(
                "litellm-daemon",
                str(tmp_path / "config.yml"),
                "0",
                f"{keyfile}:TEST_TOKEN",
            )
        )
        == 0
    )

    assert daemons.os.environ["TEST_TOKEN"] == "secret"


def test_missing_daemon_verb_is_a_usage_error(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A pre-command option path into daemon without a verb exits two with usage."""
    invocation = Invocation(
        "svc",
        ("daemon",),
        frozenset({"json"}),
        {},
        prefix=(("json", True),),
    )
    assert cli.main(invocation) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "svc: error: missing action (" in captured.err
    assert "usage: nucleus svc daemon " in captured.err


def test_health_missing_verb_is_a_usage_error(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A pre-command option path into health without a verb exits two with usage."""
    invocation = Invocation(
        "svc",
        ("health",),
        frozenset({"json"}),
        {},
        prefix=(("json", True),),
    )
    assert cli.main(invocation) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "svc: error: missing action (" in captured.err
    assert "usage: nucleus svc health " in captured.err
