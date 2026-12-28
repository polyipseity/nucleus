"""Tests for the bootstrap flag parser, the elevation guard, and dispatch."""

import sys
import threading
import time
from pathlib import Path
from typing import override

import pytest

from nucleus import Invocation
from nucleus.core import cli as core_cli
from nucleus.core import process, stream, sudo
from nucleus.core.platform_ import Host
from nucleus_bootstrap import cli, handoff
from nucleus_bootstrap.console import BootstrapError
from nucleus_bootstrap.options import Options

"""Public API of this test module (empty)."""
__all__ = ()


def _invocation(*args: str) -> Invocation:
    """Return the invocation ``args`` after the ``bootstrap`` command name."""
    return Invocation("bootstrap", args, frozenset(), {})


def _parsed(*args: str):
    """Return the parsed shared command for ``args``."""
    return core_cli.parse(cli.COMMAND_SPEC, args)


def test_usage_text_matches_the_shared_resource() -> None:
    """The usage snapshot and the shared renderer agree byte for byte."""
    resource = Path(cli.__file__).with_name("usage.txt")
    assert resource.read_text(encoding="utf-8") == core_cli.render_help(
        cli.COMMAND_SPEC
    )


def test_deps_usage_text_matches_the_shared_resource() -> None:
    """The deps usage snapshot equals the renderer's nested help."""
    resource = Path(cli.__file__).with_name("deps-usage.txt")
    assert resource.read_text(encoding="utf-8") == core_cli.render_help(
        cli.COMMAND_SPEC, command=("deps",)
    )


def test_apply_help_prints_the_apply_help_without_handoff(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``bootstrap apply --help`` prints the bootstrap apply help without handoff."""
    calls: list[str] = []

    monkeypatch.setattr(cli, "current_host", lambda: Host.LINUX)
    monkeypatch.setattr(cli, "_refuse_elevated", lambda options: None)
    monkeypatch.setattr(cli, "_repository_root", lambda: Path("/repo"))
    monkeypatch.setattr(cli.versions, "load", lambda directory, platform: object())
    monkeypatch.setattr(
        cli.posix, "run", lambda root, options, pinned: calls.append("posix") or 7
    )
    assert cli.main(_invocation("apply", "--help")) == 0
    assert calls == []
    assert "usage: nucleus bootstrap apply" in capsys.readouterr().out


def test_help_prints_the_shared_usage(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--help`` prints the shared usage text byte for byte and exits 0."""
    assert cli.main(_invocation("--help")) == 0
    assert capsys.readouterr().out == core_cli.render_help(cli.COMMAND_SPEC)


def test_deps_help_prints_the_nested_usage(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``deps --help`` prints the shared nested help."""
    assert cli.main(_invocation("deps", "--help")) == 0
    assert capsys.readouterr().out == core_cli.render_help(
        cli.COMMAND_SPEC, command=("deps",)
    )


def test_defaults_are_the_documented_values() -> None:
    """A bare bootstrap adopts the documented defaults."""
    options = cli._options(_parsed())
    assert options == Options()
    assert options.verbose is False


def test_verbose_parses_bare_after_deps_and_before_apply() -> None:
    """The boolean --verbose is accepted in every bootstrap-owned position."""
    for args in (
        ("--verbose",),
        ("deps", "--verbose"),
        ("--verbose", "deps"),
        ("--verbose", "apply", "--user", "guest"),
    ):
        options = cli._options(_parsed(*args))
        assert options.verbose is True
    assert cli._options(
        _parsed("--verbose", "apply", "--user", "guest")
    ).apply_arguments == (
        "--user",
        "guest",
    )


@pytest.mark.parametrize("args", (("--verbose=deps",), ("deps", "--verbose=deps")))
def test_verbose_with_a_value_is_invalid_for_bootstrap(
    args: tuple[str, ...], capsys: pytest.CaptureFixture[str]
) -> None:
    """Bootstrap --verbose takes no value, so a stage token is a usage error."""
    assert cli.main(_invocation(*args)) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "--verbose takes no value" in captured.err


def test_verbose_after_apply_belongs_to_apply() -> None:
    """--verbose after the apply token remains unchanged apply arguments."""
    options = cli._options(_parsed("apply", "--verbose"))
    assert options.verbose is False
    assert options.apply_arguments == ("--verbose",)


def test_shared_flags_are_parsed_before_or_after_deps() -> None:
    """The bootstrap-owned flags set their fields in either position."""
    for args in (
        ("--with-check-deps", "--force-admin"),
        ("deps", "--with-check-deps", "--force-admin"),
    ):
        options = cli._options(_parsed(*args))
        assert options.with_check_deps is True
        assert options.force_admin is True
        assert options.apply_arguments is None


def test_powershell_aliases_are_rejected(capsys: pytest.CaptureFixture[str]) -> None:
    """Old PowerShell spellings are undeclared flags and exit 2."""
    for args in (("-ForceAdmin",), ("-WithCheckDeps",), ("-Help",)):
        assert cli.main(_invocation(*args)) == 2
    err = capsys.readouterr().err
    assert "unknown option" in err


def test_apply_with_no_arguments_is_parsed() -> None:
    """A bare ``apply`` token means apply with no forwarded arguments."""
    options = cli._options(_parsed("apply"))
    assert options.apply_arguments == ()


def test_apply_forwards_arguments_unchanged() -> None:
    """Every token after ``apply`` is forwarded unchanged."""
    options = cli._options(_parsed("apply", "--verbose=preflight", "--user", "guest"))
    assert options.apply_arguments == ("--verbose=preflight", "--user", "guest")


def test_apply_preserves_spaces_and_option_looking_tokens() -> None:
    """Arguments after ``apply`` keep spaces and option-looking values."""
    options = cli._options(
        _parsed("--with-check-deps", "apply", "--message", "two words", "--")
    )
    assert options.with_check_deps is True
    assert options.apply_arguments == ("--message", "two words", "--")


def test_apply_flags_are_not_bootstrap_flags() -> None:
    """Tokens after ``apply`` never set a bootstrap flag even when they share a name."""
    options = cli._options(_parsed("apply", "--with-check-deps", "--force-admin"))
    assert options.with_check_deps is False
    assert options.force_admin is False
    assert options.apply_arguments == ("--with-check-deps", "--force-admin")


def test_environment_switches_are_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    """Removed bootstrap environment switches no longer affect parsing."""
    monkeypatch.setenv("NUCLEUS_BOOTSTRAP_CHECK_DEPS", "true")
    monkeypatch.setenv("NUCLEUS_BOOTSTRAP_FORCE_ADMIN", "true")
    monkeypatch.setenv("force_admin", "true")
    monkeypatch.setenv("NUCLEUS_VERBOSE", "true")
    assert cli._options(_parsed()) == Options()


@pytest.mark.parametrize(
    "args",
    (
        ("--apply",),
        ("--non-interactive",),
        ("--no-apply",),
        ("--ai-sync",),
        ("--no-ai-sync",),
        ("--replica-sync",),
        ("--no-replica-sync",),
        ("--target-user",),
        ("--target-user=guest",),
        ("--",),
        ("-Apply",),
        ("-NoApply",),
        ("-AISync",),
        ("-NoAISync",),
        ("-ReplicaSync",),
        ("-NoReplicaSync",),
        ("-TargetUser",),
    ),
)
def test_removed_flags_are_rejected(
    args: tuple[str, ...], capsys: pytest.CaptureFixture[str]
) -> None:
    """Removed bootstrap flags and spellings are usage errors with exit 2."""
    assert cli.main(_invocation(*args)) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "bootstrap: error:" in captured.err
    assert "usage: nucleus bootstrap" in captured.err


def test_usage_snapshots_declare_verbose() -> None:
    """Both bootstrap usage snapshots list the boolean --verbose option."""
    for name in ("usage.txt", "deps-usage.txt"):
        text = Path(cli.__file__).with_name(name).read_text(encoding="utf-8")
        assert "--verbose" in text
        assert "Stream child output while bootstrapping (concise by default)." in text


def test_docs_describe_bootstrap_verbose_and_no_log() -> None:
    """README and output-handling reference document concise bootstrap and no log."""
    root = Path(__file__).resolve().parents[3]
    readme = (root / "README.md").read_text(encoding="utf-8")
    handling = (
        root / ".agents/skills/nucleus-policy/references/output-handling.md"
    ).read_text(encoding="utf-8")
    assert "`nucleus bootstrap` converges" in readme
    assert "`--verbose`" in readme
    assert "no run log" in readme
    assert "`--verbose` streams child output while bootstrapping." in readme
    assert "`--verbose` appears before `apply`" in readme
    assert "before `apply`" in handling
    assert "before the command token" not in handling
    assert (
        "`nucleus bootstrap` has one internal stage, `deps`, and no run log."
        in handling
    )
    assert "run again with --verbose for full output" in handling
    assert "`nucleus.core.sudo.SudoSession` is the one privilege session" in handling
    assert "`noninteractive mode requires a cached sudo ticket`" in handling
    assert "Provisioned shell integration is the namespace exception" in handling
    assert "`.agents/skills/nucleus-policy/references/privilege-policy.md`" in readme
    assert (
        "`.agents/skills/nucleus-platform/references/shell-execution-policy.md`"
        in readme
    )
    assert "`--non-interactive`" in readme


def test_unknown_argument_reports_then_prints_usage(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unknown flag writes one error line and the usage line to stderr."""
    assert cli.main(_invocation("--nope")) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("bootstrap: error: unknown option '--nope'\n")
    assert captured.err.endswith("usage: nucleus bootstrap [options] [<command>]\n")


def test_elevated_posix_caller_is_refused(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Running as root writes one error line and ends with status 1."""
    monkeypatch.setattr(cli, "current_host", lambda: Host.LINUX)
    monkeypatch.setattr(cli.os, "geteuid", lambda: 0, raising=False)
    with pytest.raises(BootstrapError) as raised:
        cli._refuse_elevated(Options())
    assert raised.value.code == 1
    assert capsys.readouterr().err == (
        "bootstrap: error: this command must not be run as root. Run as a regular "
        "user (sudo is used internally when needed).\n"
    )


def test_force_admin_stands_the_guard_down(monkeypatch: pytest.MonkeyPatch) -> None:
    """``--force-admin`` bypasses the refusal, as its help says."""
    monkeypatch.setattr(cli, "current_host", lambda: Host.LINUX)
    monkeypatch.setattr(cli.os, "geteuid", lambda: 0, raising=False)
    cli._refuse_elevated(Options(force_admin=True))


def test_elevated_windows_caller_is_refused(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The Windows guard names Administrator and elevation via the shared probe."""
    monkeypatch.setattr(cli, "current_host", lambda: Host.WINDOWS)
    monkeypatch.setattr(cli.privilege, "is_administrator", lambda: True)
    with pytest.raises(BootstrapError):
        cli._refuse_elevated(Options())
    assert "must not be run as Administrator" in capsys.readouterr().err


def test_windows_guard_uses_the_central_administrator_probe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The bootstrap guard reads ``nucleus_windows.privilege`` rather than ctypes."""
    monkeypatch.setattr(cli, "current_host", lambda: Host.WINDOWS)
    probe = getattr(cli, "_windows_admin", None)
    assert probe is None
    monkeypatch.setattr(cli.privilege, "is_administrator", lambda: False)
    cli._refuse_elevated(Options())


@pytest.mark.parametrize(
    ("host", "target"),
    ((Host.MACOS, "posix"), (Host.LINUX, "posix"), (Host.WINDOWS, "windows")),
)
def test_dispatch_reaches_the_platform_flow(
    host: Host,
    target: str,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each host dispatches to its flow and returns that flow's status."""
    calls: list[str] = []
    loads: list[tuple[object, str]] = []
    monkeypatch.setattr(cli, "_refuse_elevated", lambda options: None)
    monkeypatch.setattr(cli, "_repository_root", lambda: tmp_path)
    monkeypatch.setattr(
        cli.versions,
        "load",
        lambda directory, platform: loads.append((directory, platform)) or object(),
    )
    monkeypatch.setattr(cli, "current_host", lambda: host)

    def fake_posix(
        root: Path, options: Options, pinned: object, session: object
    ) -> int:
        """Record the POSIX dispatch and its explicit session."""
        del root, options, pinned
        assert isinstance(session, sudo.SudoSession)
        calls.append("posix")
        return 0

    monkeypatch.setattr(cli.posix, "run", fake_posix)
    monkeypatch.setattr(
        cli.windows, "run", lambda root, options, pinned: calls.append("windows") or 0
    )
    assert cli.main(_invocation()) == 0
    assert calls == [target]
    assert loads == [(tmp_path / "scripts", target)]


def test_posix_dispatch_owns_and_stops_one_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The POSIX dispatch constructs one session and stops it after the flow."""
    events: list[str] = []
    sessions: list[sudo.SudoSession] = []

    class _Session(sudo.SudoSession):
        """Record construction and stop around the POSIX flow."""

        def __init__(self) -> None:
            """Construct the shared session with the default policy."""
            super().__init__(interval=3600)
            events.append("new")
            sessions.append(self)

        @override
        def stop(self) -> None:
            """Record the stop the dispatch owes the session."""
            events.append("stop")
            super().stop()

    def fake_posix(
        root: Path, options: Options, pinned: object, session: sudo.SudoSession
    ) -> int:
        """Record the handed session and return a status."""
        del root, options, pinned, session
        events.append("run")
        return 3

    monkeypatch.setattr(cli, "current_host", lambda: Host.LINUX)
    monkeypatch.setattr(cli, "_refuse_elevated", lambda options: None)
    monkeypatch.setattr(cli, "_repository_root", lambda: tmp_path)
    monkeypatch.setattr(cli.versions, "load", lambda directory, platform: object())
    monkeypatch.setattr(cli.sudo, "SudoSession", _Session)
    monkeypatch.setattr(cli.posix, "run", fake_posix)
    assert cli.main(_invocation()) == 3
    assert events == ["new", "run", "stop"]
    assert len(sessions) == 1


def test_handoff_runs_the_checkout_apply_launcher(
    tmp_path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The handoff forwards apply args through the checkout launcher."""
    runs: list[dict[str, object]] = []

    def fake_run(command, **options):
        """Record the launcher invocation instead of running it."""
        runs.append(
            {
                "command": tuple(command),
                "shown_argv": tuple(options.get("shown_argv", ())),
                "cwd": options.get("cwd"),
                "env": options.get("env"),
                "display": options.get("display"),
                "label": options.get("label"),
                "stdio": options.get("stdio"),
                "check": options.get("check"),
            }
        )
        return process.Completed(argv=(), returncode=7, stdout="", stderr="")

    monkeypatch.setattr(handoff.stream, "run", fake_run)
    monkeypatch.setenv("NUCLEUS_KEEP_ME", "kept")

    status = handoff.run(tmp_path, ("--no-ai-sync", "--target-user", "guest"))

    assert status == 7
    env = runs[0]["env"]
    assert isinstance(env, dict)
    assert runs == [
        {
            "command": (
                sys.executable,
                str(tmp_path / "scripts" / "apply.py"),
                "--no-ai-sync",
                "--target-user",
                "guest",
            ),
            "shown_argv": (
                "scripts/apply.py",
                "--no-ai-sync",
                "--target-user",
                "guest",
            ),
            "cwd": tmp_path,
            "env": env,
            "display": stream.Display.LIVE,
            "label": "bootstrap",
            "stdio": stream.Stdio.INHERIT,
            "check": False,
        }
    ]
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_handoff_preserves_empty_apply_arguments(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An empty apply argument tuple forwards no extra arguments."""
    runs: list[tuple[str, ...]] = []

    def fake_run(command, **_options):
        """Record the launcher invocation instead of running it."""
        runs.append(tuple(command))
        return process.Completed(argv=(), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(handoff.stream, "run", fake_run)
    assert handoff.run(tmp_path, ()) == 0
    assert runs == [
        (sys.executable, str(tmp_path / "scripts" / "apply.py")),
    ]


def test_bootstrap_handoff_announces_and_streams(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The apply handoff announces before spawn and streams the child's exit."""
    ready = tmp_path / "ready"
    gate = tmp_path / "gate"
    script = (
        "import pathlib, sys, time\n"
        'print("handoff-marker", flush=True)\n'
        f"pathlib.Path({str(ready)!r}).touch()\n"
        f"while not pathlib.Path({str(gate)!r}).exists():\n"
        "    time.sleep(0.02)\n"
        'print("handoff-error", file=sys.stderr, flush=True)\n'
        "raise SystemExit(7)\n"
    )
    observed: list[tuple[tuple[str, ...], dict[str, object]]] = []
    real_run = stream.run

    def fake_run(command, **options):
        """Record the handoff options and run a real child through the pipe."""
        observed.append((tuple(command), dict(options)))
        return real_run(
            (sys.executable, "-c", script),
            display=options["display"],
            label=options["label"],
            shown_argv=options.get("shown_argv"),
            cwd=options.get("cwd"),
            env=options.get("env"),
            check=False,
        )

    monkeypatch.setattr(handoff.stream, "run", fake_run)
    monkeypatch.setenv("NUCLEUS_TEST_SECRET", "must-not-appear")
    result: list[int] = []

    def hand_off() -> None:
        """Run the real handoff and record its status."""
        result.append(handoff.run(tmp_path, ()))

    thread = threading.Thread(target=hand_off)
    thread.start()
    output = ""
    error = ""
    deadline = time.monotonic() + 5
    try:
        while time.monotonic() < deadline:
            captured = capsys.readouterr()
            output += captured.out
            error += captured.err
            if ready.exists() and "handoff-marker" in output:
                break
            time.sleep(0.02)
        assert thread.is_alive()
        assert ready.exists()
        assert "handoff-marker" in output
        assert "bootstrap: running" in error
        assert "scripts/apply.py" in error
        gate.write_text("release", encoding="utf-8")
    finally:
        if thread.is_alive():
            gate.write_text("release", encoding="utf-8")
        thread.join(timeout=5)
    captured = capsys.readouterr()
    output += captured.out
    error += captured.err
    assert not thread.is_alive()
    assert result == [7]
    assert "bootstrap: handoff-marker" in output
    assert "bootstrap: handoff-error" in error
    assert observed
    assert all(options["display"] is stream.Display.LIVE for _, options in observed)
    assert all(options["label"] == "bootstrap" for _, options in observed)
    assert all(options["stdio"] is stream.Stdio.INHERIT for _, options in observed)
    assert "must-not-appear" not in output
    assert "must-not-appear" not in error
