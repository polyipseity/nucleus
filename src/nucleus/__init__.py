"""Nucleus core library and command dispatcher.

``main`` is the ``nucleus`` console script: it reads the global flags that
precede the subcommand, resolves the named command through the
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

from nucleus.core.flags import COMMAND_FLAGS, COMMAND_SUMMARIES, FLAGS, Flag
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

"""The heading that opens the command list in ``--help``."""
_COMMAND_HEADING = "Commands:"

"""The heading that opens the flag list in ``--help``."""
_FLAG_HEADING = "Global flags, each honoured by the commands that declare it:"

"""The exit code for a caller mistake, which retrying correctly can fix."""
_USAGE_EXIT = 2

"""The exit code for a broken installation, which no caller mistake can fix."""
_INTERNAL_EXIT = 1

"""The single-letter flag names, keyed by the letter as the caller writes it."""
_SHORT_NAMES: Mapping[str, str] = MappingProxyType(
    {flag.short: key for key, flag in FLAGS.items() if flag.short is not None}
)
"""The flag keys at least one command honours."""
_HONOURED: frozenset[str] = frozenset(
    key for honoured in COMMAND_FLAGS.values() for key in honoured
)

"""The flags ``--help`` lists: the ones some command can actually accept."""
_HELP_FLAGS: tuple[Flag, ...] = tuple(
    flag for key, flag in FLAGS.items() if key in _HONOURED
)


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


class _UsageError(Exception):
    """A caller mistake that ends the run with the usage exit code."""


class _InternalError(Exception):
    """A broken installation that ends the run with the hard-error exit code."""


def main(
    argv: Sequence[str] | None = None,
    *,
    command_modules: Mapping[str, str] | None = None,
) -> int:
    """Run ``nucleus`` and return its exit code, never raising for a caller mistake.

    The global flags come first and then the command; every token after the
    command name is its own argument. ``--help`` before a command prints the
    usage and exits 0, while ``--help`` after one is left to that command. A
    caller mistake exits 2 and a broken installation exits 1. When
    ``command_modules`` is given, each command name maps to the Python module
    path to import instead of the ``nucleus.commands`` entry points.
    """
    tokens = tuple(sys.argv[1:] if argv is None else argv)
    try:
        invocation = _parse(tokens)
        if invocation is None:
            _write_help()
            return 0
        return _dispatch(invocation, command_modules)
    except _UsageError as error:
        _write_error(str(error))
        return _USAGE_EXIT
    except _InternalError as error:
        _write_error(str(error))
        return _INTERNAL_EXIT


def _parse(tokens: tuple[str, ...]) -> Invocation | None:
    """Return the invocation ``tokens`` name, or ``None`` when ``--help`` came first."""
    names: list[str] = []
    values: dict[str, str] = {}
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if not token.startswith("-"):
            break
        name = _flag_name(token)
        if name == "help":
            return None
        if FLAGS[name].takes_value:
            if index + 1 >= len(tokens):
                raise _UsageError(f"{FLAGS[name].long} needs a value")
            index += 1
            values[name] = tokens[index]
        names.append(name)
        index += 1
    if index >= len(tokens):
        raise _UsageError(f"no command given (try {_PROGRAM} --help)")
    command = tokens[index]
    if command not in COMMAND_FLAGS:
        raise _UsageError(f"unknown command '{command}' (try {_PROGRAM} --help)")
    honoured = COMMAND_FLAGS[command]
    for name in names:
        if name not in honoured:
            raise _UsageError(f"{FLAGS[name].long} is not honoured by '{command}'")
    return Invocation(
        command=command,
        args=tokens[index + 1 :],
        flags=frozenset(names),
        values=values,
    )


def _flag_name(token: str) -> str:
    """Return the table key ``token`` names, or raise a usage error naming it."""
    name: str
    if token.startswith("--"):
        name = token.removeprefix("--")
    else:
        short = _SHORT_NAMES.get(token)
        if short is None:
            raise _UsageError(f"unknown flag '{token}'")
        name = short
    if name not in FLAGS:
        raise _UsageError(f"unknown flag '{token}'")
    return name


def _dispatch(invocation: Invocation, command_modules: Mapping[str, str] | None) -> int:
    """Call the module for ``invocation.command`` and return its exit code."""
    module = (
        _command_module(invocation.command)
        if command_modules is None
        else _mapped_module(command_modules, invocation.command)
    )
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


def _write_help() -> None:
    """Print the public commands and the flags a command honours to stdout."""
    stdout = sys.stdout
    stdout.write(f"{_PROGRAM}: declarative cross-host provisioning\n\n")
    stdout.write(f"{_COMMAND_HEADING}\n")
    width = max(len(name) for name in COMMAND_SUMMARIES)
    for name, summary in COMMAND_SUMMARIES.items():
        stdout.write(f"  {name:<{width}}  {summary}\n")
    stdout.write(f"\n{_FLAG_HEADING}\n")
    labels = tuple(_flag_label(flag) for flag in _HELP_FLAGS)
    flag_width = max(len(label) for label in labels)
    for label, flag in zip(labels, _HELP_FLAGS, strict=True):
        stdout.write(f"  {label:<{flag_width}}  {flag.description}\n")


def _flag_label(flag: Flag) -> str:
    """Return how ``--help`` spells ``flag`` before its description."""
    short = f"-{flag.short}, " if flag.short is not None else "    "
    label = f"{short}{flag.long}"
    if not flag.takes_value:
        return label
    return f"{label} <{'|'.join(flag.choices) or 'value'}>"
