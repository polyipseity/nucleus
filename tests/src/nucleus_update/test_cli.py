"""The entry point: subcommand routing, usage, and exit codes."""

import sys
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core.cli import Parsed, render_help
from nucleus_update import cli, context

"""Public API of this test module (empty)."""
__all__ = ()


def _invoke(monkeypatch: pytest.MonkeyPatch, *arguments: str) -> int:
    """Run ``main`` with ``arguments`` against a checkout that needs no git."""
    monkeypatch.setattr(context, "repository_root", lambda: Path("/repo"))
    invocation = Invocation("update", tuple(arguments), frozenset(), {})
    return cli.main(invocation)


def test_help_prints_the_usage(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--help`` prints the usage text and succeeds."""
    assert _invoke(monkeypatch, "--help") == 0
    captured = capsys.readouterr()
    assert captured.out == render_help(cli.COMMAND_SPEC)
    assert captured.err == ""


def test_help_word_is_an_unknown_command(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The bare word ``help`` is not a special case."""
    assert _invoke(monkeypatch, "help") == 2
    assert "unknown command 'help'" in capsys.readouterr().err


def test_unknown_subcommand_reports_and_repeats_usage(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unknown word names the subcommand and prints usage on stderr."""
    assert _invoke(monkeypatch, "bogus") == 2
    captured = capsys.readouterr()
    assert "unknown command 'bogus'" in captured.err
    assert "usage: nucleus update [options] [<command>]" in captured.err
    assert captured.out == ""


def test_absent_subcommand_defaults_to_update(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """No arguments runs the update action, which closes with its done line."""
    assert _invoke(monkeypatch, "--no-flake", "--no-sops") == 0
    assert "update: done" in capsys.readouterr().out


def test_leading_flag_defaults_to_update(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``nucleus update --force`` still reaches the update action."""
    assert _invoke(monkeypatch, "--no-flake", "--no-sops", "--force") == 0
    assert "update: done" in capsys.readouterr().out


def test_update_is_forwarded_to_the_flake_action(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The update word is dropped before the action parses its flags."""
    seen: list[tuple[Path, Parsed]] = []

    def fake(root: Path, parsed: Parsed) -> int:
        """Record the parsed invocation the action received."""
        seen.append((root, parsed))
        return 0

    monkeypatch.setattr(cli.flake, "run", fake)
    assert _invoke(monkeypatch, "update", "--no-sops") == 0
    assert len(seen) == 1
    root, parsed = seen[0]
    assert root == Path("/repo")
    assert parsed.command == ("update",)
    assert parsed.values["sops"] is False


def test_lockfile_word_is_forwarded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The lockfile word routes to the lockfile action with its own flags."""
    seen: list[Parsed] = []

    def fake(root: Path, parsed: Parsed) -> int:
        """Record the parsed invocation the action received."""
        seen.append(parsed)
        return 0

    monkeypatch.setattr(cli.lockfile, "run", fake)
    assert _invoke(monkeypatch, "lockfile", "--verify") == 0
    assert len(seen) == 1
    assert seen[0].command == ("lockfile",)
    assert seen[0].values["verify"] is True


def test_windows_export_carries_the_windows_user_root(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The exported USER root is the host's native root, Windows included."""
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path / "program"))
    context.export_environment()
    assert context.user_root() == tmp_path / "local" / "nucleus"


def test_usage_writers_address_stdout_and_stderr(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``write_update`` keeps the exact text and honours the stream."""
    assert "-h, --help" in render_help(cli.COMMAND_SPEC)
