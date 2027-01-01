"""Behavioural tests for `nucleus.core.output`."""

import io
import os
import sys
from types import MappingProxyType
from typing import override

import pytest

from nucleus.core import output
from nucleus.core.identity import Identity
from nucleus.core.jsonio import JSON
from nucleus.core.output import (
    Level,
    Palette,
    Printer,
    Style,
    _is_terminal,
    clear_transient,
    command_label,
    duration,
    emit,
    format_done,
    format_message,
    format_stream_line,
    format_usage,
    palette,
    palette_for,
    transient,
    write_json,
)
from tests.conftest import clear_color_environment

"""Public API of this test module (empty)."""
__all__ = ()

"""The escape byte every enabled style must produce, spelled once."""
ESC = "\x1b"

"""A palette that carries no escape on either stream."""
PLAIN = Palette(stdout_enabled=False, stderr_enabled=False)

"""A palette that colours both streams."""
COLOURED = Palette(stdout_enabled=True, stderr_enabled=True)

"""The progress identity the transient row names."""
REBUILD = Identity("rebuild", "rebuild")


def _printer(
    stdout: io.StringIO, stderr: io.StringIO, *, coloured: bool = False
) -> Printer:
    """Return a printer writing under the `gc` label to two buffers."""
    return Printer(
        command="gc",
        palette=COLOURED if coloured else PLAIN,
        stdout=stdout,
        stderr=stderr,
    )


class _Terminal(io.StringIO):
    """A text buffer that reports itself as a terminal."""

    @override
    def isatty(self) -> bool:
        """Claim to be a terminal."""
        return True


class _AsciiTerminal(io.StringIO):
    """A terminal sink that encodes strictly, as a C-locale console does."""

    encoding = "ascii"

    @override
    def isatty(self) -> bool:
        """Claim to be a terminal."""
        return True

    @override
    def write(self, text: str, /) -> int:
        """Encode ``text`` strictly, raising when a glyph has no ASCII form."""
        text.encode(self.encoding)
        return super().write(text)


def test_a_transient_line_replaces_a_glyph_the_console_cannot_encode() -> None:
    """A child glyph the console cannot encode reaches it as a replacement."""
    stream = _AsciiTerminal()
    transient(
        stream,
        REBUILD,
        "built ✓",
        paint=PLAIN,
        columns=80,
        glyphs=output.UTF8_GLYPHS,
        elapsed=0.0,
        age=0.0,
        frame=0,
    )
    assert stream.getvalue() == "\r\x1b[K? rebuild  0s  last output 0s ago  built ?"


def test_an_emitted_message_replaces_a_glyph_the_console_cannot_encode() -> None:
    """An F1 message reaches a console that cannot encode the glyph it carries."""
    stream = _AsciiTerminal()
    emit("apply", "done ✓", palette=PLAIN, stdout=stream, stderr=io.StringIO())
    assert stream.getvalue() == "apply: done ?\n"


class _NonCallableIsatty:
    """A sink whose ``isatty`` attribute is truthy but not callable."""

    isatty = True


class _BareSink:
    """A sink that exposes no terminal probe and records unknown attribute access."""

    def __init__(self) -> None:
        """Start with no probed attribute names."""
        self.probed: list[str] = []

    def __getattr__(self, name: str) -> object:
        """Record an unknown attribute probe, then fail as an ordinary lookup."""
        self.probed.append(name)
        raise AttributeError(name)


class _FlushCounting(io.StringIO):
    """A text buffer that counts each flush."""

    def __init__(self) -> None:
        """Start with an empty buffer and a zero flush count."""
        super().__init__()
        self.flushes = 0

    @override
    def flush(self) -> None:
        """Count the flush and clear the buffer."""
        self.flushes += 1
        super().flush()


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


def test_format_message_omits_the_command_prefix_when_the_command_is_empty() -> None:
    """An empty command starts the line at its message or its level marker."""
    assert format_message("", "built", paint=PLAIN) == "built"
    assert format_message("", "built", level=Level.ERROR, paint=PLAIN) == "error: built"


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
def test_format_message_line_shapes(level: Level | None, expected: str) -> None:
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


def test_emit_flushes_and_printer_done_flushes_under_a_pipe() -> None:
    """Every emitted line and the closing done line flush their stream."""
    out, err = _FlushCounting(), _FlushCounting()
    emit(
        "apply",
        "one",
        palette=PLAIN,
        stdout=out,
        stderr=err,
    )
    assert out.flushes == 1
    emit(
        "apply",
        "bad",
        level=Level.ERROR,
        palette=PLAIN,
        stdout=out,
        stderr=err,
    )
    assert err.flushes == 1
    printer = _printer(out, err)
    printer.done()
    assert out.flushes == 2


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
    """A disabled stream passes the message through unchanged."""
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


def test_format_stream_line_bolds_the_label_and_styles_warnings_and_errors() -> None:
    """A streamed line bolds its label, dims its text, and keeps the level shapes."""
    coloured = Palette(stdout_enabled=True, stderr_enabled=True)
    label = f"{ESC}[1m{ESC}[36mapply{ESC}[0m"
    assert format_stream_line("apply", "built", coloured) == (
        f"{label}: {ESC}[2mbuilt{ESC}[0m"
    )
    assert format_stream_line("apply", "error: bad", coloured) == (
        f"{label}: {ESC}[1m{ESC}[31merror{ESC}[0m: {ESC}[2mbad{ESC}[0m"
    )
    assert format_stream_line("apply", "warning: careful", coloured) == (
        f"{label}: {ESC}[1m{ESC}[33mwarning{ESC}[0m: {ESC}[2mcareful{ESC}[0m"
    )
    assert format_stream_line("apply", "", coloured) == f"{label}:"


def test_format_stream_line_keeps_plain_text_and_highlights_semantic_spans() -> None:
    """A plain stream line matches the unprefixed shape and colour follows the palette."""
    assert format_stream_line("apply", "see 'a' https://x.test", PLAIN) == (
        "apply: see 'a' https://x.test"
    )
    assert format_stream_line("apply", "see 'a' https://x.test", COLOURED) == (
        f"{ESC}[1m{ESC}[36mapply{ESC}[0m: {ESC}[2msee {ESC}[34m'a'{ESC}[0m{ESC}[2m "
        f"{ESC}[4;36mhttps://x.test{ESC}[0m{ESC}[0m"
    )


@pytest.mark.parametrize(
    ("paint", "expected"),
    [
        (PLAIN, "gc: done"),
        (
            COLOURED,
            f"{ESC}[1mgc{ESC}[0m: {ESC}[1m{ESC}[32mdone{ESC}[0m",
        ),
    ],
)
def test_format_done_prints_the_label_then_the_green_marker(
    paint: Palette, expected: str
) -> None:
    """`nuc_done` prints no message and no separator, so the marker ends the line."""
    assert format_done("gc", paint=paint) == expected


@pytest.mark.parametrize(
    ("paint", "expected"),
    [
        (COLOURED, f"{ESC}[1m{ESC}[32mdone{ESC}[0m"),
        (PLAIN, "done"),
    ],
)
def test_format_done_omits_the_label_when_the_command_is_empty(
    paint: Palette, expected: str
) -> None:
    """An empty command prints the done marker alone, with no leading colon."""
    assert format_done("", paint=paint) == expected


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("nucleus-gc.sh", "gc"),
        ("nucleus-foo", "foo"),
        ("src/nucleus_utils/shell/bash-guard.sh", "bash-guard"),
        ("src/nucleus_utils/shell/nucleus-logging-test", "logging-test"),
    ],
)
def test_command_label_strips_the_directory_the_suffix_and_the_prefix(
    path: str, expected: str
) -> None:
    """The default F1 label is the script basename without `.sh` or `nucleus-`."""
    assert command_label(path) == expected


def test_format_usage_writes_the_command_line() -> None:
    """`format_usage` writes one `usage:` line from the name and its option string."""
    assert format_usage("nucleus apply", "[--no-health-check]") == (
        "usage: nucleus apply [--no-health-check]\n"
    )


def test_format_usage_keeps_the_trailing_space_when_no_option_is_given() -> None:
    """An empty option string leaves a trailing space after the name."""
    assert format_usage("example.sh", "") == "usage: example.sh \n"


def test_format_usage_indents_the_detail_line() -> None:
    """Only the first extra argument becomes a detail line, two spaces in."""
    assert format_usage("test.sh", "[-q]", "Run the suite.") == (
        "usage: test.sh [-q]\n  Run the suite.\n"
    )


def test_printer_says_one_line_under_the_command_label() -> None:
    """`say` prints `<label>: <message>` on stdout and nothing on stderr."""
    out, err = io.StringIO(), io.StringIO()
    _printer(out, err).say("built")
    assert out.getvalue() == "gc: built\n"
    assert err.getvalue() == ""


def test_printer_reads_a_leading_label_pair() -> None:
    """A leading `-l <label>` pair overrides the command label for that line."""
    out, err = io.StringIO(), io.StringIO()
    _printer(out, err).say("-l", "gimp", "built")
    assert out.getvalue() == "gimp: built\n"


def test_printer_labels_the_line_the_same_way_either_spelling() -> None:
    """The `-l` pair and `label=` are one mechanism, so they print one line."""
    pair_out, pair_err = io.StringIO(), io.StringIO()
    _printer(pair_out, pair_err).warn("-l", "secrets", "absent")
    keyword_out, keyword_err = io.StringIO(), io.StringIO()
    _printer(keyword_out, keyword_err).warn("absent", label="secrets")
    assert pair_err.getvalue() == keyword_err.getvalue() == "secrets: warning: absent\n"


def test_printer_refuses_a_label_named_both_ways() -> None:
    """Naming the label twice is a caller mistake, not a precedence question."""
    with pytest.raises(ValueError, match="-l pair or as label="):
        _printer(io.StringIO(), io.StringIO()).say("-l", "gimp", "built", label="ai")


def test_printer_joins_every_word_with_one_space() -> None:
    """The printer joins every word with one space on one line."""
    out, err = io.StringIO(), io.StringIO()
    _printer(out, err).say("one", "two", "three")
    assert out.getvalue() == "gc: one two three\n"


def test_printer_prints_one_space_after_the_label_when_no_word_is_given() -> None:
    """An empty message still prints the separator."""
    out, err = io.StringIO(), io.StringIO()
    _printer(out, err).say("-l", "gimp")
    assert out.getvalue() == "gimp: \n"


def test_printer_routes_each_level_to_its_stream() -> None:
    """Errors and warnings reach stderr, every other printer reaches stdout."""
    out, err = io.StringIO(), io.StringIO()
    printer = _printer(out, err)
    printer.say("s")
    printer.notice("n")
    printer.dry_run("d")
    printer.done()
    printer.warn("w")
    assert printer.error("e") == 1
    assert out.getvalue() == ("gc: s\ngc: [notice] n\ngc: [dry-run] d\ngc: done\n")
    assert err.getvalue() == "gc: warning: w\ngc: error: e\n"


def test_printer_die_reports_the_error_and_exits_one() -> None:
    """`die` writes the error line and ends the run with status 1."""
    out, err = io.StringIO(), io.StringIO()
    with pytest.raises(SystemExit) as exit_info:
        _printer(out, err).die("-l", "gimp", "fatal")
    assert exit_info.value.code == 1
    assert err.getvalue() == "gimp: error: fatal\n"
    assert out.getvalue() == ""


def test_printer_done_ignores_the_words_after_its_label() -> None:
    """`nuc_done` read a label and printed nothing of the message."""
    out, err = io.StringIO(), io.StringIO()
    _printer(out, err).done("ignored")
    assert out.getvalue() == "gc: done\n"


def test_printer_colours_the_message_by_the_stream_the_level_selects() -> None:
    """A warning's message takes the stderr palette, so a stdout-only palette leaves it plain."""
    out, err = io.StringIO(), io.StringIO()
    printer = Printer(
        command="gc",
        palette=Palette(stdout_enabled=True, stderr_enabled=False),
        stdout=out,
        stderr=err,
    )
    printer.say("'a'")
    printer.warn("'a'")
    assert out.getvalue() == f"{ESC}[1mgc{ESC}[0m: {ESC}[34m'a'{ESC}[0m\n"
    assert err.getvalue() == "gc: warning: 'a'\n"


def test_printer_colours_the_quoted_spans_and_urls_of_a_message() -> None:
    """The printer takes the semantic pass: quotes blue, then URLs underline-cyan."""
    out, err = io.StringIO(), io.StringIO()
    _printer(out, err, coloured=True).say("see 'a' at https://x.test")
    assert out.getvalue() == (
        f"{ESC}[1mgc{ESC}[0m: see {ESC}[34m'a'{ESC}[0m at "
        f"{ESC}[4;36mhttps://x.test{ESC}[0m\n"
    )


def test_printer_prints_the_green_done_marker_when_colour_is_on() -> None:
    """The printer hands `done` its own palette, so the marker is bold green."""
    out, err = io.StringIO(), io.StringIO()
    _printer(out, err, coloured=True).done()
    assert out.getvalue() == f"{ESC}[1mgc{ESC}[0m: {ESC}[1m{ESC}[32mdone{ESC}[0m\n"


def test_palette_for_detects_terminals_on_the_passed_streams(
    monkeypatch: pytest.MonkeyPatch, colours: None
) -> None:
    """The sink-aware resolver ignores sys streams and checks only the given sinks."""
    terminal = _Terminal()
    assert palette_for(terminal, io.StringIO()) == Palette(
        stdout_enabled=True, stderr_enabled=False
    )
    assert palette_for(io.StringIO(), terminal) == Palette(
        stdout_enabled=False, stderr_enabled=True
    )
    assert palette_for(io.StringIO(), io.StringIO()) == Palette(
        stdout_enabled=False, stderr_enabled=False
    )
    monkeypatch.setenv("FORCE_COLOR", "1")
    assert palette_for(io.StringIO(), io.StringIO()) == Palette(
        stdout_enabled=True, stderr_enabled=True
    )
    monkeypatch.setenv("NO_COLOR", "1")
    assert palette_for(terminal, terminal) == Palette(
        stdout_enabled=False, stderr_enabled=False
    )


def test_runtime_terminal_protocol_accepts_isatty_and_rejects_bare_sink(
    colours: None,
) -> None:
    """Terminal detection calls isatty on a matching sink and leaves a bare sink plain."""
    terminal = _Terminal()
    bare = _BareSink()
    assert palette_for(terminal, bare) == Palette(
        stdout_enabled=True, stderr_enabled=False
    )
    assert palette_for(bare, terminal) == Palette(
        stdout_enabled=False, stderr_enabled=True
    )
    assert palette_for(bare, bare) == Palette(
        stdout_enabled=False, stderr_enabled=False
    )
    assert bare.probed == []


def test_is_terminal_rejects_non_callable_isatty() -> None:
    """A sink whose ``isatty`` attribute is not callable is not a terminal."""
    assert _is_terminal(_NonCallableIsatty()) is False


def test_color_environment_fixture_isolates_ambient_flags(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ambient colour flags are cleared while an explicit test setenv still works."""
    for name in ("CLICOLOR_FORCE", "FORCE_COLOR", "NO_COLOR"):
        assert name not in os.environ
    monkeypatch.setenv("FORCE_COLOR", "1")
    clear_color_environment(monkeypatch)
    for name in ("CLICOLOR_FORCE", "FORCE_COLOR", "NO_COLOR"):
        assert name not in os.environ
    monkeypatch.setenv("FORCE_COLOR", "1")
    assert palette_for(io.StringIO(), io.StringIO()) == Palette(
        stdout_enabled=True, stderr_enabled=True
    )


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


@pytest.mark.parametrize(
    ("seconds", "expected"),
    (
        (0.0, "0s"),
        (38.4, "38s"),
        (59.9, "59s"),
        (60.0, "1m00s"),
        (278.0, "4m38s"),
        (3599.0, "59m59s"),
        (3600.0, "1h00m"),
        (5410.0, "1h30m"),
    ),
)
def test_duration_renders_a_compact_span(seconds: float, expected: str) -> None:
    """A span reads as seconds, minutes, or hours with zero-padded lower parts."""
    assert duration(seconds) == expected


def test_a_transient_line_is_rewritten_in_place() -> None:
    """Each transient write returns to column zero and erases what was there."""
    stream = _Terminal()
    row = "⠋ rebuild  2s  last output 1s ago  "
    for newest in ("building drv", "building next"):
        transient(
            stream,
            REBUILD,
            newest,
            paint=PLAIN,
            columns=80,
            glyphs=output.UTF8_GLYPHS,
            elapsed=2.0,
            age=1.0,
            frame=0,
        )
    clear_transient(stream)
    assert stream.getvalue() == (
        f"\r\x1b[K{row}building drv\r\x1b[K{row}building next\r\x1b[K"
    )


def test_a_long_transient_line_is_clipped_to_the_terminal() -> None:
    """A row wider than the terminal is shortened so it cannot wrap."""
    stream = _Terminal()
    transient(
        stream,
        REBUILD,
        "x" * 40,
        paint=PLAIN,
        columns=20,
        glyphs=output.UTF8_GLYPHS,
        elapsed=2.0,
        age=1.0,
        frame=0,
    )
    assert stream.getvalue() == "\r\x1b[K⠋ rebuild  2s  la..."


def test_a_redirected_stream_gets_no_escapes() -> None:
    """A sink that is not a terminal receives neither the row nor the erase."""
    stream = io.StringIO()
    transient(
        stream,
        REBUILD,
        "building drv",
        paint=PLAIN,
        columns=80,
        glyphs=output.UTF8_GLYPHS,
        elapsed=0.0,
        age=0.0,
        frame=0,
    )
    clear_transient(stream)
    assert stream.getvalue() == ""
