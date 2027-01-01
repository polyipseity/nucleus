"""F1 console output: the line grammar, the printers, and the colour rules.

This module is the one owner of the grammar, the SGR codes, the detection order,
and the usage block. :class:`Printer` is that vocabulary bound to one command, so
a caller writes lines without repeating the label or the two streams. The rules
themselves are in ``.agents/instructions/output-handling.instructions.md``.
"""

import os
import re
import shutil
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import NoReturn, Protocol, TextIO, cast, runtime_checkable

from nucleus.core import jsonio
from nucleus.core.jsonio import JSON

"""Public API of this module."""
__all__ = (
    "Level",
    "Palette",
    "Printer",
    "Style",
    "clear_transient",
    "command_label",
    "duration",
    "emit",
    "format_done",
    "format_message",
    "format_stream_line",
    "format_usage",
    "palette",
    "palette_for",
    "transient",
    "write_json",
    "write_text",
)


class Style(StrEnum):
    """One text attribute an F1 line may carry."""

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
    """One F1 level a line may carry."""

    NOTICE = "notice"
    ERROR = "error"
    WARNING = "warning"
    DRY_RUN = "dry_run"


"""The escape byte that opens and closes every SGR sequence."""
_ESC = "\x1b"

"""The escape that erases from the cursor to the end of the line."""
_ERASE_LINE = "\x1b[K"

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

"""The colour each level marker takes."""
_LEVEL_STYLE: Mapping[Level, Style] = MappingProxyType(
    {
        Level.DRY_RUN: Style.MAGENTA,
        Level.ERROR: Style.RED,
        Level.NOTICE: Style.BLUE,
        Level.WARNING: Style.YELLOW,
    }
)

"""The text each level paints; the two that read as labels are bracketed."""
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

"""The script suffix ``command_label`` strips."""
_SCRIPT_SUFFIX = ".sh"

"""The command prefix ``command_label`` strips."""
_COMMAND_PREFIX = "nucleus-"

"""The word that lets one printer call override the label for its own line."""
_LABEL_FLAG = "-l"

"""The marker the closing ``done`` line paints after the label."""
_DONE_MARKER = "done"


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
    """Detect the colour state of this process from its environment and streams.

    A non-empty ``NO_COLOR`` disables both streams, then ``CLICOLOR_FORCE`` or a
    non-zero ``FORCE_COLOR`` enables both, then each stream is enabled only when
    it is a terminal and ``TERM`` is not ``dumb``.
    """
    return palette_for(sys.stdout, sys.stderr)


def palette_for(stdout: object, stderr: object) -> Palette:
    """Detect colour for explicit ``stdout`` and ``stderr`` destination sinks.

    The environment rules are the same as :func:`palette`; terminal detection
    reads the passed sinks instead of this process's streams.
    """
    if bool(os.environ.get("NO_COLOR")):
        return Palette(stdout_enabled=False, stderr_enabled=False)
    force_color = os.environ.get("FORCE_COLOR")
    if bool(os.environ.get("CLICOLOR_FORCE")) or (
        bool(force_color) and force_color != "0"
    ):
        return Palette(stdout_enabled=True, stderr_enabled=True)
    if os.environ.get("TERM") == "dumb":
        return Palette(stdout_enabled=False, stderr_enabled=False)
    return Palette(
        stdout_enabled=_is_terminal(stdout),
        stderr_enabled=_is_terminal(stderr),
    )


@runtime_checkable
class _TerminalSink(Protocol):
    """A sink that can report whether it is attached to a terminal."""

    def isatty(self) -> bool:
        """Return whether this sink is a terminal."""
        ...


def _is_terminal(stream: object) -> bool:
    """Return whether ``stream`` reports itself as a terminal.

    A sink without ``isatty`` or with a non-callable ``isatty`` is not a
    terminal, so it stays plain.
    """
    if not isinstance(stream, _TerminalSink):
        return False
    isatty = getattr(stream, "isatty", None)
    if not callable(isatty):
        return False
    return bool(isatty())


def _terminal_width() -> int:
    """Return this process's terminal width in columns, or 80 when unknown."""
    return shutil.get_terminal_size((80, 24)).columns


def duration(seconds: float) -> str:
    """Render a span as a compact human duration such as 4m38s or 38s."""
    total = int(seconds)
    if total < 60:
        return f"{total}s"
    if total < 3600:
        return f"{total // 60}m{total % 60:02d}s"
    return f"{total // 3600}h{total % 3600 // 60:02d}m"


def transient(text: str, *, stream: TextIO) -> None:
    """Rewrite the one transient console line, or write nothing when redirected."""
    if not _is_terminal(stream):
        return
    width = _terminal_width()
    clipped = text if len(text) <= width - 1 else text[: width - 4] + "..."
    write_text(stream, f"\r{_ERASE_LINE}{clipped}")


def clear_transient(*, stream: TextIO) -> None:
    """Erase the transient console line, or write nothing when redirected."""
    if not _is_terminal(stream):
        return
    write_text(stream, f"\r{_ERASE_LINE}")


def write_text(stream: TextIO, text: str) -> None:
    """Write ``text`` to ``stream``, replacing what the stream cannot encode.

    WHY not ``stream.write`` alone: child output is decoded as UTF-8 with
    replacement, so one undecodable byte arrives as U+FFFD, and the console may
    encode as cp1252 on Windows or as ascii under ``LANG=C``. Neither that byte
    nor a check mark can be encoded back, and the strict write raises instead,
    ending a run that had already done its work. Replacement is the policy the
    capture already applies, so the console loses only the glyph.
    """
    encoding = getattr(stream, "encoding", None)
    if not isinstance(encoding, str):
        # WHY a missing encoding is not a failure: an in-memory sink records text
        # as text, so it carries nothing to narrow and nothing to lose.
        stream.write(text)
    else:
        stream.write(text.encode(encoding, errors="replace").decode(encoding))
    stream.flush()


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
    with a space. An empty command omits the ``<command>:`` prefix. Styles follow
    the palette of the stream ``level`` selects, so a line for stderr stays plain
    when only stdout colour is enabled. The message takes the semantic pass:
    single-quoted spans blue and URLs underline-cyan.
    """
    active = paint if paint is not None else palette()
    enabled = (
        active.stderr_enabled if level in _STDERR_LEVELS else active.stdout_enabled
    )
    parts: list[str] = []
    if timestamp is not None:
        parts.append(f"{_paint(enabled, Style.DIM, timestamp)} ")
    if command:
        parts.append(f"{_paint(enabled, Style.BOLD, command)}: ")
    if level is not None:
        marker = _paint_emphatic(enabled, _LEVEL_STYLE[level], _LEVEL_MARKER[level])
        parts.append(f"{marker}{': ' if level in _COLON_MARKERS else ' '}")
    parts.append(_highlight(enabled, message))
    return "".join(parts)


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
    write_text(
        stream, format_message(command, message, level=level, paint=palette) + "\n"
    )


def format_stream_line(label: str, text: str, palette: Palette) -> str:
    """Return one streamed child line: a bold label and the child's text.

    A line whose text opens with ``error: `` or ``warning: `` takes that level's
    marker style while keeping the exact plain wording, and every other line
    takes the semantic pass of :func:`format_message`. An empty child line ends
    with the label and its colon only.
    """
    if not text:
        return f"{_paint(palette.stdout_enabled, Style.BOLD, label)}:"
    level, message = _stream_level(text)
    return format_message(label, message, level=level, paint=palette)


def format_done(command: str, *, paint: Palette | None = None) -> str:
    """Return the closing ``done`` line: a bold label, then a bold green ``done``.

    ``done`` is not a level: it prints no message and no separator, so the
    marker is the whole line after ``<command>: ``. An empty command prints the
    marker alone, with no label and no colon.
    """
    active = paint if paint is not None else palette()
    marker = _paint_emphatic(active.stdout_enabled, Style.GREEN, _DONE_MARKER)
    if not command:
        return marker
    label = _paint(active.stdout_enabled, Style.BOLD, command)
    return f"{label}: {marker}"


def format_usage(name: str, options: str = "", detail: str | None = None) -> str:
    """Return the usage block: one line, then one detail line.

    ``usage: <name> <options>`` comes from one format string, so an empty option
    string ends the line with a single trailing space, and only the first extra
    argument becomes a detail line, indented by two spaces. Usage text carries no
    ``<command>:`` prefix.
    """
    first = f"usage: {name} {options}\n"
    if detail is None:
        return first
    return f"{first}  {detail}\n"


def command_label(path: str) -> str:
    """Return the F1 label a script path implies: the basename, minus its prefixes.

    The default label comes from the script path by dropping the directory, a
    ``.sh`` suffix, and the ``nucleus-`` command prefix. A caller can also pass
    the label in, so a wrapper or a test can name the command without renaming
    its file, and no environment variable is consulted.
    """
    name = os.path.basename(path).removesuffix(_SCRIPT_SUFFIX)
    return name.removeprefix(_COMMAND_PREFIX)


@dataclass(frozen=True, slots=True)
class Printer:
    """One command's F1 printers, bound to the label and the streams of one run.

    ``command`` is the label every line carries unless a call overrides it,
    ``palette`` decides which stream may carry escapes, and the two streams are
    where the lines go. ``error`` and ``warn`` write to ``stderr`` and the rest to
    ``stdout``; ``error`` returns status 1, and ``die`` reports and then exits
    with it.
    """

    command: str
    palette: Palette
    stdout: TextIO
    stderr: TextIO

    def say(self, *words: str, label: str | None = None) -> None:
        """Write one unlevelled line to stdout."""
        self._write(None, words, label)

    def error(self, *words: str, label: str | None = None) -> int:
        """Write one ``error`` line to stderr and return status 1."""
        self._write(Level.ERROR, words, label)
        return 1

    def warn(self, *words: str, label: str | None = None) -> None:
        """Write one ``warning`` line to stderr and continue."""
        self._write(Level.WARNING, words, label)

    def dry_run(self, *words: str, label: str | None = None) -> None:
        """Write one ``[dry-run]`` line to stdout."""
        self._write(Level.DRY_RUN, words, label)

    def notice(self, *words: str, label: str | None = None) -> None:
        """Write one ``[notice]`` line to stdout."""
        self._write(Level.NOTICE, words, label)

    def done(self, *words: str, label: str | None = None) -> None:
        """Write the closing ``done`` line, which carries no message.

        A ``--label`` pair is read and nothing of the words after it is printed,
        so the words resolve the label and are then dropped.
        """
        resolved, _message = _parse_call(words, label)
        self.stdout.write(format_done(self._label(resolved), paint=self.palette) + "\n")
        self.stdout.flush()

    def die(self, *words: str, label: str | None = None) -> NoReturn:
        """Write one ``error`` line to stderr and exit with status 1.

        Raises:
            SystemExit: Always, with status 1.
        """
        self.error(*words, label=label)
        raise SystemExit(1)

    def _label(self, resolved: str | None) -> str:
        """Return ``resolved`` when a call named a label, and the command otherwise."""
        return self.command if resolved is None else resolved

    def _write(
        self, level: Level | None, words: Sequence[str], label: str | None
    ) -> None:
        """Write one line at ``level`` under the label the call names or the command."""
        resolved, message = _parse_call(words, label)
        emit(
            self._label(resolved),
            message,
            level=level,
            palette=self.palette,
            stdout=self.stdout,
            stderr=self.stderr,
        )


def _parse_call(words: Sequence[str], label: str | None) -> tuple[str | None, str]:
    """Return the label and the message one printer call names.

    A printer call may name its label as an optional leading ``-l <label>`` pair
    and the remaining arguments are joined with a single space, so ``say -l ai a b``
    prints one line reading ``ai: a b``. ``label`` is the keyword spelling of
    that pair; naming the label both ways is a caller mistake, not a precedence
    question, so it raises instead of picking one.

    Raises:
        ValueError: When a call gives both a ``-l`` pair and ``label=``.
    """
    if tuple(words[:1]) != (_LABEL_FLAG,):
        return label, " ".join(words)
    if label is not None:
        raise ValueError("give the label as a -l pair or as label=, not both")
    return (words[1] if len(words) > 1 else ""), " ".join(words[2:])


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


def _stream_level(text: str) -> tuple[Level | None, str]:
    """Return the level a streamed line's opening word names and its message."""
    for prefix, level in (
        ("error: ", Level.ERROR),
        ("warning: ", Level.WARNING),
    ):
        if text.startswith(prefix):
            return level, text.removeprefix(prefix)
    return None, text


def _paint(enabled: bool, style: Style, text: str) -> str:
    """Wrap ``text`` in the escape for ``style``, or return it plain when colour is off."""
    if not enabled:
        return text
    return f"{_ESC}[{_SGR[style]}m{text}{_ESC}[{_SGR[Style.RESET]}m"


def _highlight(enabled: bool, text: str) -> str:
    """Colour a message's quoted spans blue and its URLs underline-cyan.

    The quote pass runs first, so a URL inside quotes still reads as a URL, and
    a disabled stream returns the text unchanged.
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
