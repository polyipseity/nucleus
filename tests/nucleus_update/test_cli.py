"""The entry point: subcommand routing, usage, and exit codes."""

from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core.platform_ import Host
from nucleus_update import cli, context, usage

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
    """``--help`` prints the shell's usage text and succeeds."""
    assert _invoke(monkeypatch, "--help") == 0
    captured = capsys.readouterr()
    assert "update|lockfile [options]" in captured.out
    assert captured.err == ""


def test_help_word_prints_the_usage(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``help`` is accepted as the first word."""
    assert _invoke(monkeypatch, "help") == 0
    assert "lockfile  Query each available tool" in capsys.readouterr().out


def test_unknown_subcommand_reports_and_repeats_usage(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unknown word names the subcommand and prints usage on stderr."""
    assert _invoke(monkeypatch, "bogus") == 1
    captured = capsys.readouterr()
    assert "unsupported subcommand 'bogus'" in captured.err
    assert "update|lockfile [options]" in captured.err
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
    seen: list[tuple[str, ...]] = []

    def fake(root: Path, arguments: tuple[str, ...]) -> int:
        """Record the arguments the action received."""
        seen.append(arguments)
        return 0

    monkeypatch.setattr(cli.flake, "run", fake)
    assert _invoke(monkeypatch, "update", "--no-sops") == 0
    assert seen == [("--no-sops",)]


def test_lockfile_word_is_forwarded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The lockfile word routes to the lockfile action with its own flags."""
    seen: list[tuple[str, ...]] = []

    def fake(root: Path, arguments: tuple[str, ...]) -> int:
        """Record the arguments the action received."""
        seen.append(arguments)
        return 0

    monkeypatch.setattr(cli.lockfile, "run", fake)
    assert _invoke(monkeypatch, "lockfile", "--verify") == 0
    assert seen == [("--verify",)]


def test_windows_is_refused(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The POSIX command refuses to guess what a Windows host should do."""
    monkeypatch.setattr(cli, "current_host", lambda: Host.WINDOWS)
    assert _invoke(monkeypatch) == 1
    assert "use update.ps1 on Windows" in capsys.readouterr().err


def test_usage_writers_address_stdout_and_stderr(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``write_update`` keeps the exact text and honours the stream."""
    usage.write_update()
    assert "  -h|--help                 Show usage." in capsys.readouterr().out
    usage.write_update(stderr=True)
    assert "  -h|--help                 Show usage." in capsys.readouterr().err
