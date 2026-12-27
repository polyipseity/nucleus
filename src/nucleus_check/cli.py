"""The ``nucleus check`` entry point: flags, discovery, execution, and status."""

import os
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from nucleus import Invocation
from nucleus.core import cli as core_cli
from nucleus.core import output, repo
from nucleus.core.cli import CommandSpec, Option, Parsed, Positional, Subcommand
from nucleus.core.cli import UsageError as CliUsageError
from nucleus.core.output import Level
from nucleus.core.steps import (
    Step,
    UsageError,
    select,
)
from nucleus_check import subcommands
from nucleus_check.checks import registered as registered_steps
from nucleus_check.discovery import DiscoveryError, discover
from nucleus_check.execute import RunnerError, dispatch, prepare
from nucleus_check.registration import StepContext

"""Public API of this module."""
__all__ = ("main",)

"""The label every line this command writes carries."""
_COMMAND = "check"

"""The ``--help`` option: Show help."""
_HELP = Option(
    long="--help", short="-h", dest="help", takes_value=False, help="Show help."
)

"""The ``--fail-fast`` option stopping on the first failure."""
_FAIL_FAST = (
    Option(
        long="--fail-fast",
        short=None,
        dest="fail_fast",
        takes_value=False,
        help="Exit on the first failure.",
    ),
    Option(
        long="--no-fail-fast",
        short=None,
        dest="fail_fast",
        takes_value=False,
        negates="fail_fast",
        help="Accumulate every failure.",
    ),
)

"""The ``--scoped`` option restricting checks to supplied paths."""
_SCOPE = (
    Option(
        long="--scoped",
        short=None,
        dest="scoped",
        takes_value=False,
        help="Limit the run to the given paths.",
    ),
    Option(
        long="--full",
        short=None,
        dest="full",
        takes_value=False,
        help="Force a whole-tree run even when paths are given.",
    ),
)

"""The ``--only-steps`` option selecting explicit step numbers."""
_ONLY_STEPS = Option(
    long="--only-steps",
    short=None,
    dest="only_steps",
    takes_value=True,
    value_source="steps",
    help="Run only the comma-separated step numbers.",
    metavar="IDS",
)

"""The ``--list-steps`` option printing the step table."""
_LIST_STEPS = Option(
    long="--list-steps",
    short=None,
    dest="list_steps",
    takes_value=False,
    help="Print the registered step numbers and names.",
)

"""The variadic positional paths scoping a run."""
_PATHS = (
    Positional(
        name="path", required=False, variadic=True, help="Path to scope the run."
    ),
)

"""The declarative grammar of ``nucleus check``."""
COMMAND_SPEC = CommandSpec(
    name="check",
    summary="Run repository validation checks.",
    description=(
        "Run repository validation checks. Without a subcommand, run every step. "
        "packer validates Packer templates, sh lints shell scripts, and pwsh runs "
        "the PowerShell step. --scoped limits the run to the given paths, and "
        "--full forces a whole-tree run even when paths are given (default: scoped "
        "when paths are given, full otherwise). --fail-fast exits on the first "
        "failure; --no-fail-fast accumulates every failure (default: accumulate). "
        "--online asks for the network-gated checks. --only-steps <ids> runs only "
        "the given comma-separated step numbers. --list-steps prints the "
        "registered step numbers and names."
    ),
    options=(
        _HELP,
        *_FAIL_FAST,
        *_SCOPE,
        Option(
            long="--online",
            short=None,
            dest="online",
            takes_value=False,
            help="Ask for the network-gated checks.",
        ),
        _ONLY_STEPS,
        _LIST_STEPS,
    ),
    positionals=_PATHS,
    default_action="pipeline",
    subcommands=(
        Subcommand(
            name="packer",
            summary="Validate Packer template formatting and configuration.",
            handler="packer",
            options=(
                Option(
                    long="--validate-only",
                    short=None,
                    dest="validate_only",
                    takes_value=False,
                    help="Skip the packer fmt -check phase.",
                ),
            ),
            positionals=_PATHS,
        ),
        Subcommand(
            name="sh",
            summary="Validate shell script syntax and lint quality.",
            handler="sh",
            options=(
                Option(
                    long="--scoped",
                    short=None,
                    dest="scoped",
                    takes_value=False,
                    help="Check nothing when no paths are given.",
                ),
            ),
            positionals=_PATHS,
        ),
        Subcommand(
            name="pwsh",
            summary="Run the PowerShell syntax and naming lint step.",
            handler="pwsh",
            positionals=_PATHS,
        ),
    ),
)

"""The step the ``pwsh`` subcommand runs, named by the surface's number key."""
_PWSH_STEP = "02"

"""The exit code for a caller mistake, which retrying correctly can fix."""
_USAGE_EXIT = 2

"""The exit code for a failed step."""
_FAILURE_EXIT = 1

"""The per-step deadline used when the environment sets none."""
_DEFAULT_TIMEOUT = 600


@dataclass(frozen=True, slots=True)
class _Options:
    """The runner arguments ``main`` resolved before touching the tree.

    ``scoped`` is the run's final scope: true for ``--scoped`` or a named path,
    false for ``--full`` even when paths were given. ``fail_fast`` defaults to
    false, which accumulates every failure rather than stopping at the first.
    """

    only: tuple[str, ...] | None
    list_steps: bool
    fail_fast: bool
    online: bool
    scoped: bool
    paths: tuple[str, ...]
    subcommand: str | None = None
    validate_only: bool = False


def main(invocation: Invocation) -> int:
    """Run ``nucleus check`` and return its exit code."""
    paint = output.palette()
    try:
        try:
            parsed = core_cli.parse_invocation(COMMAND_SPEC, invocation)
            if parsed.help:
                return core_cli.write_help(COMMAND_SPEC, parsed.command)
            options = _options_from_parsed(parsed)
        except CliUsageError as error:
            return core_cli.fail_usage(COMMAND_SPEC, error)
        if options.list_steps:
            _print_steps()
            return 0
        if options.subcommand is not None:
            return _run_subcommand(options)
        return _run(options)
    except UsageError as error:
        return core_cli.fail_usage(
            COMMAND_SPEC,
            CliUsageError(str(error), core_cli.render_usage(COMMAND_SPEC)),
        )
    except (DiscoveryError, RunnerError) as error:
        output.emit(
            _COMMAND,
            str(error),
            level=Level.ERROR,
            palette=paint,
            stdout=sys.stdout,
            stderr=sys.stderr,
        )
        return _FAILURE_EXIT


def _positionals(parsed: Parsed) -> tuple[str, ...]:
    """Return the variadic path positional values from ``parsed``."""
    raw = parsed.values.get("path")
    if raw is None:
        return ()
    if isinstance(raw, tuple):
        return raw
    raise TypeError("positional 'path' is not variadic")


def _options_from_parsed(parsed: Parsed) -> _Options:
    """Translate a parsed invocation into check options."""
    paths = _positionals(parsed)
    if parsed.command:
        name = parsed.command[0]
        scoped = bool(paths) or (name == "sh" and core_cli.flag(parsed, "scoped"))
        return _Options(
            only=None,
            list_steps=False,
            fail_fast=False,
            online=False,
            scoped=scoped,
            paths=paths,
            subcommand=name,
            validate_only=core_cli.flag(parsed, "validate_only"),
        )
    scoped_flag = core_cli.flag(parsed, "scoped")
    full_flag = core_cli.flag(parsed, "full")
    if scoped_flag and full_flag:
        raise CliUsageError(
            "cannot specify both --scoped and --full",
            core_cli.render_usage(COMMAND_SPEC),
        )
    only = (
        _numbers(core_cli.value(parsed, "only_steps"))
        if "only_steps" in parsed.values
        else None
    )
    return _Options(
        only=only,
        list_steps=core_cli.flag(parsed, "list_steps"),
        fail_fast=core_cli.flag(parsed, "fail_fast"),
        online=core_cli.flag(parsed, "online"),
        scoped=scoped_flag or (bool(paths) and not full_flag),
        paths=paths,
    )


def _numbers(raw: str) -> tuple[str, ...]:
    """Split a comma-separated step list, treating an empty list as no selection."""
    return tuple(part.strip() for part in raw.split(",") if part.strip())


def _timeout() -> int | None:
    """Return the per-step deadline from ``NUCLEUS_STEP_TIMEOUT``, or none when zero."""
    raw = os.environ.get("NUCLEUS_STEP_TIMEOUT")
    if raw is None:
        return _DEFAULT_TIMEOUT
    if not raw.isdigit():
        raise UsageError(f"NUCLEUS_STEP_TIMEOUT must be whole seconds (got '{raw}')")
    seconds = int(raw)
    return None if seconds == 0 else seconds


def _run(options: _Options) -> int:
    """Discover, prepare, run the selected steps, and report the table."""
    timeout = _timeout()
    repo_root = _repository_root()
    checks_dir = _checks_directory(repo_root)
    steps = discover(checks_dir, registered_steps())
    chosen = steps if options.only is None else _select(steps, options.only)
    with tempfile.TemporaryDirectory(prefix="nucleus-check-") as temporary:
        files = prepare(repo_root, Path(temporary))
        return dispatch(
            steps,
            chosen,
            repo_root=repo_root,
            files=files,
            timeout=timeout,
            paths=options.paths,
            scoped=options.scoped,
            explicit=options.only is not None,
            fail_fast=options.fail_fast,
            online=options.online,
        )


def _run_subcommand(options: _Options) -> int:
    """Run one subcommand's work and return its exit code.

    ``pwsh`` is pipeline step 02, so it runs through the same dispatch and
    reporting. ``packer`` and ``sh`` are standalone verbs, so they run their step
    bodies directly with the subcommand's own scope.
    """
    if options.subcommand == "pwsh":
        return _run(replace(options, only=(_PWSH_STEP,)))
    timeout = _timeout()
    repo_root = _repository_root()
    with tempfile.TemporaryDirectory(prefix="nucleus-check-") as temporary:
        run_dir = Path(temporary)
        if options.subcommand == "packer":
            return subcommands.packer(
                repo_root,
                run_dir,
                options.paths,
                validate_only=options.validate_only,
                timeout=timeout,
            )
        return subcommands.shell(
            repo_root,
            run_dir,
            options.paths,
            scoped=options.scoped,
            timeout=timeout,
        )


def _select(
    steps: Sequence[Step[StepContext]], numbers: Sequence[str]
) -> tuple[Step[StepContext], ...]:
    """Return the steps ``numbers`` names, with the surface's number key."""
    return select(
        steps,
        numbers,
        key=lambda step: f"{step.number:02d}",
        label="number",
    )


def _print_steps() -> None:
    """Write one line per discovered step, number then name, and run nothing."""
    repo_root = _repository_root()
    for step in discover(_checks_directory(repo_root), registered_steps()):
        sys.stdout.write(f"{step.number:02d} {step.name}\n")


def _checks_directory(repo_root: Path) -> Path:
    """Return the check-step package, where a leftover numbered shell step would sit.

    Discovery returns the registered Python steps; this directory is what it
    lists to refuse a ``NN-*.sh`` file that nothing would run, so the guard
    reads the home check-step code. WHY the repository root, not ``__file__``:
    an installed command ships a frozen store snapshot of ``src``, so the
    snapshot would be scanned while the live checkout is the tree a leftover
    step file would land in.
    """
    live = repo_root / "src" / "nucleus_check" / "checks"
    if live.is_dir():
        return live
    return Path(__file__).resolve().parent / "checks"


def _repository_root() -> Path:
    """Return the checkout the steps operate on.

    WHY the recorded file: an installed command ships a store snapshot of
    ``src``, and only the recorded path reaches the live checkout the steps must
    actually read and edit. ``nucleus.core.repo`` holds the resolution itself,
    because ``nucleus test`` needs the same answer.
    """
    try:
        return repo.repository_root()
    except repo.RepositoryError as error:
        raise RunnerError(str(error)) from error
