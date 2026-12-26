"""Tests for the dispatcher: usage, unknown words, and the exit-code boundary."""

from collections.abc import Callable

import pytest

from nucleus import Invocation
from nucleus.core import repo
from nucleus.core.cli import render_help
from nucleus_ai import cli

"""Rendered usage text for the command specification."""
_USAGE = render_help(cli.COMMAND_SPEC)

"""Public API of this test module (empty)."""
__all__ = ()


@pytest.mark.parametrize("arguments", ([], ["-h"], ["--help"]))
def test_usage_goes_to_stdout_and_succeeds(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    arguments: list[str],
) -> None:
    """A bare invocation and every help spelling print the usage."""
    assert invoke(arguments) == 0
    captured = capsys.readouterr()
    assert captured.out == _USAGE
    assert captured.err == ""


def test_unknown_subcommand_prints_one_error_and_the_usage(
    invoke: Callable[[list[str]], int], capsys: pytest.CaptureFixture[str]
) -> None:
    """A word outside the subcommand set fails with the usage on stderr."""
    assert invoke(["bogus"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("ai: error: unknown command 'bogus'\n")


def test_help_after_a_subcommand_is_that_subcommand_argument(
    invoke: Callable[[list[str]], int], capsys: pytest.CaptureFixture[str]
) -> None:
    """The subcommand prints its own help for ``list -h``."""
    assert invoke(["list", "-h"]) == 0
    captured = capsys.readouterr()
    assert captured.out == render_help(cli.COMMAND_SPEC, command=("list",))


def test_a_missing_checkout_is_one_error(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A checkout that cannot be resolved reports one line instead of a traceback."""
    monkeypatch.setattr(
        cli.context,
        "paths",
        lambda: (_ for _ in ()).throw(repo.RepositoryError("no checkout")),
    )
    assert invoke(["list"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "ai: error: no checkout\n"


@pytest.mark.parametrize(
    "invocation",
    (
        Invocation("ai", ("--json",), frozenset(), {}),
        Invocation("ai", (), frozenset({"json"}), {}, prefix=(("json", True),)),
    ),
)
def test_option_only_missing_action_exits_two_with_usage(
    invocation: Invocation, capsys: pytest.CaptureFixture[str]
) -> None:
    """An option-only or pre-command invocation names the missing action."""
    assert cli.main(invocation) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "ai: error: missing action (" in captured.err
    assert "usage: nucleus ai " in captured.err
