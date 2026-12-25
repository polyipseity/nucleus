"""Tests for the gc dispatcher: subcommands, delegation, and exit codes."""

import os
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core import process
from nucleus.core.command import command_argv
from nucleus_gc import artifacts, cli, console, context, graveyard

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
    assert capsys.readouterr().out == cli._USAGE
    assert cli._USAGE.startswith(
        "usage: nucleus gc [options] | --list-logs [--scope <user|system>]\n"
    )


def test_unsupported_argument_exits_one(capsys: pytest.CaptureFixture[str]) -> None:
    """An unknown token writes one F1 error and exits 1."""
    assert cli.main(_invocation("--bogus")) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "gc: error: unsupported argument '--bogus'\n"


def test_graveyard_reports_and_exits_zero(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The graveyard subcommand reports and removes nothing."""
    monkeypatch.setattr(graveyard, "report", lambda: console.say("reported"))
    assert cli.main(_invocation("graveyard", "ignored")) == 0
    assert capsys.readouterr().out == "gc: reported\n"


@pytest.mark.parametrize(
    ("arguments", "expected"),
    (
        (("--list-logs",), ("--list-logs",)),
        (("--list-logs", "--scope", "user"), ("--list-logs", "--scope", "user")),
        (("logs",), ("gc",)),
        (("logs", "--scope", "system"), ("gc", "--scope", "system")),
        (("logs", "show", "harness"), ("show", "harness")),
    ),
)
def test_logs_delegation(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    arguments: tuple[str, ...],
    expected: tuple[str, ...],
) -> None:
    """The logs entry point receives the command and its forwarded arguments."""
    recorded: list[tuple[str, ...]] = []
    monkeypatch.setattr(cli.stream, "run", _recorder(recorded))
    assert cli.main(_invocation(*arguments)) == 0
    assert recorded == [command_argv(repo / "src", "logs", *expected)]


def test_logs_delegation_ignores_the_retired_bin_variable(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The retired ``NUCLEUS_LOGS_BIN`` override cannot redirect the delegation."""
    monkeypatch.setenv("NUCLEUS_LOGS_BIN", "/stub/logs")
    recorded: list[tuple[str, ...]] = []
    monkeypatch.setattr(cli.stream, "run", _recorder(recorded))
    assert cli.main(_invocation("logs")) == 0
    assert recorded == [command_argv(repo / "src", "logs", "gc")]
    assert "/stub/logs" not in recorded[0]


def test_cleanup_nix_help_prints_usage(capsys: pytest.CaptureFixture[str]) -> None:
    """The cleanup-nix subcommand prints the usage and exits 0."""
    assert cli.main(_invocation("cleanup-nix", "--help")) == 0
    assert capsys.readouterr().out == cli._USAGE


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
    assert capsys.readouterr().out == "gc: done\n"


def test_cleanup_nix_rejects_an_unknown_argument(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unknown token is reported and the run stops with status 1."""
    assert cli.main(_invocation("cleanup-nix", "--bogus")) == 1
    assert capsys.readouterr().err == "gc: error: unsupported argument '--bogus'\n"


def test_preferences_is_macos_only(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A non-Darwin host refuses the macOS-only subcommand."""
    monkeypatch.setattr(context, "is_darwin", lambda: False)
    assert cli.main(_invocation("preferences", "com.example")) == 1
    assert (
        capsys.readouterr().err == "gc: error: preferences subcommand is macOS-only\n"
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
    assert capsys.readouterr().err == "gc: error: no checkout here\n"
