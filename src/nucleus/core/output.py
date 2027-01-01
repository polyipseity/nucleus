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
import threading
import weakref
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import NoReturn, Protocol, TextIO, cast, runtime_checkable

from nucleus.core import jsonio
from nucleus.core.identity import Identity
from nucleus.core.jsonio import JSON

"""Public API of this module."""
__all__ = (
    "ASCII_GLYPHS",
    "SPINNER_HZ",
    "UTF8_GLYPHS",
    "Glyphs",
    "Level",
    "Palette",
    "Printer",
    "Style",
    "clear_transient",
    "command_label",
    "duration",
    "emit",
    "format_done",
    "format_integration_line",
    "format_message",
    "format_progress",
    "format_result",
    "format_rule",
    "format_stream_line",
    "format_usage",
    "glyphs_for",
    "has_transient",
    "integration_label",
    "palette",
    "palette_for",
    "result_duration",
    "terminal_columns",
    "transient",
    "write_json",
    "write_line",
    "write_rule",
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

"""The owner token a provisioned integration line carries ahead of its label."""
_OWNER_TOKEN = "nucleus"

"""The column count a sink that is not a terminal reports."""
_DEFAULT_COLUMNS = 80

"""The narrowest terminal column count a rendered row fits."""
_MIN_COLUMNS = 40

"""The widest terminal column count a rendered row uses."""
_MAX_COLUMNS = 160

"""How many spinner frames one second of progress advances."""
SPINNER_HZ = 8.0

"""The streams that currently show a transient row."""
_ROWS: weakref.WeakSet[TextIO] = weakref.WeakSet()

"""The lock that keeps the transient-row set safe across reader threads."""
_ROWS_LOCK = threading.Lock()


@dataclass(frozen=True, slots=True)
class Glyphs:
    """The glyphs one sink can carry for rules, results, and the progress spinner."""

    rule: str
    tick: str
    cross: str
    spinner: tuple[str, ...]
    dim_frame: bool


"""The rich glyph set for a sink that can encode the box-drawing and tick marks."""
UTF8_GLYPHS = Glyphs(
    rule="━",
    tick="✓",
    cross="✗",
    spinner=("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"),
    dim_frame=True,
)

"""The ASCII glyph set for a sink whose encoding cannot carry the rich glyphs."""
ASCII_GLYPHS = Glyphs(
    rule="-",
    tick="+",
    cross="x",
    spinner=("|", "/", "-", "\\"),
    dim_frame=False,
)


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


def terminal_columns(stream: TextIO) -> int:
    """Return the usable column count of ``stream``, clamped to 40 through 160."""
    if not _is_terminal(stream):
        return _DEFAULT_COLUMNS
    width = shutil.get_terminal_size((_DEFAULT_COLUMNS, 24)).columns
    return max(_MIN_COLUMNS, min(_MAX_COLUMNS, width))


def glyphs_for(stream: TextIO) -> Glyphs:
    """Return the glyph set ``stream`` can encode, falling back to ASCII."""
    encoding = getattr(stream, "encoding", None)
    if not isinstance(encoding, str):
        return UTF8_GLYPHS
    probe = (
        UTF8_GLYPHS.rule + UTF8_GLYPHS.tick + UTF8_GLYPHS.cross + UTF8_GLYPHS.spinner[0]
    )
    try:
        probe.encode(encoding)
    except UnicodeEncodeError:
        return ASCII_GLYPHS
    return UTF8_GLYPHS


def duration(seconds: float) -> str:
    """Render a span as a compact human duration such as 4m38s or 38s."""
    total = int(seconds)
    if total < 60:
        return f"{total}s"
    if total < 3600:
        return f"{total // 60}m{total % 60:02d}s"
    return f"{total // 3600}h{total % 3600 // 60:02d}m"


def result_duration(seconds: float) -> str:
    """Render a result line's span: one decimal below a minute, then :func:`duration`.

    WHY the tenth below a minute: a step that finishes in one second still shows
    a measured time instead of the same ``0s`` every short step would print.
    """
    if seconds < 60:
        return f"{seconds:.1f}s"
    return duration(seconds)


def transient(
    stream: TextIO,
    name: str,
    text: str,
    *,
    paint: Palette,
    columns: int,
    glyphs: Glyphs,
    elapsed: float,
    age: float | None,
    frame: int,
) -> None:
    """Rewrite the one transient console row for ``name`` when ``stream`` is a terminal."""
    if not _is_terminal(stream):
        return
    row = format_progress(
        name,
        elapsed=elapsed,
        age=age,
        newest=text,
        frame=frame,
        paint=paint,
        glyphs=glyphs,
        columns=columns,
    )
    write_text(stream, f"\r{_ERASE_LINE}{row}")
    _track_row(stream)


def clear_transient(stream: TextIO) -> None:
    """Erase the transient console line and forget it, or write nothing when redirected."""
    _forget_row(stream)
    if not _is_terminal(stream):
        return
    write_text(stream, f"\r{_ERASE_LINE}")


def has_transient(stream: TextIO) -> bool:
    """Return whether ``stream`` currently shows a transient row."""
    with _ROWS_LOCK:
        return stream in _ROWS


def write_line(stream: TextIO, text: str) -> None:
    """Erase ``stream``'s transient row when one is shown, then write ``text``."""
    if has_transient(stream):
        clear_transient(stream)
    write_text(stream, text)


def write_rule(
    stream: TextIO,
    identity: Identity,
    text: str | None = None,
    *,
    paint: Palette,
) -> None:
    """Write one full-width rule on ``stream`` framing ``identity``.

    An absent ``text`` writes the bare identity name, the rule that opens a phase;
    a non-empty ``text`` reads as ``<identity.name>: <text>``; an empty ``text``
    writes the closing ``end of <identity.name>`` rule. A non-terminal stream keeps
    the 80-column width so a captured log carries the same frame.
    """
    if text is None:
        heading = identity.name
    elif text:
        heading = f"{identity.name}: {text}"
    else:
        heading = f"end of {identity.name}"
    write_line(
        stream,
        format_rule(
            heading,
            paint=paint,
            columns=terminal_columns(stream),
            glyphs=glyphs_for(stream),
        )
        + "\n",
    )


def _track_row(stream: TextIO) -> None:
    """Record that ``stream`` now shows a transient row."""
    with _ROWS_LOCK:
        _ROWS.add(stream)


def _forget_row(stream: TextIO) -> None:
    """Forget that ``stream`` shows a transient row."""
    with _ROWS_LOCK:
        _ROWS.discard(stream)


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


def integration_label(label: str) -> str:
    """Return the owned label one provisioned integration line carries.

    Provisioned shell integration runs outside a nucleus command, so its lines
    name both the creator and the integration. The pair stays one label span, so
    the bold helper paints the owner token together with the display name and no
    caller can bold one without the other.
    """
    return f"{_OWNER_TOKEN}: {label}"


def format_integration_line(
    label: str,
    message: str,
    *,
    level: Level | None = None,
    paint: Palette | None = None,
) -> str:
    """Return one integration terminal line: ``nucleus: <label>: [<level> ]<message>``.

    The label goes through :func:`integration_label` and then :func:`format_message`,
    so the owner token is always present and bold, the level keeps its marker, and
    an unlevelled line for a notice carries no level word.
    """
    return format_message(integration_label(label), message, level=level, paint=paint)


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
    write_line(
        stream, format_message(command, message, level=level, paint=palette) + "\n"
    )


def format_stream_line(label: str, text: str, palette: Palette) -> str:
    """Return one streamed child line: a bold coloured label and dim child text.

    A line whose text opens with ``error: `` or ``warning: `` takes that level's
    marker style while keeping the exact plain wording, and every other line
    takes the semantic pass of :func:`format_message`. An empty child line ends
    with the label and its colon only.
    """
    if not text:
        return f"{_label(label, palette)}:"
    level, message = _stream_level(text)
    enabled = palette.stdout_enabled
    body = _dim(enabled, _highlight(enabled, message))
    if level is not None:
        marker = _paint_emphatic(enabled, _LEVEL_STYLE[level], _LEVEL_MARKER[level])
        return f"{_label(label, palette)}: {marker}: {body}"
    return f"{_label(label, palette)}: {body}"


def format_result(
    identity: Identity,
    *,
    ok: bool,
    elapsed: float,
    detail: str = "",
    paint: Palette,
    glyphs: Glyphs,
) -> str:
    """Return one phase or step result line with its tick or cross and name."""
    enabled = paint.stdout_enabled
    marker = glyphs.tick if ok else glyphs.cross
    colour = Style.GREEN if ok else Style.RED
    painted = (
        f"{_paint(enabled, colour, marker)} {_label(identity.name, paint, colour)}"
    )
    if ok:
        return f"{painted} done in {result_duration(elapsed)}"
    if detail:
        return f"{painted} {detail}"
    return f"{painted} failed after {result_duration(elapsed)}"


def format_rule(text: str, *, paint: Palette, columns: int, glyphs: Glyphs) -> str:
    """Return one full-width rule line with ``text`` centred between glyph fills."""
    return _paint_emphatic(
        paint.stdout_enabled,
        Style.CYAN,
        _rule_line(text, columns=columns, glyphs=glyphs),
    )


def format_progress(
    name: str,
    *,
    elapsed: float,
    age: float | None,
    newest: str,
    frame: int,
    paint: Palette,
    glyphs: Glyphs,
    columns: int,
) -> str:
    """Return one progress row: spinner, name, elapsed, age, and newest line.

    The spinner and the bold label carry ``name``, the dim stats carry only the
    elapsed time and the output age, and the newest child line stays unpainted so
    the child's own wording reads as it arrived.
    """
    enabled = paint.stdout_enabled
    spinner = glyphs.spinner[frame % len(glyphs.spinner)] if glyphs.spinner else ""
    age_text = "no output yet" if age is None else f"last output {duration(age)} ago"
    stats = f"  {duration(elapsed)}  {age_text}"
    tail = f"  {newest}" if newest else ""
    prefix = f"{spinner} " if spinner else ""
    plain = f"{prefix}{name}{stats}{tail}"
    if len(plain) > columns:
        plain = plain[: max(0, columns - 3)] + "..."
    parts: list[str] = []
    cursor = 0
    if spinner and cursor < len(plain):
        glyph = plain[cursor : cursor + len(spinner)]
        style = Style.DIM if glyphs.dim_frame else Style.CYAN
        parts.append(_paint(enabled, style, glyph))
        cursor += len(glyph)
        if plain[cursor : cursor + 1] == " ":
            parts.append(" ")
            cursor += 1
    name_end = min(cursor + len(name), len(plain))
    if name_end > cursor:
        parts.append(_label(plain[cursor:name_end], paint))
        cursor = name_end
    stats_end = min(cursor + len(stats), len(plain))
    if stats_end > cursor:
        parts.append(_paint(enabled, Style.DIM, plain[cursor:stats_end]))
        cursor = stats_end
    if cursor < len(plain):
        parts.append(plain[cursor:])
    return "".join(parts)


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
        write_line(
            self.stdout, format_done(self._label(resolved), paint=self.palette) + "\n"
        )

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


def _label(text: str, paint: Palette, style: Style = Style.CYAN) -> str:
    """Return ``text`` as a label: bold and coloured in ``style``."""
    return _paint_emphatic(paint.stdout_enabled, style, text)


def _rule_line(text: str, *, columns: int, glyphs: Glyphs) -> str:
    """Return one rule line with ``text`` centred and glyph fill around it."""
    fill = max(0, columns - len(text) - 2)
    if fill < 2:
        return text[:columns]
    left = fill // 2
    right = fill - left
    return f"{glyphs.rule * left} {text} {glyphs.rule * right}"


def _dim(enabled: bool, rendered: str) -> str:
    """Dim an already-styled span, re-applying dim after each inner reset."""
    if not enabled:
        return rendered
    open_code = f"{_ESC}[{_SGR[Style.DIM]}m"
    reset = f"{_ESC}[{_SGR[Style.RESET]}m"
    body = rendered.replace(reset, f"{reset}{open_code}")
    body = body.removesuffix(open_code)
    return f"{open_code}{body}{reset}"


def _paint_emphatic(enabled: bool, style: Style, text: str) -> str:
    """Wrap ``text`` bold and ``style``-coloured as one span, as the level markers read."""
    if not enabled:
        return text
    return (
        f"{_ESC}[{_SGR[Style.BOLD]}m"
        f"{_ESC}[{_SGR[style]}m{text}{_ESC}[{_SGR[Style.RESET]}m"
    )
