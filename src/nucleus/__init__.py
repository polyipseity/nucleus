"""Nucleus core library and command dispatcher."""

import importlib
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from importlib import metadata
from types import MappingProxyType, ModuleType
from typing import cast

from nucleus.core import sudo
from nucleus.core.cli import (
    ROOT_OPTIONS,
    CommandSpec,
    Option,
    OptionValue,
    Subcommand,
    UsageError,
    fail_usage,
    parse,
    parse_prefix,
    render_usage,
    write_help,
)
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

"""The attribute a command module exposes for its grammar."""
_COMMAND_SPEC = "COMMAND_SPEC"

"""The exit code for a broken installation, which no caller mistake can fix."""
_INTERNAL_EXIT = 1

"""The one-line top-level help description."""
_TOP_SUMMARY = "Declarative cross-host provisioning."


@dataclass(frozen=True, slots=True)
class Invocation:
    """One resolved call: the command, its arguments, and the flags before it."""

    command: str
    args: tuple[str, ...]
    flags: frozenset[str]
    values: Mapping[str, str]
    prefix: tuple[tuple[str, OptionValue], ...] = ()

    def __post_init__(self) -> None:
        """Freeze ``values`` so no caller can change an invocation after the parse."""
        object.__setattr__(self, "values", MappingProxyType(dict(self.values)))


class _InternalError(Exception):
    """A broken installation that ends the run with the hard-error exit code."""


def _command_modules(
    command_modules: Mapping[str, str] | None,
) -> dict[str, ModuleType]:
    """Return the loaded module for every registered command."""
    modules: dict[str, ModuleType] = {}
    if command_modules is not None:
        for command, module_path in command_modules.items():
            modules[command] = _mapped_module(command, module_path)
        return modules
    try:
        points = tuple(metadata.entry_points(group=_ENTRY_POINT_GROUP))
    except Exception as error:
        raise _InternalError(
            f"cannot read the {_ENTRY_POINT_GROUP} entry points: {error}"
        ) from error
    for point in points:
        try:
            loaded = point.load()
        except Exception as error:
            raise _InternalError(
                f"command '{point.name}' failed to load: {error}"
            ) from error
        if not isinstance(loaded, ModuleType):
            raise _InternalError(
                f"command '{point.name}' registers {type(loaded).__name__}, not a module"
            )
        modules[point.name] = loaded
    return modules


def _module_spec(module: ModuleType, command: str) -> CommandSpec:
    """Return the CommandSpec exposed by ``module`` or fail the installation."""
    try:
        value = getattr(module, _COMMAND_SPEC, None)
    except Exception as error:
        raise _InternalError(
            f"command '{command}' failed to provide '{_COMMAND_SPEC}': {error}"
        ) from error
    if value is None:
        raise _InternalError(
            f"command '{command}' exposes no '{_COMMAND_SPEC}' declaration"
        )
    if not isinstance(value, CommandSpec):
        raise _InternalError(
            f"command '{command}' exposes a {_COMMAND_SPEC} that is not a CommandSpec"
        )
    return cast("CommandSpec", value)


def _top_spec(specs: Mapping[str, CommandSpec]) -> CommandSpec:
    """Build the top-level help grammar with command-labelled option forms."""
    groups: dict[tuple[object, ...], dict[str, object]] = {}
    for name in sorted(specs):
        spec = specs[name]
        for option in spec.options:
            if option.long in ("--help", "-h"):
                continue
            signature: tuple[object, ...] = (
                option.long,
                option.short,
                option.takes_value,
                option.optional_value,
                option.repeatable,
                option.choices,
                option.negates,
                option.hidden,
                option.metavar,
                option.value_type,
                option.value_source,
                option.platforms,
            )
            group: dict[str, object] | None = groups.get(signature)
            if group is None:
                created: dict[str, object] = {
                    "commands": [],
                    "helps": [],
                    "option": option,
                }
                groups[signature] = created
                group = created
            commands = cast("list[str]", group["commands"])
            if name not in commands:
                commands.append(name)
            helps = cast("list[str]", group["helps"])
            if option.help and option.help not in helps:
                helps.append(option.help)
    options: list[Option] = []
    for group in groups.values():
        option = cast("Option", group["option"])
        commands = cast("list[str]", group["commands"])
        helps = cast("list[str]", group["helps"])
        base = "; ".join(helps)
        label = f"commands: {', '.join(commands)}"
        description = f"{base} ({label})" if base else label
        options.append(
            Option(
                long=option.long,
                short=option.short,
                dest=option.long.removeprefix("--"),
                takes_value=option.takes_value,
                repeatable=option.repeatable,
                choices=option.choices,
                optional_value=option.optional_value,
                negates=option.negates,
                help=description,
                hidden=option.hidden,
                metavar=option.metavar,
                value_type=option.value_type,
                value_source=option.value_source,
                platforms=option.platforms,
            )
        )
    options.extend(ROOT_OPTIONS)
    options.sort(key=lambda item: (item.long, item.takes_value, item.optional_value))
    help_option = Option(
        long="--help",
        short="-h",
        dest="help",
        takes_value=False,
        help="Show help.",
    )
    subcommands = tuple(
        Subcommand(
            name=name,
            summary=spec.summary,
            handler=name,
            passthrough=True,
        )
        for name, spec in sorted(specs.items())
    )
    return CommandSpec(
        name=_PROGRAM,
        summary=_TOP_SUMMARY,
        description=_TOP_SUMMARY,
        options=(help_option, *options),
        subcommands=subcommands,
    )


def _with_root_options(spec: CommandSpec) -> CommandSpec:
    """Return ``spec`` with the root options added where not already declared."""
    declared = {option.long for option in spec.options}
    extra = tuple(option for option in ROOT_OPTIONS if option.long not in declared)
    return replace(spec, options=(*spec.options, *extra))


def _resolve_top(
    specs: Mapping[str, CommandSpec], top: CommandSpec, tokens: Sequence[str]
) -> tuple[str, tuple[str, ...], tuple[tuple[str, OptionValue], ...]] | int:
    """Resolve the command token and its pre-command options, or render root help."""
    tokens = tuple(tokens)
    errors: list[UsageError] = []
    for index, token in enumerate(tokens):
        spec = specs.get(token)
        if spec is None:
            continue
        try:
            prefix = parse_prefix(_with_root_options(spec), tokens[:index])
        except UsageError as error:
            errors.append(error)
            continue
        if any(key == "help" for key, _raw in prefix):
            parsed_help = parse(
                spec,
                (*tokens[index + 1 :], "--help"),
                prefix_active=True,
            )
            return write_help(spec, parsed_help.command)
        return token, tokens[index + 1 :], prefix
    parsed = parse(top, tokens)
    if parsed.help:
        return write_help(top, parsed.command)
    if not parsed.command:
        error = UsageError(
            f"no command given (try {_PROGRAM} --help)",
            render_usage(top),
        )
        return fail_usage(top, error)
    if errors:
        raise errors[0]
    raise UsageError(
        f"unknown command '{parsed.command[0]}'",
        render_usage(top),
    )


def main(
    argv: Sequence[str] | None = None,
    *,
    command_modules: Mapping[str, str] | None = None,
) -> int:
    """Run ``nucleus`` and return its exit code."""
    tokens = tuple(sys.argv[1:] if argv is None else argv)
    try:
        modules = _command_modules(command_modules)
        specs = {name: _module_spec(module, name) for name, module in modules.items()}
        spec = _top_spec(specs)
    except _InternalError as error:
        _write_error(str(error))
        return _INTERNAL_EXIT
    try:
        resolved = _resolve_top(specs, spec, tokens)
    except UsageError as error:
        return fail_usage(spec, error)
    if isinstance(resolved, int):
        return resolved
    command, args, prefix = resolved
    noninteractive = [item for item in prefix if item[0] == "non-interactive"]
    if len(noninteractive) > 1:
        return fail_usage(
            spec,
            UsageError("--non-interactive may be given only once", render_usage(spec)),
        )
    if noninteractive:
        prefix = tuple(item for item in prefix if item[0] != "non-interactive")
    flags: set[str] = set()
    values: dict[str, str] = {}
    for key, raw in prefix:
        if key == "help":
            continue
        if raw is True:
            flags.add(key)
        elif isinstance(raw, str):
            values[key] = raw
    invocation = Invocation(
        command=command,
        args=args,
        flags=frozenset(flags),
        values=values,
        prefix=prefix,
    )
    prior = os.environ.get(sudo.NONINTERACTIVE_ENV)
    if noninteractive:
        os.environ[sudo.NONINTERACTIVE_ENV] = "1"
    try:
        return _dispatch(invocation, modules)
    except _InternalError as error:
        _write_error(str(error))
        return _INTERNAL_EXIT
    finally:
        if noninteractive:
            if prior is None:
                os.environ.pop(sudo.NONINTERACTIVE_ENV, None)
            else:
                os.environ[sudo.NONINTERACTIVE_ENV] = prior


def _dispatch(invocation: Invocation, modules: Mapping[str, ModuleType]) -> int:
    """Call the module for ``invocation.command`` and return its exit code."""
    module = modules.get(invocation.command)
    if module is None:
        raise _InternalError(
            f"command '{invocation.command}' has no {_ENTRY_POINT_GROUP} entry point"
        )
    target = _command_target(module, invocation.command)
    return target(invocation)


def _mapped_module(command: str, module_path: str) -> ModuleType:
    """Import the module ``command_modules`` maps ``command`` to."""
    # WHY: importing a command package can fail for reasons the caller cannot
    # see, such as a syntax error; report it rather than print a traceback.
    try:
        return importlib.import_module(module_path)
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
