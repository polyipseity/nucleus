"""Tests for the bootstrap flag parser, the elevation guard, and dispatch."""

import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core.platform_ import Host
from nucleus_bootstrap import cli, handoff
from nucleus_bootstrap.console import BootstrapError
from nucleus_bootstrap.options import Options

"""Public API of this test module (empty)."""
__all__ = ()


def _invocation(*args: str) -> Invocation:
    """Return the invocation ``args`` after the ``bootstrap`` command name."""
    return Invocation("bootstrap", args, frozenset(), {})


def test_usage_text_matches_the_shared_resource() -> None:
    """The usage constant and the package resource are the same bytes."""
    resource = Path(cli.__file__).with_name("usage.txt")
    assert cli._USAGE == resource.read_text(encoding="utf-8")
    assert cli._USAGE == (
        "usage: nucleus bootstrap [-h|--help] [--with-check-deps] [--force-admin] [apply [<apply-args>...]]\n"
        "  Installs Nix (if absent) and the Nix-managed bootstrap dependencies. Pass --with-check-deps to add the check-only dependencies, or append 'apply' to also run the apply flow.\n"
    )


@pytest.mark.parametrize(
    ("args", "host"),
    (
        (("apply", "--help"), Host.MACOS),
        (("apply", "-h"), Host.LINUX),
        (("apply", "--help"), Host.WINDOWS),
        (("apply", "-h"), Host.WINDOWS),
        (("apply", "status", "--help"), Host.MACOS),
        (("apply", "health-check", "-h"), Host.MACOS),
    ),
)
def test_apply_help_hands_off_before_dependency_convergence(
    args: tuple[str, ...],
    host: Host,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Apply help reaches the child without probing bootstrap dependencies."""
    calls: list[tuple[Path, tuple[str, ...]]] = []

    class _Handoff:
        """Stand-in for the checkout apply handoff module."""

        @staticmethod
        def run(root: Path, arguments: Sequence[str]) -> int:
            """Record the handoff call and return a sentinel status."""
            calls.append((root, tuple(arguments)))
            return 7

    monkeypatch.setattr(cli, "current_host", lambda: host)
    monkeypatch.setattr(cli, "handoff", _Handoff)
    monkeypatch.setattr(cli, "_repository_root", lambda: Path("/repo"))
    monkeypatch.setattr(
        cli, "_refuse_elevated", lambda arguments: pytest.fail("elevation refusal")
    )
    monkeypatch.setattr(cli.posix, "run", lambda *a, **k: pytest.fail("posix run"))
    monkeypatch.setattr(cli.windows, "run", lambda *a, **k: pytest.fail("windows run"))
    assert cli.main(_invocation(*args)) == 7
    assert calls == [(Path("/repo"), args[1:])]


@pytest.mark.parametrize(
    "args",
    (
        ("apply", "status", "--help"),
        ("apply", "health-check", "-h"),
    ),
)
def test_windows_apply_help_accepts_only_the_canonical_forms(
    args: tuple[str, ...],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Windows forwards the POSIX apply subcommand help instead of handling it."""
    seen: list[tuple[str, ...] | None] = []

    monkeypatch.setattr(cli, "current_host", lambda: Host.WINDOWS)
    monkeypatch.setattr(cli, "_refuse_elevated", lambda arguments: None)
    monkeypatch.setattr(cli, "_repository_root", lambda: Path("/repo"))
    monkeypatch.setattr(cli.versions, "load", lambda directory, platform: object())
    monkeypatch.setattr(cli.handoff, "run", lambda *a, **k: pytest.fail("handoff run"))
    monkeypatch.setattr(cli.posix, "run", lambda *a, **k: pytest.fail("posix run"))
    monkeypatch.setattr(
        cli.windows,
        "run",
        lambda root, options, pinned: seen.append(options.apply_arguments) or 0,
    )

    assert cli.main(_invocation(*args)) == 0
    assert seen == [args[1:]]


def test_help_prints_the_usage(capsys: pytest.CaptureFixture[str]) -> None:
    """``--help`` prints the usage text byte for byte and exits 0."""
    assert cli.main(_invocation("--help")) == 0
    assert capsys.readouterr().out == cli._USAGE


def test_defaults_are_the_documented_values() -> None:
    """A bare bootstrap adopts the documented defaults."""
    options = cli._parse(())
    assert options == Options()


def test_shared_flags_are_parsed() -> None:
    """The bootstrap-owned flags set their fields."""
    options = cli._parse(("--with-check-deps", "--force-admin"))
    assert options.with_check_deps is True
    assert options.force_admin is True
    assert options.apply_arguments is None


def test_powershell_shared_aliases_are_accepted() -> None:
    """The Windows shim forwards its shared spellings unchanged."""
    options = cli._parse(("-ForceAdmin", "-WithCheckDeps", "-Help"))
    assert options.force_admin is True
    assert options.with_check_deps is True
    assert options.help is True


def test_apply_with_no_arguments_is_parsed() -> None:
    """A bare ``apply`` token means apply with no forwarded arguments."""
    options = cli._parse(("apply",))
    assert options.apply_arguments == ()


def test_apply_forwards_arguments_unchanged() -> None:
    """Every token after ``apply`` is forwarded unchanged."""
    options = cli._parse(("apply", "--no-ai-sync", "--target-user", "guest"))
    assert options.apply_arguments == ("--no-ai-sync", "--target-user", "guest")


def test_apply_preserves_spaces_and_option_looking_tokens() -> None:
    """Arguments after ``apply`` keep spaces and option-looking values."""
    options = cli._parse(
        ("--with-check-deps", "apply", "--message", "two words", "--no-ai-sync", "--")
    )
    assert options.with_check_deps is True
    assert options.apply_arguments == ("--message", "two words", "--no-ai-sync", "--")


def test_apply_help_is_forwarded_to_the_child() -> None:
    """``apply --help`` is captured for the child, not handled as bootstrap help."""
    options = cli._parse(("apply", "--help"))
    assert options.help is False
    assert options.apply_arguments == ("--help",)


def test_environment_defaults_are_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """The surviving environment defaults reach the parse."""
    monkeypatch.setenv("NUCLEUS_BOOTSTRAP_CHECK_DEPS", "true")
    options = cli._parse(())
    assert options.with_check_deps is True


def test_force_admin_environment_stands_the_guard_down(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The lowercase ``force_admin`` environment variable still bypasses the guard."""
    monkeypatch.setattr(cli, "current_host", lambda: Host.LINUX)
    # WHY raising=False: ``os.geteuid`` exists only on POSIX, and the guard the
    # test drives is the one a POSIX host runs.
    monkeypatch.setattr(cli.os, "geteuid", lambda: 0, raising=False)
    monkeypatch.setenv("force_admin", "true")
    cli._refuse_elevated(())


def test_removed_environment_variables_are_ignored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Removed bootstrap environment variables no longer affect parsing."""
    monkeypatch.setenv("NUCLEUS_APPLY", "true")
    monkeypatch.setenv("NUCLEUS_AI_SYNC", "false")
    monkeypatch.setenv("NUCLEUS_REPLICA_SYNC", "true")
    monkeypatch.setenv("NUCLEUS_TARGET_USER", "guest")
    options = cli._parse(())
    assert options == Options()


@pytest.mark.parametrize(
    "args",
    (
        ("--apply",),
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
    """Removed bootstrap flags and spellings are hard errors."""
    with pytest.raises(BootstrapError) as raised:
        cli._parse(args)
    assert raised.value.code == 2
    assert raised.value.reported is True
    captured = capsys.readouterr()
    assert captured.out == ""
    assert f"unsupported argument '{args[0]}'" in captured.err
    assert "usage: nucleus bootstrap" in captured.err


def test_unknown_argument_reports_then_prints_usage(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unsupported flag writes one error line and the usage text to stderr."""
    with pytest.raises(BootstrapError):
        cli._parse(("--nope",))
    captured = capsys.readouterr()
    assert captured.out == ""
    assert (
        captured.err == f"bootstrap: error: unsupported argument '--nope'\n{cli._USAGE}"
    )


def test_elevated_posix_caller_is_refused(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Running as root writes one error line and ends with status 1."""
    monkeypatch.setattr(cli, "current_host", lambda: Host.LINUX)
    # WHY raising=False: ``os.geteuid`` exists only on POSIX, and the guard the
    # test drives is the one a POSIX host runs.
    monkeypatch.setattr(cli.os, "geteuid", lambda: 0, raising=False)
    with pytest.raises(BootstrapError) as raised:
        cli._refuse_elevated(())
    assert raised.value.code == 1
    assert capsys.readouterr().err == (
        "bootstrap: error: this command must not be run as root. Run as a regular "
        "user (sudo is used internally when needed).\n"
    )


def test_force_admin_stands_the_guard_down(monkeypatch: pytest.MonkeyPatch) -> None:
    """``--force-admin`` bypasses the refusal, as its help says."""
    monkeypatch.setattr(cli, "current_host", lambda: Host.LINUX)
    # WHY raising=False: see ``test_elevated_posix_caller_is_refused``.
    monkeypatch.setattr(cli.os, "geteuid", lambda: 0, raising=False)
    cli._refuse_elevated(("--force-admin",))


def test_elevated_windows_caller_is_refused(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The Windows guard names Administrator and elevation."""
    monkeypatch.setattr(cli, "current_host", lambda: Host.WINDOWS)
    monkeypatch.setattr(cli, "_windows_admin", lambda: True)
    with pytest.raises(BootstrapError):
        cli._refuse_elevated(())
    assert "must not be run as Administrator" in capsys.readouterr().err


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
    monkeypatch.setattr(cli, "_refuse_elevated", lambda arguments: None)
    monkeypatch.setattr(cli, "_repository_root", lambda: tmp_path)
    monkeypatch.setattr(
        cli.versions,
        "load",
        lambda directory, platform: loads.append((directory, platform)) or object(),
    )
    monkeypatch.setattr(cli, "current_host", lambda: host)
    monkeypatch.setattr(
        cli.posix, "run", lambda root, options, pinned: calls.append("posix") or 0
    )
    monkeypatch.setattr(
        cli.windows, "run", lambda root, options, pinned: calls.append("windows") or 0
    )
    assert cli.main(_invocation()) == 0
    assert calls == [target]
    assert loads == [(tmp_path / "scripts", target)]


def test_handoff_runs_the_checkout_apply_launcher(
    tmp_path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The handoff forwards apply args through the checkout launcher."""
    runs: list[dict[str, object]] = []

    def fake_run(command, cwd=None, env=None, check=False, shell=False):
        """Record the launcher invocation instead of running it."""
        runs.append(
            {
                "command": tuple(command),
                "cwd": cwd,
                "env": env,
                "check": check,
                "shell": shell,
            }
        )
        return type("Completed", (), {"returncode": 7})()

    monkeypatch.setattr(handoff.subprocess, "run", fake_run)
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
            "cwd": tmp_path,
            "env": env,
            "check": False,
            "shell": False,
        }
    ]
    assert env["NUCLEUS_KEEP_ME"] == "kept"
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_handoff_preserves_empty_apply_arguments(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An empty apply argument tuple forwards no extra arguments."""
    runs: list[tuple[str, ...]] = []

    def fake_run(command, cwd=None, env=None, check=False, shell=False):
        """Record the launcher invocation instead of running it."""
        runs.append(tuple(command))
        return type("Completed", (), {"returncode": 0})()

    monkeypatch.setattr(handoff.subprocess, "run", fake_run)
    assert handoff.run(tmp_path, ()) == 0
    assert runs == [
        (sys.executable, str(tmp_path / "scripts" / "apply.py")),
    ]
