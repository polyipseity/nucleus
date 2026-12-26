"""Nucleus core library and command dispatcher.

``main`` is the ``nucleus`` console script: it parses global flags through the
shared declarative CLI parser, resolves the named command through the
``nucleus.commands`` entry points or a supplied static module map, and returns
that command's exit code. A caller mistake exits 2 and a broken installation
exits 1; both report one F1 line on stderr and neither raises.
"""

import importlib
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from importlib import metadata
from types import MappingProxyType, ModuleType
from typing import cast

from nucleus.core.cli import (
    CommandSpec,
    Option,
    Subcommand,
    UsageError,
    fail_usage,
    parse,
    render_usage,
    write_help,
)
from nucleus.core.flags import COMMAND_FLAGS, COMMAND_SUMMARIES, FLAGS
from nucleus.core.output import Level, emit, palette

"""Public API of this module."""
__all__ = ("Command", "Invocation", "main")


type Command = Callable[[Invocation], int]

"""The name every line this entry point writes carries."""
_PROGRAM = "nucleus"

"""The entry-point group that registers one module per command."""
_ENTRY_POINT_GROUP = "nucleus.commands"

"""The attribute a command module exposes for dispatch to call."""
_COMMAND_TARGET = "main"

"""The attribute a migrated command module exposes for its grammar."""
_COMMAND_SPEC = "COMMAND_SPEC"

"""The exit code for a broken installation, which no caller mistake can fix."""
_INTERNAL_EXIT = 1

"""The one-line top-level help description."""
_TOP_SUMMARY = "Declarative cross-host provisioning."


@dataclass(frozen=True, slots=True)
class Invocation:
    """One resolved call: the command, its arguments, and the flags before it.

    ``flags`` holds the key of every honoured flag the caller gave, so a
    command can ask whether ``--json`` was given without inspecting values.
    ``values`` holds only the value-taking flags, keyed the same way; a boolean
    flag never appears in it.
    """

    command: str
    args: tuple[str, ...]
    flags: frozenset[str]
    values: Mapping[str, str]

    def __post_init__(self) -> None:
        """Freeze ``values`` so no caller can change an invocation after the parse."""
        object.__setattr__(self, "values", MappingProxyType(dict(self.values)))


class _InternalError(Exception):
    """A broken installation that ends the run with the hard-error exit code."""


def _top_spec() -> CommandSpec:
    """Build the top-level command grammar from the derived command specs."""
    # TODO: Task 5/6 replace the legacy flag and command bridge with specs.
    options: list[Option] = []
    for key in sorted(FLAGS):
        flag = FLAGS[key]
        honoured = tuple(
            sorted(name for name, keys in COMMAND_FLAGS.items() if key in keys)
        )
        help_text = f"{flag.description} (command: {', '.join(honoured)})"
        options.append(
            Option(
                long=flag.long,
                short=flag.short,
                dest=key,
                takes_value=flag.takes_value,
                choices=flag.choices,
                help=help_text,
            )
        )
    subcommands = tuple(
        Subcommand(
            name=name,
            summary=summary,
            handler=name,
            options=(),
            passthrough=True,
        )
        for name, summary in COMMAND_SUMMARIES.items()
    )
    return CommandSpec(
        name=_PROGRAM,
        summary=_TOP_SUMMARY,
        description=_TOP_SUMMARY,
        options=tuple(options),
        subcommands=subcommands,
    )


def main(
    argv: Sequence[str] | None = None,
    *,
    command_modules: Mapping[str, str] | None = None,
) -> int:
    """Run ``nucleus`` and return its exit code, never raising for a caller mistake.

    The global flags come first and then the command; every token after the
    command name is its own argument. ``--help`` before a command prints the
    usage and exits 0, while ``--help`` after one is handled by the command's
    own spec. A caller mistake exits 2 and a broken installation exits 1. When
    ``command_modules`` is given, each command name maps to the Python module
    path to import instead of the ``nucleus.commands`` entry points.
    """
    tokens = tuple(sys.argv[1:] if argv is None else argv)
    spec = _top_spec()
    try:
        parsed = parse(spec, tokens)
    except UsageError as error:
        return fail_usage(spec, error)
    if parsed.help:
        return write_help(spec, parsed.command)
    if not parsed.command:
        error = UsageError(
            f"no command given (try {_PROGRAM} --help)",
            render_usage(spec),
        )
        return fail_usage(spec, error)
    command = parsed.command[0]
    flags: set[str] = set()
    values: dict[str, str] = {}
    for key, raw in parsed.values.items():
        if key == "help":
            continue
        flags.add(key)
        if isinstance(raw, str):
            values[key] = raw
        elif isinstance(raw, tuple):
            raise _InternalError(
                f"top-level flag '{key}' unexpectedly produced repeated values"
            )
    for key in sorted(flags):
        if key not in COMMAND_FLAGS[command]:
            flag = FLAGS[key]
            error = UsageError(
                f"{flag.long} is not honoured by '{command}'",
                render_usage(spec),
            )
            return fail_usage(spec, error)
    invocation = Invocation(
        command=command,
        args=parsed.args,
        flags=frozenset(flags),
        values=values,
    )
    try:
        return _dispatch(invocation, command_modules)
    except _InternalError as error:
        _write_error(str(error))
        return _INTERNAL_EXIT


def _module_spec(module: ModuleType, command: str) -> CommandSpec | None:
    """Return the command's declared ``CommandSpec`` when it exposes one."""
    # TODO: Task 5/6 remove this pre-parse and legacy Invocation dispatch.
    value = module.__dict__.get(_COMMAND_SPEC)
    if value is None:
        return None
    if not isinstance(value, CommandSpec):
        raise _InternalError(
            f"command '{command}' exposes a {_COMMAND_SPEC} that is not a CommandSpec"
        )
    return cast("CommandSpec", value)


def _dispatch(invocation: Invocation, command_modules: Mapping[str, str] | None) -> int:
    """Call the module for ``invocation.command`` and return its exit code."""
    # TODO: Task 5/6 pass Parsed directly to handlers and remove double parsing.
    module = (
        _command_module(invocation.command)
        if command_modules is None
        else _mapped_module(command_modules, invocation.command)
    )
    spec = _module_spec(module, invocation.command)
    if spec is not None:
        try:
            parsed = parse(spec, invocation.args)
        except UsageError as error:
            return fail_usage(spec, error)
        if parsed.help:
            return write_help(spec, parsed.command)
    target = _command_target(module, invocation.command)
    return target(invocation)


def _command_module(command: str) -> ModuleType:
    """Return the module the ``nucleus.commands`` group registers for ``command``."""
    # WHY: a broken installation must report one F1 line instead of a traceback.
    try:
        points = tuple(metadata.entry_points(group=_ENTRY_POINT_GROUP))
    except Exception as error:
        raise _InternalError(
            f"cannot read the {_ENTRY_POINT_GROUP} entry points: {error}"
        ) from error
    for point in points:
        if point.name != command:
            continue
        # WHY: importing a command package can fail for reasons the caller cannot
        # see, such as a syntax error; report it rather than print a traceback.
        try:
            loaded = point.load()
        except Exception as error:
            raise _InternalError(
                f"command '{command}' failed to load: {error}"
            ) from error
        if not isinstance(loaded, ModuleType):
            raise _InternalError(
                f"command '{command}' registers {type(loaded).__name__}, not a module"
            )
        return loaded
    raise _InternalError(f"command '{command}' has no {_ENTRY_POINT_GROUP} entry point")


def _mapped_module(command_modules: Mapping[str, str], command: str) -> ModuleType:
    """Import the module ``command_modules`` maps ``command`` to."""
    name = command_modules.get(command)
    if name is None:
        raise _InternalError(
            f"command '{command}' is absent from the static command map"
        )
    # WHY: importing a command package can fail for reasons the caller cannot
    # see, such as a syntax error; report it rather than print a traceback.
    try:
        return importlib.import_module(name)
    except Exception as error:
        raise _InternalError(f"command '{command}' failed to load: {error}") from error


def _command_target(module: ModuleType, command: str) -> Command:
    """Return the callable ``module`` exposes for dispatch to call."""
    # WHY: a module-level ``__getattr__`` can raise; a broken command still
    # reports one F1 line instead of a traceback.
    try:
        target = getattr(module, _COMMAND_TARGET, None)
    except Exception as error:
        raise _InternalError(
            f"command '{command}' failed to provide '{_COMMAND_TARGET}': {error}"
        ) from error
    if not callable(target):
        raise _InternalError(
            f"command '{command}' exposes no '{_COMMAND_TARGET}' callable"
        )
    return cast("Command", target)


def _write_error(message: str) -> None:
    """Write one F1 error line to stderr."""
    emit(
        _PROGRAM,
        message,
        level=Level.ERROR,
        palette=palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
