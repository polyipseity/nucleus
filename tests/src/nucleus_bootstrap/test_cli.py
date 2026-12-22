"""Tests for the bootstrap flag parser, the elevation guard, and dispatch."""

import pytest

from nucleus import Invocation
from nucleus.core.platform_ import Host
from nucleus_bootstrap import cli
from nucleus_bootstrap.console import BootstrapError
from nucleus_bootstrap.options import Options

"""Public API of this test module (empty)."""
__all__ = ()


def _invocation(*args: str) -> Invocation:
    """Return the invocation ``args`` after the ``bootstrap`` command name."""
    return Invocation("bootstrap", args, frozenset(), {})


def test_help_prints_the_usage(capsys: pytest.CaptureFixture[str]) -> None:
    """``--help`` prints the usage text byte for byte and exits 0."""
    assert cli.main(_invocation("--help")) == 0
    assert capsys.readouterr().out == cli._USAGE


@pytest.mark.parametrize(
    ("token", "attribute", "expected"),
    (
        ("--apply", "apply", True),
        ("--no-apply", "apply", False),
        ("--ai-sync", "ai_sync", True),
        ("--no-ai-sync", "ai_sync", False),
        ("--replica-sync", "replica_sync", True),
        ("--no-replica-sync", "replica_sync", False),
        ("--with-check-deps", "with_check_deps", True),
        ("--force-admin", "force_admin", True),
    ),
)
def test_boolean_flags_set_their_field(
    token: str, attribute: str, expected: bool
) -> None:
    """Each boolean flag writes its own field."""
    assert getattr(cli._parse((token,)), attribute) is expected


def test_powershell_spellings_are_accepted() -> None:
    """The Windows shim forwards its own spellings unchanged."""
    options = cli._parse(("-ForceAdmin", "-WithCheckDeps", "-NoAISync"))
    assert options.force_admin is True
    assert options.with_check_deps is True
    assert options.ai_sync is False


def test_defaults_are_the_documented_values() -> None:
    """A bare bootstrap adopts the documented defaults."""
    options = cli._parse(())
    assert options == Options()


def test_environment_defaults_are_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The four environment defaults reach the parse."""
    monkeypatch.setenv("NUCLEUS_APPLY", "true")
    monkeypatch.setenv("NUCLEUS_AI_SYNC", "false")
    monkeypatch.setenv("NUCLEUS_REPLICA_SYNC", "true")
    monkeypatch.setenv("NUCLEUS_TARGET_USER", "guest")
    monkeypatch.setenv("NUCLEUS_BOOTSTRAP_CHECK_DEPS", "true")
    options = cli._parse(())
    assert options.apply is True
    assert options.ai_sync is False
    assert options.replica_sync is True
    assert options.target_user == "guest"
    assert options.with_check_deps is True


@pytest.mark.parametrize("token", ("--target-user", "--target-user="))
def test_target_user_accepts_both_spellings(token: str) -> None:
    """The separated and ``=`` forms carry the same value."""
    args = (token, "guest") if token == "--target-user" else (f"{token}guest",)
    assert cli._parse(args).target_user == "guest"


@pytest.mark.parametrize(
    "args",
    (("--target-user",), ("--target-user", ""), ("--target-user=",)),
)
def test_target_user_refuses_an_empty_value(
    args: tuple[str, ...], capsys: pytest.CaptureFixture[str]
) -> None:
    """An absent or empty target user is a hard error."""
    with pytest.raises(BootstrapError) as raised:
        cli._parse(args)
    assert raised.value.code == 1
    assert raised.value.reported is True
    assert capsys.readouterr().err == (
        "bootstrap: error: --target-user requires a non-empty value\n"
    )


def test_passthrough_keeps_each_argument_intact() -> None:
    """An apply argument holding a space stays one argument."""
    options = cli._parse(("--", "--no-health-check", "two words"))
    assert options.passthrough == ("--no-health-check", "two words")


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
        "bootstrap: error: this script must not be run as root. Run as a regular "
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
