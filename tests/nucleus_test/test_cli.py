"""Tests for the ``nucleus test`` entry point's arguments, help text, and exit codes."""

import pytest

from nucleus import Invocation
from nucleus.core.flags import COMMAND_FLAGS, FLAGS
from nucleus.core.steps import UsageError
from nucleus_test import cli

"""Public API of this test module (empty)."""
__all__ = ()

"""The usage text a caller read before the port, which must not change."""
_SHELL_USAGE = """usage: test.sh [-h|--help] [-q|--quiet] [--fail-fast|--no-fail-fast] [--verbose[=<ids>]] [--no-verbose] [--only-steps=<ids>] [--list-steps]
  Run the repository test suite. With --quiet, suppress success/progress output across applicable steps (failures always shown). With --verbose, stream all step output (default: headers + summaries only). --verbose=<ids> streams only the specified comma-separated step IDs. --fail-fast exits immediately on first failure (default); --no-fail-fast accumulates all failures. --only-steps=<ids> runs only the steps with the given comma-separated IDs. --list-steps prints registered step IDs.
"""


def _invocation(
    *args: str,
    flags: frozenset[str] = frozenset(),
    values: dict[str, str] | None = None,
) -> Invocation:
    """Return the invocation ``args`` after the ``test`` command name."""
    return Invocation("test", args, flags, {} if values is None else values)


def test_help_prints_the_caller_facing_text(capsys: pytest.CaptureFixture[str]) -> None:
    """``--help`` prints the documented usage byte for byte and exits 0."""
    assert cli.main(_invocation("--help")) == 0
    assert capsys.readouterr().out == _SHELL_USAGE


def test_short_help_matches_the_long_form(capsys: pytest.CaptureFixture[str]) -> None:
    """``-h`` is the same request as ``--help``."""
    assert cli.main(_invocation("-h")) == 0
    assert capsys.readouterr().out == _SHELL_USAGE


def test_list_steps_prints_every_id_in_order(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--list-steps`` prints one id per line, in registration order."""
    assert cli.main(_invocation("--list-steps")) == 0
    assert capsys.readouterr().out == (
        "nix-tests\n"
        "powershell-lint-test\n"
        "system-config-eval\n"
        "script-and-framework-tests\n"
    )


def test_unknown_argument_exits_one_with_the_usage(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unsupported token is an F1 error followed by the usage, and exits 1."""
    assert cli.main(_invocation("--bogus")) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert (
        captured.err == f"test: error: unsupported argument '--bogus'\n{_SHELL_USAGE}"
    )


def test_positional_argument_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    """The command runs the whole suite, so a path is a caller mistake."""
    assert cli.main(_invocation("tests/modules")) == 1
    assert "unexpected argument 'tests/modules'" in capsys.readouterr().err


def test_unknown_step_id_names_the_known_ones(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An id that names no step lists the ids that exist."""
    assert cli.main(_invocation("--only-steps=nope")) == 1
    error = capsys.readouterr().err.splitlines()[0]
    assert error.startswith("test: error: unknown step id 'nope' in --only-steps")
    assert error.endswith(
        "(known: nix-tests, powershell-lint-test, system-config-eval, "
        "script-and-framework-tests)"
    )


def test_malformed_timeout_exits_two(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A non-numeric ``NUCLEUS_STEP_TIMEOUT`` keeps the shell runner's exit 2."""
    monkeypatch.setenv("NUCLEUS_STEP_TIMEOUT", "soon")
    assert cli.main(_invocation()) == 2
    assert capsys.readouterr().err == (
        "test: error: NUCLEUS_STEP_TIMEOUT must be whole seconds (got 'soon')\n"
    )


def test_malformed_progress_interval_is_refused(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``NUCLEUS_STEP_PROGRESS_INTERVAL`` is validated where it always was."""
    monkeypatch.setenv("NUCLEUS_STEP_PROGRESS_INTERVAL", "fast")
    assert cli.main(_invocation()) == 2
    assert "NUCLEUS_STEP_PROGRESS_INTERVAL must be whole seconds" in (
        capsys.readouterr().err
    )


@pytest.mark.parametrize(("raw", "expected"), [("0", None), ("60", 60)])
def test_timeout_reads_whole_seconds(
    monkeypatch: pytest.MonkeyPatch, raw: str, expected: int | None
) -> None:
    """A positive value bounds each step; zero asks for no bound at all."""
    monkeypatch.setenv("NUCLEUS_STEP_TIMEOUT", raw)
    assert cli._timeout() == expected


def test_timeout_defaults_when_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    """An unset variable keeps the shell runner's 600-second base."""
    monkeypatch.delenv("NUCLEUS_STEP_TIMEOUT", raising=False)
    assert cli._timeout() == cli._DEFAULT_TIMEOUT


def test_verbose_defaults_to_every_step() -> None:
    """Bare ``--verbose`` streams every step, which the wildcard spells."""
    assert cli._parse(_invocation("--verbose")).verbose_ids == ("*",)


def test_verbose_with_ids_streams_only_those(monkeypatch: pytest.MonkeyPatch) -> None:
    """``--verbose=<ids>`` trims and collapses the id list."""
    monkeypatch.delenv("NUCLEUS_STEP_TIMEOUT", raising=False)
    assert cli._parse(_invocation("--verbose=nix-tests, , system-config-eval")) == (
        cli._Options(
            help=False,
            list_steps=False,
            only=None,
            quiet=False,
            fail_fast=True,
            verbose_ids=("nix-tests", "system-config-eval"),
        )
    )


def test_no_verbose_clears_the_streams() -> None:
    """``--no-verbose`` after ``--verbose`` leaves nothing streamed."""
    assert cli._parse(_invocation("--verbose", "--no-verbose")).verbose_ids == ()


def test_fail_fast_is_the_default_and_the_flag_overrides_it() -> None:
    """``--fail-fast`` is the default; ``--no-fail-fast`` accumulates failures."""
    assert cli._parse(_invocation()).fail_fast is True
    assert cli._parse(_invocation("--no-fail-fast")).fail_fast is False
    assert cli._parse(_invocation("--no-fail-fast", "--fail-fast")).fail_fast is True


def test_quiet_comes_from_either_spelling() -> None:
    """``-q`` and ``--quiet``, as a token or as a flag, all ask for quiet."""
    assert cli._parse(_invocation("-q")).quiet is True
    assert cli._parse(_invocation("--quiet")).quiet is True
    assert cli._parse(_invocation(flags=frozenset({"quiet"}))).quiet is True


def test_only_steps_is_split_on_commas() -> None:
    """The id list arrives comma-separated, in either spelling."""
    assert cli._parse(_invocation("--only-steps=nix-tests, denied")).only == (
        "nix-tests",
        "denied",
    )
    assert cli._parse(_invocation(flags=frozenset({"only-steps"}))).only is None


def test_unsupported_flag_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    """A flag the drift table allows for the command but the port ignores fails."""
    with pytest.raises(UsageError, match=r"--scoped is not supported by nucleus test"):
        cli._parse(_invocation(flags=frozenset({"scoped"})))


@pytest.mark.parametrize("flag", sorted(COMMAND_FLAGS["test"]))
def test_every_flag_the_table_allows_is_accepted(flag: str) -> None:
    """The parser derives its set from the flag table, so the two cannot drift."""
    values = {flag: "all"} if FLAGS[flag].takes_value else {}
    assert cli._parse(_invocation(flags=frozenset({flag}), values=values))


@pytest.mark.parametrize("flag", ["scoped", "full", "online"])
def test_a_flag_outside_the_table_is_refused(flag: str) -> None:
    """A flag another command honours is still a caller mistake here."""
    with pytest.raises(UsageError, match=f"--{flag} is not supported"):
        cli._parse(_invocation(flags=frozenset({flag})))


def test_help_wins_over_a_malformed_timeout(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Usage must answer without reading a deadline the run would have refused."""
    monkeypatch.setenv("NUCLEUS_STEP_TIMEOUT", "soon")

    assert cli.main(_invocation("--help")) == 0
    assert capsys.readouterr().out == _SHELL_USAGE


def test_a_pre_command_conflict_resolves_to_the_positive_flag() -> None:
    """``invocation.flags`` is a set, so the conflict needs one declared winner."""
    streaming = cli._parse(
        _invocation(
            flags=frozenset({"verbose", "no-verbose"}),
            values={"verbose": "nix-tests"},
        )
    )
    fail_fast = cli._parse(_invocation(flags=frozenset({"fail-fast", "no-fail-fast"})))

    assert streaming.verbose_ids == ("nix-tests",)
    assert fail_fast.fail_fast is True
