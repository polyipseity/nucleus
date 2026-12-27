"""Behavioural tests for `nucleus_utils.output`, the F1 printers a shell script calls.

The verbs are the contract: `say`, `notice`, `dry-run`, and `done` write to
stdout, `error` and `warn` to stderr, an optional `--label` pair names the label,
and the remaining arguments join into one line rather than one line each.
"""

import pytest

from nucleus.core.cli import render_help
from nucleus_utils import cli, output
from nucleus_utils.spec import COMMAND_SPEC
from tests.src.nucleus_utils.support import invoke_utils

"""Public API of this test module (empty)."""
__all__ = ()


@pytest.fixture(autouse=True)
def _plain_output(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clear every variable the colour and label rules consult.

    The captured streams are not terminals, so a line is asserted as text rather
    than as escapes unless a test asks for colour explicitly.
    """
    for name in (
        "CLICOLOR_FORCE",
        "FORCE_COLOR",
        "NO_COLOR",
        "NUCLEUS_OUTPUT_LABEL",
        "TERM",
    ):
        monkeypatch.delenv(name, raising=False)


def test_bare_and_help_invocations_print_the_verb_usage(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A first run is discoverable and harmless."""
    assert invoke_utils(output, ()) == 0
    assert capsys.readouterr().out == render_help(COMMAND_SPEC, command=("output",))

    assert invoke_utils(output, ("--help",)) == 0
    assert capsys.readouterr().out == render_help(COMMAND_SPEC, command=("output",))


def test_unknown_verb_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    """A mistyped verb never prints a line under a guessed level."""
    assert invoke_utils(output, ("print", "hello")) == 2

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "unknown command 'print'" in captured.err


def test_a_labelled_say_joins_its_words_into_one_line(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The label is the `-l` override, and every word lands on the same line."""
    assert (
        invoke_utils(output, ("say", "--label", "rv", "synced", "rv", "packages")) == 0
    )

    captured = capsys.readouterr()
    assert captured.out == "rv: synced rv packages\n"
    assert captured.err == ""


def test_an_unlabelled_call_uses_the_script_label(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A script names itself once, so its call sites stay unchanged."""
    monkeypatch.setenv("NUCLEUS_OUTPUT_LABEL", "prek")

    assert invoke_utils(output, ("warn", "prek binary not found")) == 0

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "prek: warning: prek binary not found\n"


def test_a_call_with_no_label_is_refused_defaulting_to_nothing(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """No label is an error, not a line printed under the verb's own name."""
    assert invoke_utils(output, ("say", "hello")) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("utils: error: no label:")


def test_error_reports_on_stderr_with_status_one(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`error` wrote to stderr and returned 1, which is this verb's exit status."""
    assert (
        invoke_utils(output, ("error", "--label", "secrets", "gpg import failed")) == 1
    )

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "secrets: error: gpg import failed\n"


def test_notice_and_dry_run_carry_their_bracketed_markers(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Both bracket the marker and follow it with a space."""
    assert invoke_utils(output, ("notice", "--label", "harness-models", "skipped")) == 0
    assert capsys.readouterr().out == "harness-models: [notice] skipped\n"

    assert (
        invoke_utils(output, ("dry-run", "--label", "duperemove-store", "would run"))
        == 0
    )
    assert capsys.readouterr().out == "duperemove-store: [dry-run] would run\n"


def test_done_prints_only_the_marker(capsys: pytest.CaptureFixture[str]) -> None:
    """The token prints the label and the marker, and nothing else."""
    assert invoke_utils(output, ("done", "--label", "qmd")) == 0

    captured = capsys.readouterr()
    assert captured.out == "qmd: done\n"
    assert captured.err == ""

    assert invoke_utils(output, ("done", "--label", "qmd", "extra")) == 2


def test_die_reports_on_stderr_with_status_one(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`die` is the error line; the caller's status check is what stops the script."""
    assert invoke_utils(output, ("die", "--label", "gimp", "failed to create /x")) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "gimp: error: failed to create /x\n"


def test_a_label_flag_without_a_value_is_refused(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A dropped label value never falls through to the next word as the message."""
    assert invoke_utils(output, ("say", "--label")) == 2


def test_a_message_word_that_looks_like_a_label_stays_a_word(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The message is never parsed a second time for a label pair."""
    assert invoke_utils(output, ("say", "--label", "x", "message", "--label", "y")) == 0

    captured = capsys.readouterr()
    assert captured.out == "x: message --label y\n"


def test_a_late_label_flag_is_part_of_the_message(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only a leading pair is an option, so a later `--label` stays a word."""
    monkeypatch.setenv("NUCLEUS_OUTPUT_LABEL", "script")

    assert invoke_utils(output, ("say", "before", "--label", "x")) == 0

    captured = capsys.readouterr()
    assert captured.out == "script: before --label x\n"


def test_a_message_verb_with_no_words_is_refused(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An empty line is refused rather than printed with a bare label."""
    assert invoke_utils(output, ("say", "--label", "x")) == 2

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "missing required argument 'message'" in captured.err


def test_forced_colour_reaches_both_streams(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """`FORCE_COLOR` colours the stdout line and the stderr line."""
    monkeypatch.setenv("FORCE_COLOR", "1")

    assert invoke_utils(output, ("say", "--label", "x", "hi")) == 0
    assert "\x1b[1m" in capsys.readouterr().out

    assert invoke_utils(output, ("warn", "--label", "x", "hi")) == 0
    assert "\x1b[33m" in capsys.readouterr().err


def test_no_color_wins_over_a_forced_colour(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """`NO_COLOR` is checked before the forcing variables."""
    monkeypatch.setenv("FORCE_COLOR", "1")
    monkeypatch.setenv("NO_COLOR", "1")

    assert invoke_utils(output, ("error", "--label", "x", "hi")) == 1

    assert "\x1b[" not in capsys.readouterr().err


def test_the_verb_is_reachable_through_the_utils_table() -> None:
    """`nucleus utils output` dispatches to this verb rather than nowhere."""
    assert cli._SUBCOMMANDS["output"] is output.run
