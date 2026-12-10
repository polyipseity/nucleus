"""F1 console output: the line grammar, the printers, and the colour rules.

The grammar, the SGR codes, and the detection order mirrored ``_nuc_color_init``
and the ``say``/``error``/``warn``/``dry_run``/``notice``/``nuc_done``/``die``
helpers in ``src/scripts/lib/lib.sh``, which this module replaced, and
``format_usage`` was ``usage_std``.
:class:`Printer` is that vocabulary bound to one command, so a caller writes
lines without repeating the label or the two streams. The rules themselves are
in ``.agents/instructions/output-handling.instructions.md``.
"""

import os
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import NoReturn, TextIO, cast

from nucleus.core import jsonio
from nucleus.core.jsonio import JSON

"""Public API of this module."""
__all__ = (
    "Level",
    "Palette",
    "Printer",
    "Style",
    "command_label",
    "emit",
    "format_done",
    "format_message",
    "format_section",
    "format_step_marker",
    "format_usage",
    "palette",
    "write_json",
)


class Style(StrEnum):
    """A text attribute, named as ``lib.sh`` named its escape variable."""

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
    """An F1 level, named as ``lib.sh`` named its helper."""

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

"""The colour each level marker takes, as the matching ``lib.sh`` helper wrote it."""
_LEVEL_STYLE: Mapping[Level, Style] = MappingProxyType(
    {
        Level.DRY_RUN: Style.MAGENTA,
        Level.ERROR: Style.RED,
        Level.NOTICE: Style.BLUE,
        Level.WARNING: Style.YELLOW,
    }
)

"""The text each level paints, bracketed where ``lib.sh`` bracketed it."""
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

"""The script suffix ``lib.sh`` stripped before printing the command label."""
_SCRIPT_SUFFIX = ".sh"

"""The command prefix ``lib.sh`` stripped before printing the command label."""
_COMMAND_PREFIX = "nucleus-"

"""The word that let one shell call override the label for its own line."""
_LABEL_FLAG = "-l"

"""The text ``nuc_done`` paints, which is the whole line after the label."""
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
    """Detect the colour state of this process, in the order ``_nuc_color_init`` used.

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
    with a space, exactly as ``lib.sh`` wrote them. Styles follow the palette
    of the stream ``level`` selects, so a line for stderr stays plain when only
    stdout colour is enabled. The message takes the semantic pass: single-quoted
    spans blue and URLs underline-cyan, as ``_nuc_semantic_color`` coloured them.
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

    Bold and cyan open the line as two escapes, and one reset closes it.
    """
    active = paint if paint is not None else palette()
    return _paint_emphatic(active.stdout_enabled, Style.CYAN, f"=== {title} ===")


def format_step_marker(
    number: int, content: str, *, paint: Palette | None = None
) -> str:
    """Return one F2 line: a dim ``[step NN]`` marker then a space and ``content``.

    The number is zero-padded to two digits, and the content stays plain, as the
    step runner in ``nucleus.core.steps`` writes its marker prefix.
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


def format_done(command: str, *, paint: Palette | None = None) -> str:
    """Return the line ``nuc_done`` prints: a bold label, then a bold green ``done``.

    ``done`` is not a level: the shell helper printed no message and no
    separator, so the marker is the whole line after ``<command>: ``.
    """
    active = paint if paint is not None else palette()
    label = _paint(active.stdout_enabled, Style.BOLD, command)
    marker = _paint_emphatic(active.stdout_enabled, Style.GREEN, _DONE_MARKER)
    return f"{label}: {marker}"


def format_usage(name: str, options: str = "", detail: str | None = None) -> str:
    """Return the usage block ``usage_std`` printed: one line, then one detail line.

    The shell wrote ``usage: <name> <options>`` through one format string, so an
    empty option string ends the line with a single trailing space, and only the
    first extra argument became a detail line, indented by two spaces. Usage text
    carries no ``<command>:`` prefix.
    """
    first = f"usage: {name} {options}\n"
    if detail is None:
        return first
    return f"{first}  {detail}\n"


def command_label(path: str) -> str:
    """Return the F1 label a script path implies: the basename, minus its prefixes.

    ``lib.sh`` derived the default label from ``$0`` by dropping the directory,
    a ``.sh`` suffix, and the ``nucleus-`` command prefix. The shell also let a
    caller pin it through ``_nuc_prefix``, so a wrapper or a test could name the
    command without renaming its file; here the caller passes the label in, so
    no environment variable is consulted.
    """
    name = os.path.basename(path).removesuffix(_SCRIPT_SUFFIX)
    return name.removeprefix(_COMMAND_PREFIX)


@dataclass(frozen=True, slots=True)
class Printer:
    """One command's F1 printers, as ``lib.sh`` bound them to the script it ran in.

    ``command`` is the label every line carries unless a call overrides it,
    ``palette`` decides which stream may carry escapes, and the two streams are
    where the lines go. ``error`` and ``warn`` write to ``stderr`` and the rest to
    ``stdout``; ``error`` returns the status the shell's ``return 1`` gave, and
    ``die`` reports and then exits with it.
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

        ``nuc_done`` read a ``-l`` label and printed nothing of the words after
        it, so the words resolve the label and are then dropped.
        """
        resolved, _message = _parse_call(words, label)
        self.stdout.write(format_done(self._label(resolved), paint=self.palette) + "\n")

    def die(self, *words: str, label: str | None = None) -> NoReturn:
        """Write one ``error`` line to stderr and exit with status 1.

        Raises:
            SystemExit: Always, as the shell's ``exit 1`` ended the script.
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

    Every shell printer read an optional leading ``-l <label>`` pair and then
    joined its remaining arguments with a single space, so ``say -l ai a b``
    printed one line reading ``ai: a b``. ``label`` is the Python spelling of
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


def _paint(enabled: bool, style: Style, text: str) -> str:
    """Wrap ``text`` in the escape for ``style``, or return it plain when colour is off."""
    if not enabled:
        return text
    return f"{_ESC}[{_SGR[style]}m{text}{_ESC}[{_SGR[Style.RESET]}m"


def _highlight(enabled: bool, text: str) -> str:
    """Colour a message's quoted spans blue and its URLs underline-cyan.

    The quote pass runs first, so a URL inside quotes still reads as a URL, and
    a disabled stream returns the text byte-identically, exactly as
    ``_nuc_semantic_color`` in ``src/scripts/lib/lib.sh`` did.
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
