"""Tests for the gc dispatcher: subcommands, delegation, and exit codes."""

import os
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core import process
from nucleus.core.cli import Parsed, render_help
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
    assert capsys.readouterr().out == "gc: reported\n"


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
    assert capsys.readouterr().out == "gc: done\n"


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
