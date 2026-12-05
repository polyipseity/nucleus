"""Tests for the dispatcher: usage, unknown words, and the exit-code boundary."""

from collections.abc import Callable

import pytest

from nucleus.core import repo
from nucleus_ai import cli

"""Public API of this test module (empty)."""
__all__ = ()


@pytest.mark.parametrize("arguments", ([], ["help"], ["-h"], ["--help"]))
def test_usage_goes_to_stdout_and_succeeds(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    arguments: list[str],
) -> None:
    """A bare invocation and every help spelling print the shell usage."""
    assert invoke(arguments) == 0
    captured = capsys.readouterr()
    assert captured.out == cli._USAGE
    assert captured.err == ""


def test_unknown_subcommand_prints_one_error_and_the_usage(
    invoke: Callable[[list[str]], int], capsys: pytest.CaptureFixture[str]
) -> None:
    """A word outside the subcommand set fails with the usage on stderr."""
    assert invoke(["bogus"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == f"ai: error: unsupported subcommand 'bogus'\n{cli._USAGE}"


def test_help_after_a_subcommand_is_that_subcommand_argument(
    invoke: Callable[[list[str]], int], capsys: pytest.CaptureFixture[str]
) -> None:
    """``list -h`` is refused by the subcommand, as the shell refused it."""
    assert invoke(["list", "-h"]) == 1
    captured = capsys.readouterr()
    assert captured.err == (f"ai: error: list: unsupported argument '-h'\n{cli._USAGE}")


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
