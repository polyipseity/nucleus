"""Shared declarative CLI grammar, parser, and usage renderer.

Commands declare options, positionals, and subcommands once as frozen
``CommandSpec`` objects. This module turns command lines into a typed
``Parsed`` value and renders help and usage text from the same declaration.
Handlers never parse raw argv, ``sys.exit``, or print usage themselves.
"""

import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Protocol

from nucleus.core.output import (
    Level,
    Palette,
    Style,
    emit,
    palette_for,
)

"""Public API of this module."""
__all__ = (
    "ROOT_OPTIONS",
    "CommandSpec",
    "EntryPoint",
    "Option",
    "OptionValue",
    "Parsed",
    "Positional",
    "Subcommand",
    "UsageError",
    "fail_usage",
    "flag",
    "parse",
    "parse_invocation",
    "parse_prefix",
    "render_help",
    "render_usage",
    "replay_arguments",
    "run",
    "value",
    "values",
    "write_help",
)

"""One stored option value: a scalar, a boolean flag, or every repeated value."""
type OptionValue = str | bool | tuple[str, ...]

"""The program name that every usage line starts with."""
_PROGRAM = "nucleus"

"""The implicit help option every command exposes."""
_HELP_SHORT = "-h"

"""The implicit help option long name."""
_HELP_LONG = "--help"

"""The usage-error exit status."""
_USAGE_EXIT = 2

"""The default help description when a spec declares no explicit help option."""
_HELP_DESCRIPTION = "Show help"


@dataclass(frozen=True, slots=True)
class Option:
    """One declared command option."""

    long: str
    short: str | None
    dest: str
    takes_value: bool
    repeatable: bool = False
    choices: tuple[str, ...] = ()
    optional_value: bool = False
    negates: str | None = None
    help: str = ""
    hidden: bool = False
    metavar: str | None = None
    value_type: str | None = None
    value_source: str | None = None
    platforms: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        """Reject combinations that cannot describe a real option."""
        if not self.long.startswith("--") or len(self.long) < 3:
            raise ValueError(f"option long name must start with '--': {self.long!r}")
        if self.short is not None and (
            not self.short.startswith("-") or len(self.short) != 2
        ):
            raise ValueError(
                f"option short name must be one dash and one letter: {self.short!r}"
            )
        if not self.dest:
            raise ValueError("option dest must not be empty")
        if self.optional_value and not self.takes_value:
            raise ValueError("optional_value requires takes_value")
        if self.negates is not None and self.takes_value:
            raise ValueError("a negating option cannot take a value")


"""The root options shared by top-level parsing and completion generation."""
ROOT_OPTIONS: tuple[Option, ...] = (
    Option(
        long="--non-interactive",
        short=None,
        dest="non_interactive",
        takes_value=False,
        help="Run without prompting for privilege escalation",
    ),
)


@dataclass(frozen=True, slots=True)
class Positional:
    """One declared positional argument."""

    name: str
    help: str = ""
    required: bool = False
    variadic: bool = False
    choices: tuple[str, ...] = ()
    value_source: str | None = None
    hidden: bool = False

    def __post_init__(self) -> None:
        """Reject an empty positional name."""
        if not self.name:
            raise ValueError("positional name must not be empty")


@dataclass(frozen=True, slots=True)
class Parsed:
    """A parsed command path, option values, and raw passthrough arguments."""

    command: tuple[str, ...]
    values: Mapping[str, OptionValue]
    help: bool = False
    args: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Freeze the value mapping so a parsed invocation cannot be mutated."""
        object.__setattr__(self, "values", MappingProxyType(dict(self.values)))


"""A command handler binding: an entry-point reference or callable over Parsed."""
type EntryPoint = str | Callable[[Parsed], int]


@dataclass(frozen=True, slots=True)
class Subcommand:
    """One declared subcommand under a command or another subcommand."""

    name: str
    summary: str
    handler: EntryPoint
    options: tuple[Option, ...] = ()
    subcommands: tuple[Subcommand, ...] = ()
    default_action: str | None = None
    hidden: bool = False
    positionals: tuple[Positional, ...] = ()
    passthrough: bool = False

    def __post_init__(self) -> None:
        """Reject an empty subcommand name."""
        if not self.name:
            raise ValueError("subcommand name must not be empty")


@dataclass(frozen=True, slots=True)
class CommandSpec:
    """The complete declarative grammar of one command."""

    name: str
    summary: str
    description: str
    options: tuple[Option, ...] = ()
    subcommands: tuple[Subcommand, ...] = ()
    default_action: str | None = None
    positionals: tuple[Positional, ...] = ()
    passthrough: bool = False

    def __post_init__(self) -> None:
        """Reject an empty command name."""
        if not self.name:
            raise ValueError("command name must not be empty")


class UsageError(Exception):
    """A malformed command line together with the usage line that explains it."""

    def __init__(self, message: str, usage: str) -> None:
        """Store the message and usage line for the shared F1 error writer."""
        super().__init__(message)
        self.message = message
        self.usage = usage


def _split_option(token: str) -> tuple[str, str | None]:
    """Split an option token into its name and optional inline value."""
    if "=" in token:
        name, value = token.split("=", 1)
        return name, value
    return token, None


def _find_option(options: Sequence[Option], name: str) -> Option | None:
    """Return the option matching ``name``, by long or short spelling."""
    for option in options:
        if option.long == name or option.short == name:
            return option
    return None


def _find_subcommand(
    subcommands: Sequence[Subcommand],
    name: str,
    *,
    allow_hidden: bool = False,
) -> Subcommand | None:
    """Return the subcommand matching ``name``, hiding hidden routes by default."""
    for subcommand in subcommands:
        if subcommand.name == name and (allow_hidden or not subcommand.hidden):
            return subcommand
    return None


def _node_at(spec: CommandSpec, command: Sequence[str]) -> CommandSpec | Subcommand:
    """Return the command node selected by ``command`` or raise ``ValueError``."""
    node: CommandSpec | Subcommand = spec
    walked: list[str] = []
    for name in command:
        subcommand = _find_subcommand(node.subcommands, name, allow_hidden=True)
        walked.append(name)
        if subcommand is None:
            raise ValueError(f"unknown command path: {' '.join(walked)}")
        node = subcommand
    return node


def _usage_error(spec: CommandSpec, path: Sequence[str], message: str) -> UsageError:
    """Build a usage error carrying the usage line for the current path."""
    return UsageError(message, render_usage(spec, command=tuple(path)))


def _check_choice(
    spec: CommandSpec, path: Sequence[str], option: Option, raw: str
) -> None:
    """Reject a value that is not one of an option's declared choices."""
    if option.choices and raw not in option.choices:
        raise _usage_error(
            spec, path, f"{option.long} must be one of: {', '.join(option.choices)}"
        )


def _store_value(
    values: dict[str, OptionValue], option: Option, raw: str | bool
) -> None:
    """Store one option value, accumulating repeated values in order."""
    if not option.repeatable:
        values[option.dest] = raw
        return
    existing = values.get(option.dest)
    if isinstance(raw, bool):
        if raw is True or existing is None:
            values[option.dest] = raw
        return
    if existing is True:
        return
    if isinstance(existing, tuple):
        values[option.dest] = (*existing, raw)
    else:
        values[option.dest] = (raw,)


def _assign_positionals(
    spec: CommandSpec,
    node: CommandSpec | Subcommand,
    path: Sequence[str],
    positionals: Sequence[str],
    values: dict[str, OptionValue],
) -> None:
    """Map positional tokens into ``values`` and validate choices and extras."""
    remaining = list(positionals)
    declared = list(node.positionals)
    for index, positional in enumerate(declared):
        if positional.variadic:
            trailing = len(
                [later for later in declared[index + 1 :] if not later.variadic]
            )
            keep = min(trailing, len(remaining))
            cut = len(remaining) - keep
            taken = tuple(remaining[:cut])
            remaining = remaining[cut:]
            if positional.required and not taken:
                raise _usage_error(
                    spec, path, f"missing required argument '{positional.name}'"
                )
            if positional.choices:
                for raw in taken:
                    if raw not in positional.choices:
                        raise _usage_error(
                            spec,
                            path,
                            f"{positional.name} must be one of: {', '.join(positional.choices)}",
                        )
            values[positional.name] = taken
            continue
        if remaining:
            raw = remaining.pop(0)
            if positional.choices and raw not in positional.choices:
                raise _usage_error(
                    spec,
                    path,
                    f"{positional.name} must be one of: {', '.join(positional.choices)}",
                )
            values[positional.name] = raw
        elif positional.required:
            raise _usage_error(
                spec, path, f"missing required argument '{positional.name}'"
            )
    if remaining:
        raise _usage_error(spec, path, f"unexpected argument '{remaining[0]}'")


def _requests_bare_help(
    node: CommandSpec | Subcommand,
    path: Sequence[str],
    values: Mapping[str, OptionValue],
    positionals: Sequence[str],
    *,
    prefix_active: bool = False,
) -> bool:
    """Return whether an argument-free command invocation should show its help."""
    return (
        not prefix_active
        and node.default_action is None
        and (not path or bool(node.subcommands))
        and not values
        and not positionals
    )


def parse(
    spec: CommandSpec,
    argv: Sequence[str],
    *,
    allow_hidden: bool = False,
    prefix_active: bool = False,
) -> Parsed:
    """Parse ``argv`` against ``spec`` and return a typed ``Parsed`` value.

    Long options accept both ``--x value`` and ``--x=value``; optional-value
    options accept ``--x`` alone or ``--x=value``; ``--`` forwards every
    remaining token only when the selected node declares passthrough.
    Hidden options and subcommands are rejected unless the internal caller
    passes ``allow_hidden=True``.
    """
    tokens = tuple(argv)
    node: CommandSpec | Subcommand = spec
    path: list[str] = []
    values: dict[str, OptionValue] = {}
    positionals: list[str] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        trailing_variadic = bool(
            node.positionals and node.positionals[-1].variadic and positionals
        )
        if token == "--" and not trailing_variadic:
            if node.passthrough:
                return Parsed(
                    command=tuple(path),
                    values=MappingProxyType(dict(values)),
                    args=tuple(tokens[index + 1 :]),
                )
            raise _usage_error(spec, path, "unsupported argument '--'")
        if token in (_HELP_SHORT, _HELP_LONG) and not trailing_variadic:
            values["help"] = True
            return Parsed(
                command=tuple(path),
                values=MappingProxyType(dict(values)),
                help=True,
            )
        if token.startswith("-") and token != "-" and not trailing_variadic:
            name, inline = _split_option(token)
            option = _find_option(node.options, name)
            if option is None or (option.hidden and not allow_hidden):
                raise _usage_error(spec, path, f"unknown option '{name}'")
            if option.takes_value:
                if inline is not None:
                    raw: str | bool = inline
                    index += 1
                elif option.optional_value:
                    raw = True
                    index += 1
                else:
                    if index + 1 >= len(tokens):
                        raise _usage_error(spec, path, f"{option.long} needs a value")
                    raw = tokens[index + 1]
                    index += 2
                if isinstance(raw, str):
                    _check_choice(spec, path, option, raw)
                _store_value(values, option, raw)
                continue
            if inline is not None:
                raise _usage_error(spec, path, f"{option.long} takes no value")
            if option.negates is not None:
                values[option.negates] = False
                if option.dest != option.negates:
                    values[option.dest] = False
            else:
                values[option.dest] = True
            index += 1
            continue
        subcommand = _find_subcommand(
            node.subcommands, token, allow_hidden=allow_hidden
        )
        if subcommand is not None:
            if positionals:
                raise _usage_error(
                    spec, path, f"unexpected argument '{positionals[0]}'"
                )
            path.append(subcommand.name)
            node = subcommand
            index += 1
            if node.passthrough:
                return Parsed(
                    command=tuple(path),
                    values=MappingProxyType(dict(values)),
                    args=tuple(tokens[index:]),
                )
            continue
        if node.positionals:
            positionals.append(token)
            index += 1
            continue
        if node.subcommands:
            raise _usage_error(spec, path, f"unknown command '{token}'")
        raise _usage_error(spec, path, f"unexpected argument '{token}'")
    if _requests_bare_help(
        node, path, values, positionals, prefix_active=prefix_active
    ):
        values["help"] = True
        return Parsed(
            command=tuple(path),
            values=MappingProxyType(dict(values)),
            help=True,
        )
    _assign_positionals(spec, node, path, positionals, values)
    return Parsed(command=tuple(path), values=MappingProxyType(dict(values)))


class _Invocation(Protocol):
    """The fields ``parse_invocation`` reads from a resolved command call."""

    @property
    def args(self) -> Sequence[str]:
        """Return the argument tokens after the command name."""
        ...

    @property
    def flags(self) -> frozenset[str]:
        """Return the dispatch flags written before the command name."""
        ...

    @property
    def values(self) -> Mapping[str, str]:
        """Return the dispatch values written before the command name."""
        ...

    @property
    def prefix(self) -> tuple[tuple[str, OptionValue], ...]:
        """Return the resolved pre-command option occurrences in written order."""
        ...


def parse_prefix(
    spec: CommandSpec,
    argv: Sequence[str],
) -> tuple[tuple[str, OptionValue], ...]:
    """Parse only pre-command options against ``spec`` and preserve their order.

    Each occurrence carries the long-name key (without ``--``) and its raw
    value. A repeatable option stays as one occurrence per token so the caller
    can merge it with post-command values in the original order. Help short-
    circuits to one marker occurrence.
    """
    tokens = tuple(argv)
    occurrences: list[tuple[str, OptionValue]] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in (_HELP_SHORT, _HELP_LONG):
            return (("help", True),)
        if token == "--":
            raise _usage_error(spec, (), "unsupported argument '--'")
        if not token.startswith("-") or token == "-":
            raise _usage_error(spec, (), f"unexpected argument '{token}'")
        name, inline = _split_option(token)
        option = _find_option(spec.options, name)
        if option is None or option.hidden:
            raise _usage_error(spec, (), f"unknown option '{name}'")
        key = option.long.removeprefix("--")
        if option.takes_value:
            if inline is not None:
                raw: str | bool = inline
                index += 1
            elif option.optional_value:
                raw = True
                index += 1
            else:
                if index + 1 >= len(tokens):
                    raise _usage_error(spec, (), f"{option.long} needs a value")
                raw = tokens[index + 1]
                index += 2
            if isinstance(raw, str):
                _check_choice(spec, (), option, raw)
            occurrences.append((key, raw))
            continue
        if inline is not None:
            raise _usage_error(spec, (), f"{option.long} takes no value")
        occurrences.append((key, True))
        index += 1
    return tuple(occurrences)


def _repeatable_merge(first: OptionValue, second: OptionValue) -> OptionValue:
    """Merge two repeatable option values with bare-flag dominance."""
    if first is True or second is True:
        return True
    items: list[str] = []
    for value in (first, second):
        if isinstance(value, str):
            items.append(value)
        elif isinstance(value, tuple):
            items.extend(value)
    return tuple(items)


def parse_invocation(
    spec: CommandSpec,
    invocation: _Invocation,
    *,
    allow_hidden: bool = False,
) -> Parsed:
    """Parse one invocation and merge the flags dispatched before its command.

    The pre-command values are applied first, and the tokens after the command
    name override them, matching the order the caller wrote. Both a positive and
    a negating pre-command key resolve to the positive flag because the
    dispatcher stores those keys as a set.
    """
    prefix_occurrences = invocation.prefix
    parsed = parse(
        spec,
        invocation.args,
        allow_hidden=allow_hidden,
        prefix_active=bool(prefix_occurrences or invocation.flags or invocation.values),
    )
    if any(key == "help" for key, _raw in prefix_occurrences):
        return Parsed(
            command=parsed.command,
            values=parsed.values,
            help=True,
            args=parsed.args,
        )
    if parsed.help:
        return parsed
    prefix: dict[str, OptionValue] = {}
    by_key = {
        option.long.removeprefix("--"): option
        for option in spec.options
        if option.long != _HELP_LONG and option.short != _HELP_SHORT
    }
    by_dest = {
        option.dest: option
        for option in spec.options
        if option.long != _HELP_LONG and option.short != _HELP_SHORT
    }
    if prefix_occurrences:
        for key, raw in prefix_occurrences:
            if key == "help":
                continue
            option = by_key.get(key)
            if option is None:
                raise UsageError(
                    f"--{key} is not supported by nucleus {spec.name}",
                    render_usage(spec),
                )
            if option.negates is not None:
                if raw is not True:
                    raise TypeError(f"option '--{key}' takes no value")
                prefix[option.negates] = False
                if option.dest != option.negates:
                    prefix[option.dest] = False
                continue
            if isinstance(raw, str):
                if option.choices and raw not in option.choices:
                    raise UsageError(
                        f"--{key} must be one of: {', '.join(option.choices)}",
                        render_usage(spec),
                    )
                _store_value(prefix, option, raw)
            elif raw is True:
                _store_value(prefix, option, True)
            else:
                raise TypeError(f"option '--{key}' has an unsupported value")
    else:
        for key in sorted(invocation.flags):
            option = by_key.get(key)
            if option is None:
                raise UsageError(
                    f"--{key} is not supported by nucleus {spec.name}",
                    render_usage(spec),
                )
            if option.takes_value:
                continue
            if option.negates is not None:
                prefix[option.negates] = False
                if option.dest != option.negates:
                    prefix[option.dest] = False
        for key in sorted(invocation.flags):
            option = by_key[key]
            if option.takes_value or option.negates is not None:
                continue
            prefix[option.dest] = True
        for key, raw in invocation.values.items():
            option = by_key.get(key)
            if option is None:
                raise UsageError(
                    f"--{key} is not supported by nucleus {spec.name}",
                    render_usage(spec),
                )
            if option.negates is not None:
                raise TypeError(f"option '--{key}' is not a value-taking option")
            if option.choices and raw not in option.choices:
                raise UsageError(
                    f"--{key} must be one of: {', '.join(option.choices)}",
                    render_usage(spec),
                )
            _store_value(prefix, option, raw)
    if not prefix:
        return parsed
    merged = dict(prefix)
    for key, post in parsed.values.items():
        option = by_dest.get(key)
        if key in merged and option is not None and option.repeatable:
            merged[key] = _repeatable_merge(merged[key], post)
        else:
            merged[key] = post
    return Parsed(command=parsed.command, values=merged, args=parsed.args)


def replay_arguments(
    spec: CommandSpec,
    invocation: _Invocation,
    *,
    allow_hidden: bool = False,
) -> tuple[str, ...]:
    """Rebuild pre-command occurrences and post-command arguments for replay.

    Each resolved occurrence becomes its long ``--name`` or ``--name=value``
    token in the original order, followed by ``invocation.args``; a resolved
    help marker is skipped because the caller already handled help. Hidden
    options are rejected unless ``allow_hidden=True``.
    """
    occurrences = invocation.prefix
    replayed: list[str] = []
    for key, raw in occurrences:
        if key == "help":
            continue
        name = f"--{key}"
        option = _find_option(spec.options, name)
        if option is None or (option.hidden and not allow_hidden):
            raise UsageError(
                f"--{key} is not supported by nucleus {spec.name}",
                render_usage(spec),
            )
        if raw is True:
            replayed.append(name)
        elif isinstance(raw, str):
            replayed.append(f"{name}={raw}")
        elif isinstance(raw, tuple):
            replayed.extend(f"{name}={item}" for item in raw)
        else:
            raise TypeError(f"option '{name}' has an unsupported value")
    return (*replayed, *invocation.args)


def flag(parsed: Parsed, dest: str, *, default: bool = False) -> bool:
    """Return the boolean value of ``dest`` or ``default`` when it is absent."""
    raw = parsed.values.get(dest)
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    raise TypeError(f"option '{dest}' is not a boolean flag")


def value(parsed: Parsed, dest: str) -> str:
    """Return the scalar string value of ``dest`` or raise when absent or mistyped."""
    raw = parsed.values[dest]
    if isinstance(raw, str):
        return raw
    raise TypeError(f"option '{dest}' is not a scalar string value")


def values(parsed: Parsed, dest: str) -> tuple[str, ...]:
    """Return every repeated string value of ``dest``, empty when absent."""
    raw = parsed.values.get(dest)
    if raw is None:
        return ()
    if isinstance(raw, tuple):
        return raw
    raise TypeError(f"option '{dest}' is not a repeatable string option")


def _metavar(option: Option) -> str:
    """Return the displayed value placeholder for a value-taking option."""
    if option.metavar is not None:
        if option.metavar.startswith("<") and option.metavar.endswith(">"):
            return option.metavar
        return f"<{option.metavar}>"
    words = [word.upper() for word in option.dest.replace("-", "_").split("_") if word]
    return f"<{' '.join(words)}>"


def _value_label(option: Option) -> str:
    """Return the value column rendering for ``option`` with repeatability marked."""
    if not option.takes_value:
        return ""
    placeholder = _metavar(option)
    label = f"[{placeholder}]" if option.optional_value else placeholder
    return f"{label}..." if option.repeatable else label


def _sentence(text: str) -> str:
    """Return ``text`` with one terminal period when it has no sentence end."""
    stripped = text.strip()
    if not stripped:
        return ""
    if stripped[-1] in ".!?":
        return stripped
    return f"{stripped}."


def _bold(paint: Palette, text: str) -> str:
    """Return ``text`` bold when ``paint`` enables it."""
    return paint.paint(Style.BOLD, text)


def _usage_body(spec: CommandSpec, command: Sequence[str]) -> str:
    """Return the words after ``usage:`` for a command path."""
    node = _node_at(spec, command)
    words = [_PROGRAM]
    if spec.name != _PROGRAM:
        words.append(spec.name)
    words.extend(command)
    words.append("[options]")
    if node.subcommands:
        if node.default_action is None:
            words.append("<command>")
        else:
            words.append("[<command>]")
    for positional in node.positionals:
        if positional.hidden:
            continue
        item = (
            f"<{positional.name}>" if positional.required else f"[<{positional.name}>]"
        )
        if positional.variadic:
            item = f"{item}..."
        words.append(item)
    if node.passthrough:
        words.append("[-- <args>...]")
    return " ".join(words)


def render_usage(spec: CommandSpec, *, command: tuple[str, ...] = ()) -> str:
    """Render the one-line usage text for ``spec`` and an optional command path."""
    return f"usage: {_usage_body(spec, command)}"


def _visible_options(node: CommandSpec | Subcommand) -> list[Option]:
    """Return the options shown in help, with the implicit help handled separately."""
    return [
        option
        for option in node.options
        if not option.hidden
        and option.long != _HELP_LONG
        and option.short != _HELP_SHORT
    ]


def _explicit_help(node: CommandSpec | Subcommand) -> Option | None:
    """Return a declared help option when the spec supplied one."""
    for option in node.options:
        if option.long == _HELP_LONG or option.short == _HELP_SHORT:
            return option
    return None


def _option_lines(node: CommandSpec | Subcommand, paint: Palette) -> list[str]:
    """Render aligned option rows with the implicit help row last."""
    explicit = _explicit_help(node)
    help_short = (
        explicit.short
        if explicit is not None and explicit.short is not None
        else _HELP_SHORT
    )
    help_long = explicit.long if explicit is not None else _HELP_LONG
    help_description = explicit.help if explicit is not None else _HELP_DESCRIPTION
    entries: list[tuple[str | None, str, str, str]] = [
        (option.short, option.long, _value_label(option), option.help)
        for option in _visible_options(node)
    ]
    entries.append((help_short, help_long, "", help_description))
    short_fields = [
        f"{short}," if short is not None else "" for short, _, _, _ in entries
    ]
    short_width = max((len(text) for text in short_fields), default=0)
    long_width = max((len(long) for _, long, _, _ in entries), default=0)
    value_width = max((len(value_label) for _, _, value_label, _ in entries), default=0)
    lines: list[str] = []
    for (short, long, value_label, description), short_field in zip(
        entries, short_fields, strict=True
    ):
        parts = ["  "]
        if short_width:
            parts.append(_bold(paint, short_field))
            parts.append(" " * (short_width - len(short_field)))
            parts.append(" ")
        parts.append(_bold(paint, long))
        parts.append(" " * (long_width - len(long)))
        if value_width:
            parts.append(" ")
            parts.append(_bold(paint, value_label))
            parts.append(" " * (value_width - len(value_label)))
        parts.append("  ")
        parts.append(_sentence(description))
        lines.append("".join(parts).rstrip())
    return lines


def _command_lines(node: CommandSpec | Subcommand, paint: Palette) -> list[str]:
    """Render aligned command rows, hiding hidden subcommands."""
    visible = [subcommand for subcommand in node.subcommands if not subcommand.hidden]
    if not visible:
        return []
    width = max(len(subcommand.name) for subcommand in visible)
    lines = [
        f"  {_bold(paint, subcommand.name)}{' ' * (width - len(subcommand.name))}  "
        f"{_sentence(subcommand.summary)}"
        for subcommand in visible
    ]
    return lines


def render_help(
    spec: CommandSpec,
    *,
    command: tuple[str, ...] = (),
    paint: Palette | None = None,
) -> str:
    """Render help for ``spec`` at ``command`` using optional palette styling."""
    active = paint if paint is not None else Palette(False, False)
    node = _node_at(spec, command)
    usage = f"{_bold(active, 'usage:')} {_usage_body(spec, command)}"
    description = node.description if isinstance(node, CommandSpec) else node.summary
    blocks: list[str] = []
    if description.strip():
        blocks.append(_sentence(description))
    commands = _command_lines(node, active)
    if commands:
        blocks.append("\n".join([_bold(active, "commands:"), *commands]))
    options = _option_lines(node, active)
    blocks.append("\n".join([_bold(active, "options:"), *options]))
    return f"{usage}\n\n" + "\n\n".join(blocks) + "\n"


def write_help(spec: CommandSpec, command: tuple[str, ...] = ()) -> int:
    """Render help to stdout for the active terminal palette and return 0."""
    active = palette_for(sys.stdout, sys.stderr)
    text = render_help(spec, command=command, paint=active)
    sys.stdout.write(text)
    sys.stdout.flush()
    return 0


def fail_usage(spec: CommandSpec, error: UsageError) -> int:
    """Write one F1 error and its usage line to stderr and return status 2."""
    active = palette_for(sys.stdout, sys.stderr)
    emit(
        spec.name,
        error.message,
        level=Level.ERROR,
        palette=active,
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
    sys.stderr.write(f"{error.usage}\n")
    sys.stderr.flush()
    return _USAGE_EXIT


def run(
    spec: CommandSpec,
    argv: Sequence[str],
    handler: Callable[[Parsed], int],
    *,
    allow_hidden: bool = False,
) -> int:
    """Parse ``argv``, handle help and usage errors, and dispatch to ``handler``."""
    try:
        parsed = parse(spec, argv, allow_hidden=allow_hidden)
    except UsageError as error:
        return fail_usage(spec, error)
    if parsed.help:
        return write_help(spec, parsed.command)
    return handler(parsed)
