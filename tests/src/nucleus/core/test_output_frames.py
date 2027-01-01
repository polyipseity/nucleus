"""Golden-frame tests for the rich console formatters in ``nucleus.core.output``."""

import io
import os
from typing import override

import pytest

from nucleus.core import output
from nucleus.core.identity import Identity

"""Public API of this test module (empty)."""
__all__ = ()

"""The stage identity the header and result lines name."""
_PREFLIGHT = Identity("preflight", "preflight")

"""The stage display name the progress row carries."""
_REBUILD = "rebuild"

"""The step identity the failed result names."""
_JELLYFIN = Identity("jellyfin", "jellyfin")

"""A palette that colours both streams."""
_COLOUR = output.Palette(stdout_enabled=True, stderr_enabled=True)

"""A palette that carries no escape on either stream."""
_PLAIN = output.Palette(stdout_enabled=False, stderr_enabled=False)


def _colour_palette() -> output.Palette:
    """Return a palette that colours both streams."""
    return _COLOUR


class _Tty(io.StringIO):
    """A text buffer that reports itself as a terminal."""

    @override
    def isatty(self) -> bool:
        """Claim to be a terminal."""
        return True


class _Cp1252(io.StringIO):
    """A sink whose encoding cannot carry the box-drawing or tick glyphs."""

    encoding = "cp1252"


class _Utf8(io.StringIO):
    """A sink whose encoding carries every glyph."""

    encoding = "utf-8"


def _frame(paint: output.Palette, *, columns: int, glyphs: output.Glyphs) -> str:
    """Return one scripted console frame built from the shared formatters."""
    lines = (
        output.format_rule(
            _PREFLIGHT.name, paint=paint, columns=columns, glyphs=glyphs
        ),
        output.format_stream_line("preflight", "checking disk space", paint),
        output.format_progress(
            _REBUILD,
            elapsed=120.0,
            age=13.0,
            newest="",
            frame=0,
            paint=paint,
            glyphs=glyphs,
            columns=columns,
        ),
        output.format_result(
            _PREFLIGHT, ok=True, elapsed=77.0, paint=paint, glyphs=glyphs
        ),
        output.format_result(
            _JELLYFIN,
            ok=False,
            elapsed=0.0,
            detail="cannot sign in as operator",
            paint=paint,
            glyphs=glyphs,
        ),
        output.format_rule(
            "manual: steps apply cannot run",
            paint=paint,
            columns=columns,
            glyphs=glyphs,
        ),
        output.format_rule(
            "end of manual", paint=paint, columns=columns, glyphs=glyphs
        ),
    )
    return "".join(f"{line}\n" for line in lines)


"""The exact 80-column colour frame, escapes included."""
_EXPECTED_COLOUR = (
    "\x1b[1m\x1b[36m━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ preflight"
    " ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\x1b[0m\n"
    "\x1b[1m\x1b[36mpreflight\x1b[0m: \x1b[2mchecking disk space\x1b[0m\n"
    "\x1b[2m⠋\x1b[0m \x1b[1m\x1b[36mrebuild\x1b[0m"
    "\x1b[2m  2m00s  last output 13s ago\x1b[0m\n"
    "\x1b[32m✓\x1b[0m \x1b[1m\x1b[32mpreflight\x1b[0m done in 1m17s\n"
    "\x1b[31m✗\x1b[0m \x1b[1m\x1b[31mjellyfin\x1b[0m cannot sign in as operator\n"
    "\x1b[1m\x1b[36m━━━━━━━━━━━━━━━━━━━━━━━━ manual: steps apply cannot run"
    " ━━━━━━━━━━━━━━━━━━━━━━━━\x1b[0m\n"
    "\x1b[1m\x1b[36m━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ end of manual"
    " ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\x1b[0m\n"
)

"""The exact 80-column plain frame, with no escapes."""
_EXPECTED_PLAIN = (
    "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ preflight"
    " ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
    "preflight: checking disk space\n"
    "⠋ rebuild  2m00s  last output 13s ago\n"
    "✓ preflight done in 1m17s\n"
    "✗ jellyfin cannot sign in as operator\n"
    "━━━━━━━━━━━━━━━━━━━━━━━━ manual: steps apply cannot run"
    " ━━━━━━━━━━━━━━━━━━━━━━━━\n"
    "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ end of manual"
    " ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
)

"""The exact 40-column plain frame."""
_EXPECTED_40 = (
    "━━━━━━━━━━━━━━ preflight ━━━━━━━━━━━━━━━\n"
    "preflight: checking disk space\n"
    "⠋ rebuild  2m00s  last output 13s ago\n"
    "✓ preflight done in 1m17s\n"
    "✗ jellyfin cannot sign in as operator\n"
    "━━━━ manual: steps apply cannot run ━━━━\n"
    "━━━━━━━━━━━━ end of manual ━━━━━━━━━━━━━\n"
)

"""The exact 80-column ASCII-glyph frame."""
_EXPECTED_ASCII = (
    "---------------------------------- preflight"
    " -----------------------------------\n"
    "preflight: checking disk space\n"
    "| rebuild  2m00s  last output 13s ago\n"
    "+ preflight done in 1m17s\n"
    "x jellyfin cannot sign in as operator\n"
    "------------------------ manual: steps apply cannot run"
    " ------------------------\n"
    "-------------------------------- end of manual"
    " ---------------------------------\n"
)


def test_the_colour_frame_renders_exact_escapes() -> None:
    """The colour frame keeps every label bold and coloured, escapes included."""
    assert _frame(_COLOUR, columns=80, glyphs=output.UTF8_GLYPHS) == _EXPECTED_COLOUR


def test_the_plain_frame_renders_no_escapes() -> None:
    """A disabled palette renders the same layout with no escape bytes."""
    assert _frame(_PLAIN, columns=80, glyphs=output.UTF8_GLYPHS) == _EXPECTED_PLAIN


def test_the_forty_column_frame_keeps_the_layout_within_the_width() -> None:
    """Every 40-column line stays inside the column bound with no escape bytes."""
    assert _frame(_PLAIN, columns=40, glyphs=output.UTF8_GLYPHS) == _EXPECTED_40


def test_the_ascii_frame_uses_only_ascii_glyphs() -> None:
    """The ASCII glyph set replaces every rule, tick, cross, and spinner."""
    assert _frame(_PLAIN, columns=80, glyphs=output.ASCII_GLYPHS) == _EXPECTED_ASCII


def test_glyphs_for_falls_back_for_a_cp1252_sink() -> None:
    """A sink whose encoding cannot carry the UTF-8 glyphs gets the ASCII set."""
    assert output.glyphs_for(_Cp1252()) is output.ASCII_GLYPHS


def test_glyphs_for_keeps_utf8_for_a_utf8_sink() -> None:
    """A sink that can encode the UTF-8 glyphs keeps them."""
    assert output.glyphs_for(_Utf8()) is output.UTF8_GLYPHS


def test_glyphs_for_keeps_utf8_for_a_sink_without_an_encoding() -> None:
    """An in-memory sink records text as text, so it keeps the UTF-8 glyphs."""
    assert output.glyphs_for(io.StringIO()) is output.UTF8_GLYPHS


def test_terminal_columns_is_eighty_for_a_redirected_sink() -> None:
    """A sink that is not a terminal always reports the fixed 80 columns."""
    assert output.terminal_columns(io.StringIO()) == 80


@pytest.mark.parametrize(
    ("reported", "expected"),
    ((20, 40), (100, 100), (200, 160)),
)
def test_terminal_columns_clamps_the_reported_width(
    monkeypatch: pytest.MonkeyPatch, reported: int, expected: int
) -> None:
    """A terminal width below 40 or above 160 clamps to the bound."""
    monkeypatch.setattr(
        output.shutil,
        "get_terminal_size",
        lambda _fallback: os.terminal_size((reported, 24)),
    )
    assert output.terminal_columns(_Tty()) == expected


def test_progress_clips_the_newest_line_at_the_columns() -> None:
    """A long newest line is clipped so the row never wraps past the columns."""
    row = output.format_progress(
        _REBUILD,
        elapsed=120.0,
        age=13.0,
        newest="x" * 100,
        frame=0,
        paint=_PLAIN,
        glyphs=output.UTF8_GLYPHS,
        columns=40,
    )
    assert len(row) == 40
    assert row.endswith("...")
    assert row.startswith("⠋ rebuild  2m00s  last output 13s ago")


def test_the_newest_text_is_not_dim_while_elapsed_and_age_are_dim() -> None:
    """Only the elapsed time and the age cell are dim, never the newest text."""
    row = output.format_progress(
        "switch configuration",
        elapsed=120.0,
        age=13.0,
        newest="copying path '/nix/store/x'",
        frame=0,
        paint=_colour_palette(),
        glyphs=output.UTF8_GLYPHS,
        columns=200,
    )
    assert "\x1b[2m  2m00s  last output 13s ago\x1b[0m" in row
    assert "\x1b[2m  copying path" not in row
    assert "  copying path '/nix/store/x'" in row


def test_progress_reports_no_output_yet_when_the_age_is_missing() -> None:
    """A row with no child output names that fact instead of an age."""
    row = output.format_progress(
        _REBUILD,
        elapsed=120.0,
        age=None,
        newest="",
        frame=0,
        paint=_PLAIN,
        glyphs=output.UTF8_GLYPHS,
        columns=80,
    )
    assert row == "⠋ rebuild  2m00s  no output yet"


def test_the_progress_row_keeps_the_bold_label() -> None:
    """The transient row renders the identity through the shared progress formatter."""
    fake_tty = _Tty()
    output.transient(
        fake_tty,
        _REBUILD,
        "copying path '…'",
        elapsed=120.0,
        age=13.0,
        frame=0,
        paint=_COLOUR,
        columns=80,
        glyphs=output.UTF8_GLYPHS,
    )
    written = fake_tty.getvalue()
    assert written.startswith("\r\x1b[K")
    assert "\x1b[1m\x1b[36mrebuild\x1b[0m" in written
    assert "rebuild: copying path '…'" not in written


def test_clear_transient_erases_the_line_positionally() -> None:
    """The erase helper takes the sink positionally and erases the whole line."""
    fake_tty = _Tty()
    output.clear_transient(fake_tty)
    assert fake_tty.getvalue() == "\r\x1b[K"


def test_progress_advances_the_spinner_frame() -> None:
    """A later frame index advances through the glyph set's spinner."""
    row = output.format_progress(
        _REBUILD,
        elapsed=2.0,
        age=1.0,
        newest="",
        frame=1,
        paint=_PLAIN,
        glyphs=output.UTF8_GLYPHS,
        columns=80,
    )
    assert row.startswith("⠙ rebuild")
