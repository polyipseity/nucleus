"""F1 console output: the line grammar and the per-stream colour rules.

The grammar, the SGR codes, and the detection order mirror ``_nuc_color_init``
and the ``say``/``error``/``warn``/``dry_run``/``notice`` helpers in
``src/scripts/lib/lib.sh``.
"""

import os
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import TextIO, cast

from nucleus.core import jsonio
from nucleus.core.jsonio import JSON

"""Public API of this module."""
__all__ = (
    "Level",
    "Palette",
    "Style",
    "emit",
    "format_message",
    "format_section",
    "format_step_marker",
    "palette",
    "write_json",
)


class Style(StrEnum):
    """A text attribute, named as ``lib.sh`` names its escape variable."""

    BOLD = "bold"
    RED = "red"
    GREEN = "green"
    YELLOW = "yellow"
    MAGENTA = "magenta"
    CYAN = "cyan"
    BLUE = "blue"
    UNDERLINE = "underline"
    ULCYAN = "ulcyan"
    DIM = "dim"
    RESET = "reset"


class Level(StrEnum):
    """An F1 level, named as ``lib.sh`` names its helper."""

    NOTICE = "notice"
    ERROR = "error"
    WARNING = "warning"
    DRY_RUN = "dry_run"


"""The escape byte that opens and closes every SGR sequence."""
_ESC = "\x1b"

"""The SGR parameters sent as ``ESC [ <code> m`` for each attribute."""
_SGR: Mapping[Style, str] = MappingProxyType(
    {
        Style.BLUE: "34",
        Style.BOLD: "1",
        Style.CYAN: "36",
        Style.DIM: "2",
        Style.GREEN: "32",
        Style.MAGENTA: "35",
        Style.RED: "31",
        Style.RESET: "0",
        Style.ULCYAN: "4;36",
        Style.UNDERLINE: "4",
        Style.YELLOW: "33",
    }
)

"""The colour each level marker takes, as the matching ``lib.sh`` helper writes it."""
_LEVEL_STYLE: Mapping[Level, Style] = MappingProxyType(
    {
        Level.DRY_RUN: Style.MAGENTA,
        Level.ERROR: Style.RED,
        Level.NOTICE: Style.BLUE,
        Level.WARNING: Style.YELLOW,
    }
)

"""The text each level paints, bracketed where ``lib.sh`` brackets it."""
_LEVEL_MARKER: Mapping[Level, str] = MappingProxyType(
    {
        Level.DRY_RUN: "[dry-run]",
        Level.ERROR: "error",
        Level.NOTICE: "[notice]",
        Level.WARNING: "warning",
    }
)

"""The levels whose marker takes a colon; the bracketed ones take a space."""
_COLON_MARKERS: frozenset[Level] = frozenset({Level.ERROR, Level.WARNING})

"""The levels that go to stderr; every other line, including an unlevelled one, goes to stdout."""
_STDERR_LEVELS: frozenset[Level] = frozenset({Level.ERROR, Level.WARNING})

"""A single-quoted span, which the semantic pass colours blue."""
_QUOTED = re.compile(r"'[^']*'")

"""A bare URL, which the semantic pass colours underline-cyan."""
_URL = re.compile(r"https?://[^\s'\"]*")


@dataclass(frozen=True, slots=True)
class Palette:
    """Whether each stream may carry ANSI escapes."""

    stdout_enabled: bool
    stderr_enabled: bool

    def paint(self, style: Style, text: str) -> str:
        """Return ``text`` in ``style`` for stdout, plain when stdout colour is off."""
        return _paint(self.stdout_enabled, style, text)

    def paint_stderr(self, style: Style, text: str) -> str:
        """Return ``text`` in ``style`` for stderr, plain when stderr colour is off."""
        return _paint(self.stderr_enabled, style, text)


def palette() -> Palette:
    """Detect the colour state of this process, in the order ``_nuc_color_init`` uses.

    A non-empty ``NO_COLOR`` disables both streams, then ``CLICOLOR_FORCE`` or a
    non-zero ``FORCE_COLOR`` enables both, then each stream is enabled only when
    it is a terminal and ``TERM`` is not ``dumb``.
    """
    if os.environ.get("NO_COLOR"):
        return Palette(stdout_enabled=False, stderr_enabled=False)
    force_color = os.environ.get("FORCE_COLOR")
    if os.environ.get("CLICOLOR_FORCE") or (bool(force_color) and force_color != "0"):
        return Palette(stdout_enabled=True, stderr_enabled=True)
    if os.environ.get("TERM") == "dumb":
        return Palette(stdout_enabled=False, stderr_enabled=False)
    return Palette(
        stdout_enabled=sys.stdout.isatty(),
        stderr_enabled=sys.stderr.isatty(),
    )


def format_message(
    command: str,
    message: str,
    *,
    level: Level | None = None,
    timestamp: str | None = None,
    paint: Palette | None = None,
) -> str:
    """Return one F1 line: ``[<timestamp> ]<command>: [<level> ]<message>``.

    The command and the level marker are bold, the marker also coloured; an
    error and a warning follow the marker with a colon, a notice and a dry run
    with a space, exactly as ``lib.sh`` writes them. Styles follow the palette
    of the stream ``level`` selects, so a line for stderr stays plain when only
    stdout colour is enabled. The message takes the semantic pass: single-quoted
    spans blue and URLs underline-cyan, as ``_nuc_semantic_color`` colours them.
    """
    active = paint if paint is not None else palette()
    enabled = (
        active.stderr_enabled if level in _STDERR_LEVELS else active.stdout_enabled
    )
    parts: list[str] = []
    if timestamp is not None:
        parts.append(f"{_paint(enabled, Style.DIM, timestamp)} ")
    parts.append(f"{_paint(enabled, Style.BOLD, command)}: ")
    if level is not None:
        marker = _paint_emphatic(enabled, _LEVEL_STYLE[level], _LEVEL_MARKER[level])
        parts.append(f"{marker}{': ' if level in _COLON_MARKERS else ' '}")
    parts.append(_highlight(enabled, message))
    return "".join(parts)


def format_section(title: str, *, paint: Palette | None = None) -> str:
    """Return one F3 header: a bold cyan ``=== <title> ===`` with no prefix.

    This mirrors ``section`` in ``src/scripts/lib/lib.sh`` byte for byte: bold
    and cyan open the line as two escapes, and one reset closes it.
    """
    active = paint if paint is not None else palette()
    return _paint_emphatic(active.stdout_enabled, Style.CYAN, f"=== {title} ===")


def format_step_marker(
    number: int, content: str, *, paint: Palette | None = None
) -> str:
    """Return one F2 line: a dim ``[step NN]`` marker then a space and ``content``.

    The number is zero-padded to two digits, and the content stays plain, as the
    step runner in ``src/scripts/lib/step-runner.sh`` writes its marker prefix.
    """
    active = paint if paint is not None else palette()
    marker = _paint(active.stdout_enabled, Style.DIM, f"[step {number:02d}]")
    return f"{marker} {content}"


def emit(
    command: str,
    message: str,
    *,
    level: Level | None = None,
    palette: Palette,
    stdout: TextIO,
    stderr: TextIO,
) -> None:
    """Write one F1 line to stderr for errors and warnings, and to stdout otherwise."""
    stream = stderr if level in _STDERR_LEVELS else stdout
    stream.write(format_message(command, message, level=level, paint=palette) + "\n")


def write_json(stdout: TextIO, value: JSON, *, version: int = 1) -> None:
    """Write one JSON object carrying ``version``: merged into a mapping, or beside the value."""
    payload: JSON
    if isinstance(value, Mapping):
        # WHY: narrowing the recursive `JSON` alias drops the type arguments of
        # its `Mapping` member, so restore what `isinstance` just proved.
        payload = {**cast("Mapping[str, JSON]", value), "version": version}
    else:
        payload = {"result": value, "version": version}
    stdout.write(jsonio.dumps(payload))


def _paint(enabled: bool, style: Style, text: str) -> str:
    """Wrap ``text`` in the escape for ``style``, or return it plain when colour is off."""
    if not enabled:
        return text
    return f"{_ESC}[{_SGR[style]}m{text}{_ESC}[{_SGR[Style.RESET]}m"


def _highlight(enabled: bool, text: str) -> str:
    """Colour a message's quoted spans blue and its URLs underline-cyan.

    The quote pass runs first, so a URL inside quotes still reads as a URL, and
    a disabled stream returns the text byte-identically, exactly as
    ``_nuc_semantic_color`` in ``src/scripts/lib/lib.sh`` does.
    """
    if not enabled:
        return text
    quoted = _QUOTED.sub(lambda match: _paint(True, Style.BLUE, match.group()), text)
    return _URL.sub(lambda match: _paint(True, Style.ULCYAN, match.group()), quoted)


def _paint_emphatic(enabled: bool, style: Style, text: str) -> str:
    """Wrap ``text`` bold and ``style``-coloured as one span, as the level markers read."""
    if not enabled:
        return text
    return (
        f"{_ESC}[{_SGR[Style.BOLD]}m"
        f"{_ESC}[{_SGR[style]}m{text}{_ESC}[{_SGR[Style.RESET]}m"
    )
