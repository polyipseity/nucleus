"""Tests for the gc dispatcher: subcommands, delegation, and exit codes."""

import os
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core import process
from nucleus.core.cli import Parsed, render_help
from nucleus_gc import (
    artifacts,
    caches,
    cli,
    console,
    context,
    graveyard,
    nixgc,
    options,
    steps,
)

"""Public API of this test module (empty)."""
__all__ = ()


def _invocation(*args: str) -> Invocation:
    """Return the invocation ``args`` after the ``gc`` command name."""
    return Invocation("gc", args, frozenset(), {})


def _recorder(recorded: list[tuple[str, ...]]):
    """Return a ``stream.run`` stand-in that records its argv."""

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Stand in for the real child and record the call."""
        recorded.append(argv)
        return process.Completed(argv=argv, returncode=0, stdout="", stderr="")

    return run


@pytest.mark.parametrize("token", ("-h", "--help"))
def test_help_prints_the_usage(capsys: pytest.CaptureFixture[str], token: str) -> None:
    """``--help`` prints the full usage block to stdout and exits 0."""
    assert cli.main(_invocation(token)) == 0
    assert capsys.readouterr().out == render_help(cli.COMMAND_SPEC)


def test_unsupported_argument_exits_one(capsys: pytest.CaptureFixture[str]) -> None:
    """An unknown token writes one F1 error and exits 1."""
    assert cli.main(_invocation("--bogus")) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("gc: error: unknown option '--bogus'\n")


def test_graveyard_reports_and_exits_zero(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The graveyard subcommand takes no positional arguments."""
    monkeypatch.setattr(graveyard, "report", lambda: console.say("reported"))
    assert cli.main(_invocation("graveyard", "ignored")) == 2
    assert "unexpected argument 'ignored'" in capsys.readouterr().err
    assert cli.main(_invocation("graveyard")) == 0
    assert capsys.readouterr().out == "GC: reported\n"


@pytest.mark.parametrize(
    ("arguments", "expected_command", "expected_values"),
    (
        (("logs",), ("gc",), {}),
        (("logs", "--scope", "system"), ("gc",), {"scope": "system"}),
        (("logs", "show", "harness"), ("show",), {"log-name": "harness"}),
    ),
)
def test_logs_delegation(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    arguments: tuple[str, ...],
    expected_command: tuple[str, ...],
    expected_values: dict[str, object],
) -> None:
    """The logs entry receives the parsed command shifted to its own root."""
    del repo
    seen: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def run(parsed: Parsed) -> int:
        """Record the shifted parser result and answer success."""
        seen.append((parsed.command, dict(parsed.values)))
        return 0

    monkeypatch.setattr(cli.logs_cli, "run", run)
    assert cli.main(_invocation(*arguments)) == 0
    assert seen == [(expected_command, expected_values)]


def test_logs_delegation_ignores_the_retired_bin_variable(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The retired ``NUCLEUS_LOGS_BIN`` override cannot redirect the delegation."""
    del repo
    monkeypatch.setenv("NUCLEUS_LOGS_BIN", "/stub/logs")
    seen: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        cli.logs_cli, "run", lambda parsed: seen.append(parsed.command) or 0
    )
    assert cli.main(_invocation("logs")) == 0
    assert seen == [("gc",)]
    assert "/stub/logs" not in str(seen)


@pytest.mark.parametrize(
    ("arguments", "expected_values"),
    (
        (("--list-logs",), {"list_logs": True}),
        (("--list-logs", "--scope", "system"), {"list_logs": True, "scope": "system"}),
    ),
)
def test_root_list_logs_delegates_the_parsed_values(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    arguments: tuple[str, ...],
    expected_values: dict[str, object],
) -> None:
    """The gc list-logs switch reaches the logs entry with parsed values only."""
    del repo
    seen: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def run(parsed: Parsed) -> int:
        """Record the logs parser result and answer success."""
        seen.append((parsed.command, dict(parsed.values)))
        return 0

    monkeypatch.setattr(cli.logs_cli, "run", run)
    assert cli.main(_invocation(*arguments)) == 0
    assert seen == [((), expected_values)]


def test_cleanup_nix_help_prints_usage(capsys: pytest.CaptureFixture[str]) -> None:
    """The cleanup-nix subcommand prints the usage and exits 0."""
    assert cli.main(_invocation("cleanup-nix", "--help")) == 0
    assert capsys.readouterr().out == render_help(
        cli.COMMAND_SPEC, command=("cleanup-nix",)
    )


def test_cleanup_nix_dry_run(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--dry-run`` reaches the artifact scan and the run still closes with done."""
    seen: list[tuple[Path, bool]] = []

    def scan(root: Path, *, dry_run: bool) -> None:
        """Record the scan and its mode without touching the tree."""
        seen.append((root, dry_run))

    monkeypatch.setattr(artifacts, "nix_build_symlinks", scan)
    assert cli.main(_invocation("cleanup-nix", "--dry-run")) == 0
    assert seen == [(repo, True)]
    assert capsys.readouterr().out == "GC: done\n"


def test_cleanup_nix_returns_the_failed_symlink_count(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed-symlink count reaches the caller without a done line."""

    def scan(root: Path, *, dry_run: bool) -> int:
        """Report three build symlinks that could not be removed."""
        assert root == repo
        assert dry_run is False
        return 3

    monkeypatch.setattr(artifacts, "nix_build_symlinks", scan)
    assert cli.main(_invocation("cleanup-nix")) == 3
    assert capsys.readouterr().out == ""


def test_sccache_subcommand_returns_the_unexpected_stop_status(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unexpected stop status reaches the caller without a done line."""
    monkeypatch.setenv("SCCACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(caches.shutil, "which", lambda _name: "/bin/sccache")
    stopped = process.Completed(
        ("sccache", "--stop-server"), 7, "", "permission denied\n"
    )
    monkeypatch.setattr(caches.stream, "run", lambda _argv, **_options: stopped)
    assert cli.main(_invocation("sccache")) == 7
    captured = capsys.readouterr()
    assert (
        "GC: error: sccache --stop-server exited 7, permission denied" in captured.err
    )
    assert "GC: done" not in captured.out


def test_cleanup_nix_rejects_an_unknown_argument(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unknown token is reported and the run stops with status 1."""
    assert cli.main(_invocation("cleanup-nix", "--bogus")) == 2
    assert capsys.readouterr().err.startswith("gc: error: unknown option '--bogus'\n")


def test_preferences_is_macos_only(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A non-Darwin host refuses the macOS-only subcommand."""
    monkeypatch.setattr(context, "is_darwin", lambda: False)
    assert cli.main(_invocation("preferences", "com.example")) == 1
    assert (
        capsys.readouterr().err == "GC: error: preferences subcommand is macOS-only\n"
    )


def test_preferences_forwards_the_domains(monkeypatch: pytest.MonkeyPatch) -> None:
    """The owner receives the domains and the store binary in its environment."""
    monkeypatch.setattr(context, "is_darwin", lambda: True)
    calls: list[str] = []
    monkeypatch.setattr(
        cli.purge_preferences, "run", lambda _argv: calls.append("purge") or 0
    )
    monkeypatch.setattr(cli.services_menu, "refresh", lambda: calls.append("refresh"))

    assert cli.main(_invocation("preferences", "com.example.one com.example.two")) == 0

    # WHY the refresh follows the purge: the caches hold the domains just cleared.
    assert calls == ["purge", "refresh"]
    assert os.environ["MANAGED_PREF_DOMAINS"] == "com.example.one com.example.two"
    assert os.environ["NIX_STORE_BIN"] == "nix"


def test_preferences_requires_domains(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Neither an argument nor the variable is a hard error, not an empty purge."""
    monkeypatch.setattr(context, "is_darwin", lambda: True)
    assert cli.main(_invocation("preferences")) == 1
    assert "MANAGED_PREF_DOMAINS is required" in capsys.readouterr().err


def test_unreported_error_writes_one_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A root resolution failure reaches the operator once."""

    def fail() -> Path:
        """Refuse the repository lookup so the caller must report it."""
        raise console.GcError("no checkout here")

    monkeypatch.setattr(context, "repository_root", fail)
    assert cli.main(_invocation("cleanup-nix", "--dry-run")) == 1
    assert capsys.readouterr().err == "GC: error: no checkout here\n"


def test_nonroot_gc_starts_one_session(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-root escalating command always starts one SudoSession."""
    profile = tmp_path / "system"
    profile.write_text("", encoding="utf-8")
    events: list[str] = []

    class _Session:
        """Record session lifecycle and expose one immutable prefix."""

        prefix = ("session", "-n")

        def __init__(self) -> None:
            """Record construction for the caller."""
            events.append("new")

        def start(self) -> _Session:
            """Record the one start and return the same session."""
            events.append("start")
            return self

        def stop(self) -> None:
            """Record the one stop."""
            events.append("stop")

    monkeypatch.setattr(context, "is_root", lambda: False)
    monkeypatch.setattr(context, "is_windows", lambda: False)
    monkeypatch.setattr(context, "is_darwin", lambda: True)
    monkeypatch.setattr(context, "SYSTEM_PROFILES", (profile,))
    monkeypatch.setattr(cli.sudo, "SudoSession", _Session)
    captured: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        cli,
        "_dispatch",
        lambda _parsed, _arguments, prefix: captured.append(tuple(prefix)) or 0,
    )
    assert cli.main(_invocation("nix-store")) == 0
    assert events == ["new", "start", "stop"]
    assert captured == [("session", "-n")]


@pytest.mark.parametrize(
    ("arguments", "interactive", "root", "darwin"),
    (
        (("--dry-run",), True, False, True),
        (("--no-system-gc", "--no-log-gc"), True, False, True),
        (("graveyard",), True, False, True),
        (("nix-store",), True, True, True),
        (("cleanup-nix",), True, False, True),
    ),
)
def test_non_escalating_invocation_never_constructs_a_session(
    monkeypatch: pytest.MonkeyPatch,
    arguments: tuple[str, ...],
    interactive: bool,
    root: bool,
    darwin: bool,
) -> None:
    """Dry runs, nonprivileged subcommands, and root skip the session."""
    monkeypatch.setattr(cli.sudo, "is_interactive", lambda: interactive)
    monkeypatch.setattr(context, "is_root", lambda: root)
    monkeypatch.setattr(context, "is_darwin", lambda: darwin)
    monkeypatch.setattr(
        cli.sudo,
        "SudoSession",
        lambda **_options: pytest.fail("this invocation must not construct a session"),
    )
    captured: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        cli,
        "_dispatch",
        lambda _parsed, _arguments, prefix: captured.append(tuple(prefix)) or 0,
    )
    assert cli.main(_invocation(*arguments)) == 0
    assert captured == [("sudo", "-n")]


def test_windows_with_a_sudo_binary_never_constructs_a_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A Windows PATH exposure of sudo cannot enter the POSIX session."""
    monkeypatch.setattr(cli.sudo, "is_interactive", lambda: True)
    monkeypatch.setattr(context, "is_root", lambda: False)
    monkeypatch.setattr(context, "is_windows", lambda: True)
    monkeypatch.setattr(context, "is_darwin", lambda: True)
    monkeypatch.setattr(context, "SYSTEM_PROFILES", (Path("unused"),))
    monkeypatch.setattr(
        cli.sudo,
        "SudoSession",
        lambda **_options: pytest.fail("Windows must not construct a POSIX session"),
    )
    captured: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        cli,
        "_dispatch",
        lambda _parsed, _arguments, prefix: captured.append(tuple(prefix)) or 0,
    )
    assert cli.main(_invocation("nix-store")) == 0
    assert captured == [("sudo", "-n")]


@pytest.mark.parametrize(
    ("darwin", "arguments"),
    ((False, ()), (True, ("--no-system-gc",))),
)
def test_absent_services_registry_skips_log_dir_lookup_without_prompting(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    darwin: bool,
    arguments: tuple[str, ...],
) -> None:
    """Without services.json the log gate returns before log dir resolution."""
    monkeypatch.setattr(cli.sudo, "is_interactive", lambda: True)
    monkeypatch.setattr(context, "is_root", lambda: False)
    monkeypatch.setattr(context, "is_windows", lambda: False)
    monkeypatch.setattr(context, "is_darwin", lambda: darwin)
    monkeypatch.setattr(context, "repository_root", lambda: tmp_path)
    monkeypatch.setattr(
        context,
        "log_dir",
        lambda _root: pytest.fail("log_dir must not resolve without a registry"),
    )
    monkeypatch.setattr(
        context,
        "system_log_dir",
        lambda _root: pytest.fail("system_log_dir must not resolve without a registry"),
    )
    monkeypatch.setattr(
        cli.sudo,
        "SudoSession",
        lambda **_options: pytest.fail("missing registry must not prompt"),
    )
    captured: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        cli,
        "_dispatch",
        lambda _parsed, _arguments, prefix: captured.append(tuple(prefix)) or 0,
    )
    assert cli.main(_invocation(*arguments)) == 0
    assert captured == [("sudo", "-n")]


def test_existing_services_registry_keeps_log_gc_escalation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An existing registry still prompts for an unwritable system log root."""
    registry = tmp_path / "src" / "nucleus_svc" / "services.json"
    registry.parent.mkdir(parents=True)
    registry.write_text("{}", encoding="utf-8")
    events: list[str] = []

    class _Session:
        """Record session lifecycle and expose one immutable prefix."""

        prefix = ("session", "-n")

        def __init__(self) -> None:
            """Record construction for the caller."""
            events.append("new")

        def start(self) -> _Session:
            """Record start and return this session."""
            events.append("start")
            return self

        def stop(self) -> None:
            """Record stop in the finally block."""
            events.append("stop")

    monkeypatch.setattr(cli.sudo, "is_interactive", lambda: True)
    monkeypatch.setattr(context, "is_root", lambda: False)
    monkeypatch.setattr(context, "is_windows", lambda: False)
    monkeypatch.setattr(context, "is_darwin", lambda: False)
    monkeypatch.setattr(context, "repository_root", lambda: tmp_path)
    monkeypatch.setattr(context, "log_dir", lambda _root: tmp_path / "logs" / "user")
    monkeypatch.setattr(
        context, "system_log_dir", lambda _root: tmp_path / "logs" / "system"
    )
    monkeypatch.setattr(cli.os, "access", lambda _path, _mode: False)
    monkeypatch.setattr(cli.sudo, "SudoSession", _Session)
    captured: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        cli,
        "_dispatch",
        lambda _parsed, _arguments, prefix: captured.append(tuple(prefix)) or 0,
    )
    assert cli.main(_invocation()) == 0
    assert events == ["new", "start", "stop"]
    assert captured == [("session", "-n")]


@pytest.mark.parametrize(
    ("arguments", "profile_exists", "expected_session"),
    (
        (("nix-store",), False, False),
        (("nix-store",), True, True),
        (("--no-log-gc",), False, False),
        (("--no-log-gc",), True, True),
    ),
)
def test_darwin_escalation_requires_an_existing_system_profile(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    arguments: tuple[str, ...],
    profile_exists: bool,
    expected_session: bool,
) -> None:
    """Darwin prompts for nix-store or system_gc only when a profile path exists."""
    profile = tmp_path / "system"
    if profile_exists:
        profile.write_text("", encoding="utf-8")
    events: list[str] = []

    class _Session:
        """Record session lifecycle and expose one immutable prefix."""

        prefix = ("session", "-n")

        def __init__(self) -> None:
            """Record construction for the caller."""
            events.append("new")

        def start(self) -> _Session:
            """Record start and return this session."""
            events.append("start")
            return self

        def stop(self) -> None:
            """Record stop in the finally block."""
            events.append("stop")

    monkeypatch.setattr(cli.sudo, "is_interactive", lambda: True)
    monkeypatch.setattr(context, "is_root", lambda: False)
    monkeypatch.setattr(context, "is_windows", lambda: False)
    monkeypatch.setattr(context, "is_darwin", lambda: True)
    monkeypatch.setattr(context, "SYSTEM_PROFILES", (profile,))
    monkeypatch.setattr(cli.sudo, "SudoSession", _Session)
    captured: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        cli,
        "_dispatch",
        lambda _parsed, _arguments, prefix: captured.append(tuple(prefix)) or 0,
    )
    assert cli.main(_invocation(*arguments)) == 0
    if expected_session:
        assert events == ["new", "start", "stop"]
        assert captured == [("session", "-n")]
    else:
        assert events == []
        assert captured == [("sudo", "-n")]


def test_user_only_pipeline_does_not_prompt_for_disabled_system_work(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A user-only pass disables system_gc before deciding whether to prompt."""
    monkeypatch.setenv("NUCLEUS_GC_USER_ONLY", "true")
    monkeypatch.setattr(cli.sudo, "is_interactive", lambda: True)
    monkeypatch.setattr(context, "is_root", lambda: False)
    monkeypatch.setattr(context, "is_darwin", lambda: True)
    monkeypatch.setattr(
        cli.sudo,
        "SudoSession",
        lambda **_options: pytest.fail("user-only GC must not construct a session"),
    )
    captured: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        cli,
        "_dispatch",
        lambda _parsed, _arguments, prefix: captured.append(tuple(prefix)) or 0,
    )
    assert cli.main(_invocation("--no-log-gc")) == 0
    assert captured == [("sudo", "-n")]


def test_missing_sudo_or_child_oserror_reports_without_a_traceback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An OSError from session start is one gc error line and stops the session."""
    profile = tmp_path / "system"
    profile.write_text("", encoding="utf-8")
    events: list[str] = []

    class _Session:
        """Fail start after recording construction and stop."""

        def __init__(self) -> None:
            """Record construction for the caller."""
            events.append("new")

        def start(self) -> object:
            """Record start and surface the process-start failure."""
            events.append("start")
            raise OSError("sudo: cannot execute")

        def stop(self) -> None:
            """Record that the finally block stopped the failed session."""
            events.append("stop")

    monkeypatch.setattr(cli.sudo, "is_interactive", lambda: True)
    monkeypatch.setattr(context, "is_root", lambda: False)
    monkeypatch.setattr(context, "is_windows", lambda: False)
    monkeypatch.setattr(context, "is_darwin", lambda: True)
    monkeypatch.setattr(context, "SYSTEM_PROFILES", (profile,))
    monkeypatch.setattr(cli.sudo, "SudoSession", _Session)
    assert cli.main(_invocation("nix-store")) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "GC: error: sudo: cannot execute\n"
    assert "Traceback" not in captured.err
    assert events == ["new", "start", "stop"]


def test_dispatch_oserror_reports_and_stops_the_started_session(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A missing child in dispatch returns 1 and stops the started session."""
    profile = tmp_path / "system"
    profile.write_text("", encoding="utf-8")
    events: list[str] = []

    class _Session:
        """Record lifecycle and provide the session prefix."""

        prefix = ("session", "-n")

        def __init__(self) -> None:
            """Record construction."""
            events.append("new")

        def start(self) -> _Session:
            """Record start."""
            events.append("start")
            return self

        def stop(self) -> None:
            """Record stop in the finally block."""
            events.append("stop")

    def fail(
        _parsed: Parsed, _arguments: tuple[str, ...], _prefix: tuple[str, ...]
    ) -> int:
        """Raise the missing-child OSError from dispatch."""
        raise FileNotFoundError("nix-env: not found")

    monkeypatch.setattr(cli.sudo, "is_interactive", lambda: True)
    monkeypatch.setattr(context, "is_root", lambda: False)
    monkeypatch.setattr(context, "is_windows", lambda: False)
    monkeypatch.setattr(context, "is_darwin", lambda: True)
    monkeypatch.setattr(context, "SYSTEM_PROFILES", (profile,))
    monkeypatch.setattr(cli.sudo, "SudoSession", _Session)
    monkeypatch.setattr(cli, "_dispatch", fail)
    assert cli.main(_invocation("nix-store")) == 1
    captured = capsys.readouterr()
    assert captured.err == "GC: error: nix-env: not found\n"
    assert "Traceback" not in captured.err
    assert events == ["new", "start", "stop"]


def test_session_stops_when_dispatch_raises_an_unhandled_exception(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Even an unhandled dispatch failure stops the session before unwinding."""
    profile = tmp_path / "system"
    profile.write_text("", encoding="utf-8")
    events: list[str] = []

    class _Session:
        """Record lifecycle and provide the session prefix."""

        prefix = ("session", "-n")

        def __init__(self) -> None:
            """Record construction."""
            events.append("new")

        def start(self) -> _Session:
            """Record start."""
            events.append("start")
            return self

        def stop(self) -> None:
            """Record stop in the finally block."""
            events.append("stop")

    def fail(
        _parsed: Parsed, _arguments: tuple[str, ...], _prefix: tuple[str, ...]
    ) -> int:
        """Raise a non-OSError dispatch failure."""
        raise RuntimeError("dispatch failed")

    monkeypatch.setattr(cli.sudo, "is_interactive", lambda: True)
    monkeypatch.setattr(context, "is_root", lambda: False)
    monkeypatch.setattr(context, "is_windows", lambda: False)
    monkeypatch.setattr(context, "is_darwin", lambda: True)
    monkeypatch.setattr(context, "SYSTEM_PROFILES", (profile,))
    monkeypatch.setattr(cli.sudo, "SudoSession", _Session)
    monkeypatch.setattr(cli, "_dispatch", fail)
    with pytest.raises(RuntimeError, match="dispatch failed"):
        cli.main(_invocation("nix-store"))
    assert events == ["new", "start", "stop"]


@pytest.mark.parametrize("root_scheduler", (False, True))
def test_home_manager_expiry_escalates_only_the_root_scheduler(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    root_scheduler: bool,
) -> None:
    """User Home Manager uses bare nix-env; a root scheduler uses the prefix target."""
    profile = tmp_path / "home-manager"
    profile.write_text("", encoding="utf-8")
    monkeypatch.setattr(steps, "_hm_profile", lambda _home, _username: profile)
    monkeypatch.setattr(context, "login_name", lambda: "me")
    monkeypatch.setattr(context, "target_home", lambda _username: tmp_path)
    monkeypatch.setattr(nixgc.shutil, "which", lambda _name: "/bin/nix-env")
    if root_scheduler:
        monkeypatch.setenv("NUCLEUS_USERNAME", "admin")
        monkeypatch.setenv("NIX_CONFIG", "min-free = 0")
    calls: list[tuple[str, ...]] = []

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Record each expiration invocation."""
        calls.append(tuple(argv))
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(nixgc.stream, "run", run)
    schedule = options.Schedule(
        hm_expiry="7d",
        hm_generations_keep="7",
        nix_expiry="7d",
        system_expiry="7d",
        system_generations_keep="7",
    )
    assert (
        steps._expire_home_manager(
            schedule,
            dry_run=False,
            root_scheduler=root_scheduler,
            sudo_prefix=("session", "-n"),
        )
        == 0
    )
    if root_scheduler:
        base = (
            "sudo",
            "-n",
            "-u",
            "admin",
            "-H",
            "env",
            "NIX_CONFIG=min-free = 0",
            "NUCLEUS_NONINTERACTIVE=1",
            "/bin/nix-env",
            "-p",
            str(profile),
            "--delete-generations",
        )
    else:
        base = (
            "/bin/nix-env",
            "-p",
            str(profile),
            "--delete-generations",
        )
    assert calls == [(*base, "7d"), (*base, "+7")]
    if not root_scheduler:
        assert all("sudo" not in call and "session" not in call for call in calls)


def test_gc_context_uses_the_central_sudo_policy() -> None:
    """The local privilege wrapper is gone; callers use nucleus.core.sudo."""
    assert not hasattr(context, "SUDO_PREFIX")
    assert not hasattr(context, "Privilege")
    assert not hasattr(context, "DEFAULT_PRIVILEGE")


def test_noninteractive_gc_never_prompts_and_reports_missing_ticket(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Strict GC verifies the cached ticket hidden and fails with a clear error."""
    profile = tmp_path / "system"
    profile.write_text("", encoding="utf-8")
    monkeypatch.setenv("NUCLEUS_NONINTERACTIVE", "1")
    monkeypatch.setattr(cli.sudo, "controlling_terminal_available", lambda: True)
    monkeypatch.setattr(context, "is_root", lambda: False)
    monkeypatch.setattr(context, "is_windows", lambda: False)
    monkeypatch.setattr(context, "is_darwin", lambda: True)
    monkeypatch.setattr(context, "SYSTEM_PROFILES", (profile,))
    calls: list[tuple[str, ...]] = []

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Record the hidden verification and refuse it as missing a ticket."""
        calls.append(tuple(argv))
        return process.Completed(
            argv=tuple(argv),
            returncode=1,
            stdout="",
            stderr="a password is required",
        )

    monkeypatch.setattr(cli.sudo.stream, "run", run)
    assert cli.main(_invocation("nix-store")) == 1
    assert calls == [("sudo", "-n", "-v")]
    error = capsys.readouterr().err
    assert "noninteractive mode requires a cached sudo ticket" in error
    assert "sudo -v" not in error


def test_interactive_session_auth_failure_reports_the_detail(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failed interactive sudo -v reports command, status, and stderr once."""
    profile = tmp_path / "system"
    profile.write_text("", encoding="utf-8")

    class _Session:
        """Fail start with the real core failure detail."""

        def __init__(self) -> None:
            """Construct without touching the host because start fails before use."""

        def start(self) -> _Session:
            """Raise the populated authentication failure detail."""
            raise cli.sudo.SudoAuthError(
                "sudo -v failed with status 1: a password is required"
            )

        def stop(self) -> None:
            """No-op after a failed start."""

    monkeypatch.setattr(cli.sudo, "is_interactive", lambda: True)
    monkeypatch.setattr(context, "is_root", lambda: False)
    monkeypatch.setattr(context, "is_windows", lambda: False)
    monkeypatch.setattr(context, "is_darwin", lambda: True)
    monkeypatch.setattr(context, "SYSTEM_PROFILES", (profile,))
    monkeypatch.setattr(cli.sudo, "SudoSession", _Session)
    assert cli.main(_invocation("nix-store")) == 1
    assert (
        capsys.readouterr().err
        == "GC: error: sudo -v failed with status 1: a password is required\n"
    )


def test_pipeline_prints_step_names_and_an_elapsed_done_line(
    repo: Path,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The pipeline lists each step in roster order and closes with elapsed done."""
    monkeypatch.setattr(context, "is_root", lambda: False)
    monkeypatch.setattr(context, "system_profile", lambda: None)
    monkeypatch.setattr(steps, "_hm_profile", lambda _home, _username: None)
    monkeypatch.setattr(context, "is_windows", lambda: False)
    monkeypatch.setattr(caches, "journald_available", lambda: False)
    monkeypatch.setattr(artifacts, "vm_artifacts", lambda _root, *, dry_run, data: 0)
    assert cli.main(_invocation("--dry-run")) == 0
    lines = capsys.readouterr().out.splitlines()
    positions = []
    for step in steps.GC_STEPS:
        name = step.identity.name
        positions.append(
            next(
                index
                for index, line in enumerate(lines)
                if line.startswith((f"{name}: ", f"✓ {name} done in "))
            )
        )
    assert positions == sorted(positions)
    assert lines[-1].startswith("GC: done in ")
