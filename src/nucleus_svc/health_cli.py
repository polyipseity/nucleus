"""The ``nucleus svc health`` verbs: one record operation per invocation.

The record format has one owner, :mod:`nucleus_svc.health_records`, and Windows
reads the same files. Each operation runs against the :class:`HealthStore` bound
to the instance row's registry scope, and an optional ``--user`` or ``--system``
must agree with that row rather than choosing a store. This module is the argv
surface the POSIX activation scripts and their suites use, so a caller learns a
command instead of sourcing a shell library that would be a second copy of the
format.

``is-blocked`` answers by status (0 blocked, 1 not); the rest print one value or
write one transition.
"""

import os
import shlex
from collections.abc import Callable, Mapping, Sequence

from nucleus.core import cli as core_cli
from nucleus.core import stream, sudo
from nucleus.core.cli import Option, Positional, Subcommand
from nucleus.core.command import command_argv
from nucleus_svc import console, context, health_records, registry

"""Public API of this module."""
__all__ = (
    "HEALTH_SUBCOMMANDS",
    "MUTATING_VERBS",
    "elevation_required",
    "mutate",
    "run",
    "run_elevated",
    "scope_for",
    "validate",
)

"""The environment entries forwarded into an elevated child."""
_FORWARDED_ENV = (
    "NUCLEUS_HOST",
    "NUCLEUS_SERVICES_JSON",
    "NUCLEUS_REPO_ROOT",
    "NUCLEUS_USER_ROOT",
    "NUCLEUS_LOG_DIR",
    "NUCLEUS_SYSTEM_LOG_DIR",
    "NUCLEUS_NONINTERACTIVE",
)

"""The health verbs that mutate a record and need elevation for the SYSTEM scope."""
MUTATING_VERBS = frozenset({"clear", "set-blocked"})

"""The ``--system`` option: Assert the target runs under the SYSTEM scope."""
_SYSTEM = Option(
    long="--system",
    short=None,
    dest="system",
    takes_value=False,
    help="Assert the instance runs under the SYSTEM scope.",
)

"""The ``--user`` option: Assert the target runs under the USER scope."""
_USER = Option(
    long="--user",
    short=None,
    dest="user",
    takes_value=False,
    help="Assert the instance runs under the USER scope.",
)

"""The usage line the health verbs report a flag contradiction under."""
_USAGE = "usage: nucleus svc health <verb>"

"""Positional argument names for each health subcommand."""
_ARITY: Mapping[str, tuple[str, ...]] = {
    "clear": ("instance",),
    "field": ("instance", "field"),
    "is-blocked": ("instance",),
    "set-blocked": ("instance", "class", "remedy"),
    "state-file": ("instance",),
}

"""Help summaries for each health subcommand."""
_HELP: Mapping[str, str] = {
    "clear": "Clear block state and restart history for one instance.",
    "field": "Print one field of an instance health record.",
    "is-blocked": "Answer by status: 0 when blocked, 1 otherwise.",
    "set-blocked": "Record a failure class and remedy for one instance.",
    "state-file": "Print the file holding an instance health record.",
}

"""The health-check subcommand declarations."""
HEALTH_SUBCOMMANDS = tuple(
    Subcommand(
        name=name,
        summary=_HELP[name],
        handler=name,
        options=(_USER, _SYSTEM),
        positionals=tuple(
            Positional(name=argument, required=True) for argument in _ARITY[name]
        ),
    )
    for name in _ARITY
)


def validate(parsed: core_cli.Parsed) -> tuple[str, tuple[str, ...]]:
    """Return the requested verb and its arguments, refusing missing arity."""
    if not parsed.command or parsed.command[-1] not in _VERBS:
        raise core_cli.UsageError(
            "missing action (clear, field, is-blocked, set-blocked, state-file)",
            _USAGE,
        )
    verb = parsed.command[-1]
    arguments: list[str] = []
    for name in _ARITY[verb]:
        raw = parsed.values.get(name)
        if not isinstance(raw, str) or not raw:
            raise core_cli.UsageError(f"missing required argument '{name}'", _USAGE)
        arguments.append(raw)
    return verb, tuple(arguments)


def run(
    parsed: core_cli.Parsed,
    *,
    registry: registry.Registry,
    elevated: bool,
    sudo_available: bool,
    sudo_prefix: Sequence[str],
    reentry_arguments: Sequence[str],
) -> int:
    """Execute one parsed health verb and return its status."""
    verb, arguments = validate(parsed)
    handler = _VERBS[verb][1]
    scope = scope_for(parsed, arguments[0], registry)
    if verb in MUTATING_VERBS:
        return mutate(
            scope,
            lambda store: handler(arguments, store),
            elevated=elevated,
            sudo_available=sudo_available,
            sudo_prefix=sudo_prefix,
            reentry_arguments=reentry_arguments,
        )
    store = health_records.HealthStore.for_scope(scope)
    return handler(arguments, store)


def mutate(
    scope: health_records.Scope,
    operation: Callable[[health_records.HealthStore], int],
    *,
    elevated: bool,
    sudo_available: bool,
    sudo_prefix: Sequence[str],
    reentry_arguments: Sequence[str],
) -> int:
    """Run a health mutation in its scope store, replaying SYSTEM through sudo."""
    if scope == "system" and not elevated:
        command = ("nucleus", "svc", *reentry_arguments)
        if not sudo_available:
            raise console.SvcError(
                f"{elevation_required(command)}; sudo is not on PATH"
            )
        if not sudo_prefix:
            raise console.SvcError(
                f"{elevation_required(command)}; no sudo session is active"
            )
        return run_elevated(reentry_arguments)
    return operation(health_records.HealthStore.for_scope(scope))


def scope_for(
    parsed: core_cli.Parsed,
    instance: str,
    loaded: registry.Registry,
) -> health_records.Scope:
    """Return the store scope of ``instance``'s registry row, refusing a conflict."""
    scope = registry.scope_of(loaded, instance)
    user = core_cli.flag(parsed, "user")
    system = core_cli.flag(parsed, "system")
    if user and system:
        raise core_cli.UsageError("--system and --user cannot be combined", _USAGE)
    if user and scope != "user":
        raise core_cli.UsageError(
            f"--user contradicts the registry row scope '{scope}' for {instance}",
            _USAGE,
        )
    if system and scope != "system":
        raise core_cli.UsageError(
            f"--system contradicts the registry row scope '{scope}' for {instance}",
            _USAGE,
        )
    return scope


def elevation_required(command: Sequence[str]) -> str:
    """Return the concrete refusal for a SYSTEM health mutation without elevation."""
    return f"{shlex.join(command)} requires elevation"


def run_elevated(arguments: Sequence[str]) -> int:
    """Re-enter ``nucleus svc`` strictly under the central strict sudo prefix."""
    forwarded = {
        name: os.environ[name] for name in _FORWARDED_ENV if name in os.environ
    }
    marked = sudo.with_noninteractive_env(forwarded)
    source_root = context.repository_root() / "src"
    argv = (
        *sudo.SUDO_PREFIX,
        "env",
        *(f"{name}={value}" for name, value in marked.items()),
        *command_argv(source_root, "svc", *arguments),
    )
    shown = shlex.join(("nucleus", "svc", *arguments))
    try:
        completed = stream.run(
            argv,
            display=stream.Display.LIVE,
            label="svc",
            check=False,
        )
    except OSError as error:
        raise console.SvcError(f"{shown} failed: {error}") from error
    if not completed.ok:
        console.error_line(f"{shown} failed with status {completed.returncode}")
    return completed.returncode


def _clear(rest: tuple[str, ...], store: health_records.HealthStore) -> int:
    """Clear block state and restart history, leaving the record stopped."""
    store.clear(rest[0])
    return 0


def _field(rest: tuple[str, ...], store: health_records.HealthStore) -> int:
    """Print one field of the instance's record, empty when the record is absent."""
    print(_field_text(store.field(rest[0], rest[1])))
    return 0


def _field_text(value: object) -> str:
    """Return one stored field value as the health verb prints it."""
    if value is None or value is False:
        return ""
    if value is True:
        return "true"
    if isinstance(value, str | int | float):
        return str(value)
    return ""


def _is_blocked(rest: tuple[str, ...], store: health_records.HealthStore) -> int:
    """Answer by status: 0 when a block from this boot still stands, 1 otherwise."""
    return 0 if store.is_blocked(rest[0]) else 1


def _set_blocked(rest: tuple[str, ...], store: health_records.HealthStore) -> int:
    """Block the instance with a failure class and the remedy an operator applies."""
    store.set_blocked(rest[0], rest[1], rest[2])
    return 0


def _state_file(rest: tuple[str, ...], store: health_records.HealthStore) -> int:
    """Print the file holding the instance's record."""
    print(store.state_file(rest[0]))
    return 0


"""Every verb, with the argument count it takes and the operation it performs."""
_VERBS: Mapping[
    str,
    tuple[
        int,
        Callable[[tuple[str, ...], health_records.HealthStore], int],
    ],
] = {
    "clear": (1, _clear),
    "field": (2, _field),
    "is-blocked": (1, _is_blocked),
    "set-blocked": (3, _set_blocked),
    "state-file": (1, _state_file),
}
