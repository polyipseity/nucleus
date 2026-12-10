"""Behavioural tests for `nucleus_utils.output`, the shell-callable F1 printers.

The shell helpers in `src/scripts/lib/lib.sh` are the contract: `say`,
`notice`, `dry_run`, and `nuc_done` wrote to stdout, `error` and `warn` to
stderr, an optional `-l` pair named the label, and `"$*"` joined the remaining
arguments into one line rather than one line each.
"""

import pytest

from nucleus_utils import cli, output, usage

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
    assert output.run(()) == 0
    assert capsys.readouterr().out == usage.OUTPUT

    assert output.run(("--help",)) == 0
    assert capsys.readouterr().out == usage.OUTPUT


def test_unknown_verb_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    """A mistyped verb never prints a line under a guessed level."""
    assert output.run(("print", "hello")) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("utils: error: unknown verb: print")


def test_a_labelled_say_joins_its_words_into_one_line(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The label is the `-l` override, and every word lands on the same line."""
    assert output.run(("say", "--label", "rv", "synced", "rv", "packages")) == 0

    captured = capsys.readouterr()
    assert captured.out == "rv: synced rv packages\n"
    assert captured.err == ""


def test_an_unlabelled_call_uses_the_script_label(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A script names itself once, so its call sites stay unchanged."""
    monkeypatch.setenv("NUCLEUS_OUTPUT_LABEL", "install-prek-hooks")

    assert output.run(("warn", "prek binary not found")) == 0

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "install-prek-hooks: warning: prek binary not found\n"


def test_a_call_with_no_label_is_refused_defaulting_to_nothing(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """No label is an error, not a line printed under the verb's own name."""
    assert output.run(("say", "hello")) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("utils: error: no label:")


def test_error_reports_on_stderr_with_status_one(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`error` wrote to stderr and returned 1, which is this verb's exit status."""
    assert output.run(("error", "--label", "secrets", "gpg import failed")) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "secrets: error: gpg import failed\n"


def test_notice_and_dry_run_carry_their_bracketed_markers(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Both bracket the marker and follow it with a space, as lib.sh wrote them."""
    assert output.run(("notice", "--label", "harness-models", "skipped")) == 0
    assert capsys.readouterr().out == "harness-models: [notice] skipped\n"

    assert output.run(("dry-run", "--label", "duperemove-store", "would run")) == 0
    assert capsys.readouterr().out == "duperemove-store: [dry-run] would run\n"


def test_done_prints_only_the_marker(capsys: pytest.CaptureFixture[str]) -> None:
    """`nuc_done` printed the label and the marker, and nothing else."""
    assert output.run(("done", "--label", "qmd")) == 0

    captured = capsys.readouterr()
    assert captured.out == "qmd: done\n"
    assert captured.err == ""

    assert output.run(("done", "--label", "qmd", "extra")) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("utils: error: done carries no message")


def test_die_reports_on_stderr_with_status_one(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`die` is the error line; the caller's status check is what stops the script."""
    assert output.run(("die", "--label", "gimp", "failed to create /x")) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "gimp: error: failed to create /x\n"


def test_a_label_flag_without_a_value_is_refused(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A dropped label value never falls through to the next word as the message."""
    assert output.run(("say", "--label")) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("utils: error: --label needs a value")


def test_a_message_word_that_looks_like_a_label_stays_a_word(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The message is never parsed a second time for a label pair."""
    assert output.run(("say", "--label", "x", "-l", "y")) == 0

    captured = capsys.readouterr()
    assert captured.out == "x: -l y\n"


def test_a_late_label_flag_is_part_of_the_message(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only a leading pair is an option, as lib.sh read its `-l` pair first."""
    monkeypatch.setenv("NUCLEUS_OUTPUT_LABEL", "script")

    assert output.run(("say", "before", "--label", "x")) == 0

    captured = capsys.readouterr()
    assert captured.out == "script: before --label x\n"


def test_a_message_verb_with_no_words_is_refused(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An empty line is refused rather than printed with a bare label."""
    assert output.run(("say", "--label", "x")) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("utils: error: say needs a message")


def test_forced_colour_reaches_both_streams(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """`FORCE_COLOR` colours the stdout line and the stderr line."""
    monkeypatch.setenv("FORCE_COLOR", "1")

    assert output.run(("say", "--label", "x", "hi")) == 0
    assert "\x1b[1m" in capsys.readouterr().out

    assert output.run(("warn", "--label", "x", "hi")) == 0
    assert "\x1b[33m" in capsys.readouterr().err


def test_no_color_wins_over_a_forced_colour(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """`NO_COLOR` is checked before the forcing variables, as `_nuc_color_init` did."""
    monkeypatch.setenv("FORCE_COLOR", "1")
    monkeypatch.setenv("NO_COLOR", "1")

    assert output.run(("error", "--label", "x", "hi")) == 1

    assert "\x1b[" not in capsys.readouterr().err


def test_the_verb_is_reachable_through_the_utils_table() -> None:
    """`nucleus utils output` dispatches to this verb rather than nowhere."""
    assert cli._SUBCOMMANDS["output"] is output.run
