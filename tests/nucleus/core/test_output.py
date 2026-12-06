"""Behavioural tests for `nucleus.core.output`."""

import io
import sys
from types import MappingProxyType

import pytest

from nucleus.core.jsonio import JSON
from nucleus.core.output import (
    Level,
    Palette,
    Style,
    emit,
    format_message,
    palette,
    write_json,
)

"""Public API of this test module (empty)."""
__all__ = ()

"""The escape byte every enabled style must produce, spelled once."""
ESC = "\x1b"


class _Terminal(io.StringIO):
    """A text buffer that reports itself as a terminal."""

    def isatty(self) -> bool:
        """Claim to be a terminal."""
        return True


@pytest.fixture
def colours(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clear every variable the colour rules consult."""
    for name in ("CLICOLOR_FORCE", "FORCE_COLOR", "NO_COLOR", "TERM"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def terminals(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give the process a terminal on both streams."""
    monkeypatch.setattr(sys, "stdout", _Terminal())
    monkeypatch.setattr(sys, "stderr", _Terminal())


@pytest.mark.parametrize(
    ("style", "code"),
    [
        (Style.BOLD, "1"),
        (Style.RED, "31"),
        (Style.GREEN, "32"),
        (Style.YELLOW, "33"),
        (Style.MAGENTA, "35"),
        (Style.CYAN, "36"),
        (Style.BLUE, "34"),
        (Style.UNDERLINE, "4"),
        (Style.ULCYAN, "4;36"),
        (Style.DIM, "2"),
        (Style.RESET, "0"),
    ],
)
def test_paint_uses_the_exact_sgr_sequence(style: Style, code: str) -> None:
    """Each style wraps its text in exactly one SGR pair."""
    assert Palette(stdout_enabled=True, stderr_enabled=True).paint(style, "x") == (
        f"{ESC}[{code}mx{ESC}[0m"
    )


def test_paint_is_plain_when_the_stream_is_disabled() -> None:
    """A disabled stream carries no escape, while the other stream keeps its own."""
    palette = Palette(stdout_enabled=False, stderr_enabled=True)
    assert palette.paint(Style.RED, "x") == "x"
    assert palette.paint_stderr(Style.RED, "x") == f"{ESC}[31mx{ESC}[0m"
    inverted = Palette(stdout_enabled=True, stderr_enabled=False)
    assert inverted.paint(Style.RED, "x") == f"{ESC}[31mx{ESC}[0m"
    assert inverted.paint_stderr(Style.RED, "x") == "x"


def test_format_message_without_level_or_timestamp() -> None:
    """A plain line bolds the command and leaves the message untouched."""
    line = format_message(
        "apply", "built", paint=Palette(stdout_enabled=True, stderr_enabled=True)
    )
    assert line == f"{ESC}[1mapply{ESC}[0m: built"


def test_format_message_is_plain_with_a_disabled_palette() -> None:
    """The same line without colour carries no escape at all."""
    line = format_message(
        "apply", "built", paint=Palette(stdout_enabled=False, stderr_enabled=False)
    )
    assert line == "apply: built"


def test_format_message_dims_the_timestamp() -> None:
    """The timestamp is dim, space-separated, and comes before the command."""
    line = format_message(
        "apply",
        "built",
        timestamp="12:00:00",
        paint=Palette(stdout_enabled=True, stderr_enabled=True),
    )
    assert line == f"{ESC}[2m12:00:00{ESC}[0m {ESC}[1mapply{ESC}[0m: built"


@pytest.mark.parametrize(
    ("level", "expected"),
    [
        (None, "apply: built"),
        (Level.ERROR, "apply: error: built"),
        (Level.WARNING, "apply: warning: built"),
        (Level.NOTICE, "apply: [notice] built"),
        (Level.DRY_RUN, "apply: [dry-run] built"),
    ],
)
def test_format_message_matches_the_shell_line_shapes(
    level: Level | None, expected: str
) -> None:
    """Every shape carries the bytes `say`/`error`/`warn`/`notice`/`dry_run` print."""
    line = format_message(
        "apply",
        "built",
        level=level,
        paint=Palette(stdout_enabled=False, stderr_enabled=False),
    )
    assert line == expected


@pytest.mark.parametrize(
    ("level", "code", "marker", "separator"),
    [
        (Level.NOTICE, "34", "[notice]", " "),
        (Level.ERROR, "31", "error", ": "),
        (Level.WARNING, "33", "warning", ": "),
        (Level.DRY_RUN, "35", "[dry-run]", " "),
    ],
)
def test_format_message_paints_each_level_marker(
    level: Level, code: str, marker: str, separator: str
) -> None:
    """A level marker is one bold, coloured span, then its colon or space."""
    line = format_message(
        "apply",
        "x",
        level=level,
        paint=Palette(stdout_enabled=True, stderr_enabled=True),
    )
    assert line == (
        f"{ESC}[1mapply{ESC}[0m: {ESC}[1m{ESC}[{code}m{marker}{ESC}[0m{separator}x"
    )


def test_format_message_styles_by_the_stream_the_level_selects() -> None:
    """An error follows the stderr palette and a notice follows the stdout palette."""
    only_stderr = Palette(stdout_enabled=False, stderr_enabled=True)
    assert format_message("apply", "x", level=Level.ERROR, paint=only_stderr) == (
        f"{ESC}[1mapply{ESC}[0m: {ESC}[1m{ESC}[31merror{ESC}[0m: x"
    )
    assert format_message("apply", "x", level=Level.NOTICE, paint=only_stderr) == (
        "apply: [notice] x"
    )


@pytest.mark.parametrize(
    ("level", "to_stderr", "marker"),
    [
        (None, False, ""),
        (Level.NOTICE, False, "[notice] "),
        (Level.DRY_RUN, False, "[dry-run] "),
        (Level.ERROR, True, "error: "),
        (Level.WARNING, True, "warning: "),
    ],
)
def test_emit_routes_by_level(
    level: Level | None, to_stderr: bool, marker: str
) -> None:
    """Errors and warnings reach stderr and every other line reaches stdout."""
    out = io.StringIO()
    err = io.StringIO()
    emit(
        "apply",
        "x",
        level=level,
        palette=Palette(stdout_enabled=False, stderr_enabled=False),
        stdout=out,
        stderr=err,
    )
    expected = f"apply: {marker}x\n"
    assert err.getvalue() == (expected if to_stderr else "")
    assert out.getvalue() == ("" if to_stderr else expected)


def test_emit_writes_one_trailing_newline() -> None:
    """The caller never has to add the line break."""
    out = io.StringIO()
    emit(
        "apply",
        "built",
        palette=Palette(stdout_enabled=False, stderr_enabled=False),
        stdout=out,
        stderr=io.StringIO(),
    )
    assert out.getvalue() == "apply: built\n"


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        (
            "see 'a b'",
            f"see {ESC}[34m'a b'{ESC}[0m",
        ),
        (
            "visit https://x.test/a?b=1",
            f"visit {ESC}[4;36mhttps://x.test/a?b=1{ESC}[0m",
        ),
        (
            "see 'https://x.test' now",
            f"see {ESC}[34m'{ESC}[4;36mhttps://x.test{ESC}[0m'{ESC}[0m now",
        ),
    ],
)
def test_format_message_colours_quotes_then_urls(message: str, expected: str) -> None:
    """The semantic pass colours quoted spans blue and URLs underline-cyan, quotes first."""
    line = format_message(
        "apply",
        message,
        paint=Palette(stdout_enabled=True, stderr_enabled=True),
    )
    assert line == f"{ESC}[1mapply{ESC}[0m: {expected}"


def test_format_message_leaves_the_message_plain_when_colour_is_off() -> None:
    """A disabled stream passes the message through byte-identically."""
    line = format_message(
        "apply",
        "see 'x' and https://x.test",
        paint=Palette(stdout_enabled=False, stderr_enabled=False),
    )
    assert line == "apply: see 'x' and https://x.test"


def test_format_message_colours_a_message_by_the_stream_the_level_selects() -> None:
    """A warning's message takes the stderr palette, so stdout colour leaves it plain."""
    only_stdout = Palette(stdout_enabled=True, stderr_enabled=False)
    line = format_message("apply", "'x'", level=Level.WARNING, paint=only_stdout)
    assert line == "apply: warning: 'x'"


def test_palette_prefers_no_color_over_every_other_variable(
    monkeypatch: pytest.MonkeyPatch, colours: None, terminals: None
) -> None:
    """`NO_COLOR` disables both streams even when another variable would force colour."""
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("CLICOLOR_FORCE", "1")
    assert palette() == Palette(stdout_enabled=False, stderr_enabled=False)


def test_palette_forces_both_streams_with_clicolor_force(
    monkeypatch: pytest.MonkeyPatch, colours: None
) -> None:
    """`CLICOLOR_FORCE` colours a pipeline, where neither stream is a terminal."""
    monkeypatch.setenv("CLICOLOR_FORCE", "1")
    assert palette() == Palette(stdout_enabled=True, stderr_enabled=True)


def test_palette_forces_both_streams_with_force_color(
    monkeypatch: pytest.MonkeyPatch, colours: None
) -> None:
    """A non-zero `FORCE_COLOR` colours both streams."""
    monkeypatch.setenv("FORCE_COLOR", "1")
    assert palette() == Palette(stdout_enabled=True, stderr_enabled=True)


def test_palette_ignores_force_color_zero(
    monkeypatch: pytest.MonkeyPatch, colours: None
) -> None:
    """`FORCE_COLOR=0` falls through to the terminal checks, which then enable only the terminal."""
    monkeypatch.setenv("FORCE_COLOR", "0")
    # WHY: patch in the test body; the call phase reinstalls pytest's capture
    # stream after fixtures run, so a fixture-level patch would be discarded.
    monkeypatch.setattr(sys, "stdout", _Terminal())
    monkeypatch.setattr(sys, "stderr", io.StringIO())
    assert palette() == Palette(stdout_enabled=True, stderr_enabled=False)


def test_palette_enables_only_streams_that_are_terminals(
    monkeypatch: pytest.MonkeyPatch, colours: None
) -> None:
    """Each stream decides for itself, so a redirected one stays plain."""
    monkeypatch.setattr(sys, "stdout", _Terminal())
    monkeypatch.setattr(sys, "stderr", io.StringIO())
    assert palette() == Palette(stdout_enabled=True, stderr_enabled=False)


def test_palette_disables_terminals_under_a_dumb_term(
    monkeypatch: pytest.MonkeyPatch, colours: None, terminals: None
) -> None:
    """`TERM=dumb` disables colour even on a terminal."""
    monkeypatch.setenv("TERM", "dumb")
    assert palette() == Palette(stdout_enabled=False, stderr_enabled=False)


def test_write_json_merges_version_into_a_mapping() -> None:
    """A mapping keeps its own keys and gains the integer version."""
    out = io.StringIO()
    write_json(out, {"a": 1})
    assert out.getvalue() == '{\n  "a": 1,\n  "version": 1\n}\n'


def test_write_json_wraps_a_non_mapping_value() -> None:
    """A list, number, or string is carried beside the version under `result`."""
    value: JSON = [1, 2]
    out = io.StringIO()
    write_json(out, value, version=7)
    assert out.getvalue() == (
        '{\n  "result": [\n    1,\n    2\n  ],\n  "version": 7\n}\n'
    )


def test_write_json_accepts_a_read_only_mapping() -> None:
    """A `Mapping` that is not a `dict` is still merged, not rejected."""
    out = io.StringIO()
    write_json(out, MappingProxyType({"a": 1}))
    assert out.getvalue() == '{\n  "a": 1,\n  "version": 1\n}\n'
