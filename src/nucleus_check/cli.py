"""The ``nucleus check`` entry point: flags, discovery, execution, and status."""

import os
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from nucleus import Invocation
from nucleus.core import output, repo
from nucleus.core.flags import COMMAND_FLAGS
from nucleus.core.output import Level, Palette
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

"""The usage line and description printed for ``--help`` and a usage error.

The shape is ``nucleus test``'s: one usage line, then one indented paragraph that
names every flag and the default each pair resolves to.
"""
_USAGE = """usage: nucleus check [-h|--help] [packer|sh|pwsh] [--fail-fast|--no-fail-fast] [--scoped|--full] [--online] [--verbose[=<ids>]] [--no-verbose] [--only-steps=<ids>] [--list-steps] [<path>...]
  Run repository validation checks. Without a subcommand, run every step: packer validates Packer templates (--validate-only skips the fmt phase), sh lints shell scripts, and pwsh runs the PowerShell step. --scoped limits the run to the given paths, and --full forces a whole-tree run even when paths are given (default: scoped when paths are given, full otherwise). --fail-fast exits on the first failure; --no-fail-fast accumulates every failure (default: accumulate). --verbose streams every step's output, --verbose=<ids> streams only the given comma-separated step numbers, and --no-verbose suppresses streaming (default: replay failed steps and steps that found nothing in scope). --online asks for the network-gated checks, and a step that cannot reach the network says so. --only-steps=<ids> runs only the given comma-separated step numbers. --list-steps prints the registered step numbers and names.
"""

"""The usage line and description printed for ``nucleus check packer --help``."""
_PACKER_USAGE = """usage: nucleus check packer [-h|--help] [--validate-only] [<path>...]
  Validate Packer template formatting and configuration. With no paths, check every template under src/vms/; with paths, check only those. --validate-only skips the packer fmt -check phase.
"""

"""The usage line and description printed for ``nucleus check sh --help``."""
_SHELL_USAGE = """usage: nucleus check sh [-h|--help] [--scoped] [<path>...]
  Validate shell script syntax and lint quality through treefmt. With no paths, check every tracked *.sh file; with paths, check only those. --scoped with no paths checks nothing instead of the whole tree.
"""

"""The usage line and description printed for ``nucleus check pwsh --help``."""
_PWSH_USAGE = """usage: nucleus check pwsh [-h|--help] [<path>...]
  Run the PowerShell syntax and naming lint step. With no paths, check every tracked *.ps1 file; with paths, check only those.
"""

"""The usage text each subcommand prints, keyed by its name."""
_USAGES = {
    "packer": _PACKER_USAGE,
    "sh": _SHELL_USAGE,
    "pwsh": _PWSH_USAGE,
}

"""The step the ``pwsh`` subcommand runs, named by the surface's number key."""
_PWSH_STEP = "02"

"""The exit code for a caller mistake, which retrying correctly can fix."""
_USAGE_EXIT = 2

"""The exit code for a failed step."""
_FAILURE_EXIT = 1

"""The per-step deadline the shell runner uses when the environment sets none."""
_DEFAULT_TIMEOUT = 600


@dataclass(frozen=True, slots=True)
class _Options:
    """The runner arguments ``main`` resolved before touching the tree.

    ``scoped`` is the run's final scope: true for ``--scoped`` or a named path,
    false for ``--full`` even when paths were given. ``fail_fast`` defaults to
    false, which is the shell runner's accumulate-every-failure policy.
    ``verbose_ids`` names the step numbers whose output streams live, with
    ``("*",)`` for every step and ``()`` for none.
    """

    help: bool
    only: tuple[str, ...] | None
    list_steps: bool
    fail_fast: bool
    online: bool
    scoped: bool
    verbose_ids: tuple[str, ...]
    paths: tuple[str, ...]
    subcommand: str | None = None
    validate_only: bool = False


def main(invocation: Invocation) -> int:
    """Run ``nucleus check`` and return its exit code, never raising for a caller mistake.

    A bare invocation runs the pipeline and ``-h``/``--help`` prints the usage and
    exits 0. An unknown argument, an unknown step number, both scope flags, or a
    malformed ``NUCLEUS_STEP_TIMEOUT`` exits 2; a tree that cannot be discovered
    or a step child that cannot be started exits 1.
    """
    paint = output.palette()
    try:
        options = _parse(invocation)
        if options.help:
            if options.subcommand is None:
                sys.stdout.write(_USAGE)
            else:
                sys.stdout.write(_USAGES[options.subcommand])
            return 0
        if options.list_steps:
            _print_steps()
            return 0
        if options.subcommand is not None:
            return _run_subcommand(options)
        return _run(options)
    except UsageError as error:
        _usage_error(error, paint)
        return _USAGE_EXIT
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


def _parse(invocation: Invocation) -> _Options:
    """Return the options ``invocation`` carries, or raise ``UsageError``.

    The pre-command flags arrive as a set, so a set-only conflict resolves to the
    positive spelling; a token after the command overrides it in the order the
    caller wrote. The deadline is not read here: ``--help`` and ``--list-steps``
    must answer even when ``NUCLEUS_STEP_TIMEOUT`` is malformed, so only a run
    reads it.
    """
    unsupported = invocation.flags - COMMAND_FLAGS[_COMMAND]
    if unsupported:
        name = sorted(unsupported)[0]
        raise UsageError(f"--{name} is not supported by nucleus check")
    if invocation.args[:1] in (("packer",), ("sh",), ("pwsh",)):
        return _parse_subcommand(invocation)
    only = (
        _numbers(invocation.values["only-steps"])
        if "only-steps" in invocation.values
        else None
    )
    help_requested = False
    list_steps = "list-steps" in invocation.flags
    fail_fast = "fail-fast" in invocation.flags
    online = "online" in invocation.flags
    scoped_flag = "scoped" in invocation.flags
    full_flag = "full" in invocation.flags
    verbose_ids = _pre_verbose(invocation)
    paths: list[str] = []
    index = 0
    while index < len(invocation.args):
        token = invocation.args[index]
        if token in ("-h", "--help"):
            help_requested = True
        elif token == "--fail-fast":
            fail_fast = True
        elif token == "--no-fail-fast":
            fail_fast = False
        elif token == "--scoped":
            scoped_flag = True
        elif token == "--full":
            full_flag = True
        elif token == "--online":
            online = True
        elif token == "--list-steps":
            list_steps = True
        elif token == "--only-steps":
            if index + 1 >= len(invocation.args):
                raise UsageError("--only-steps needs a value")
            index += 1
            only = _numbers(invocation.args[index])
        elif token.startswith("--only-steps="):
            only = _numbers(token.removeprefix("--only-steps="))
        elif _is_verbose(token):
            verbose_ids = _verbose_token(token, verbose_ids)
        elif token.startswith("-"):
            raise UsageError(f"unsupported argument '{token}'")
        else:
            # WHY a path rather than a usage error: the pre-commit hook appends
            # the changed files, and the shell runner passed its positional
            # arguments to every step in order. A step that ignores them is
            # unaffected; step 01 narrows its formatting to the files given.
            paths.append(token)
        index += 1
    if scoped_flag and full_flag:
        raise UsageError("cannot specify both --scoped and --full")
    return _Options(
        help=help_requested,
        only=only,
        list_steps=list_steps,
        fail_fast=fail_fast,
        online=online,
        scoped=scoped_flag or (bool(paths) and not full_flag),
        verbose_ids=verbose_ids,
        paths=tuple(paths),
    )


def _parse_subcommand(invocation: Invocation) -> _Options:
    """Return the options a subcommand's own arguments name.

    The subcommand word is the first token, as the shell entry point read it, so
    a flag written before the word belongs to the pipeline's own surface. Each
    loop stops at the first non-flag token, exactly as ``check.sh``'s subcommand
    parsers did, and the rest are paths.
    """
    name = invocation.args[0]
    rest = invocation.args[1:]
    help_requested = False
    validate_only = False
    scoped = False
    index = 0
    while index < len(rest):
        token = rest[index]
        if token in ("-h", "--help"):
            help_requested = True
        elif token == "--validate-only" and name == "packer":
            validate_only = True
        elif token == "--scoped" and name == "sh":
            scoped = True
        elif token.startswith("-"):
            raise UsageError(f"unsupported argument '{token}' for '{name}'")
        else:
            break
        index += 1
    paths = tuple(rest[index:])
    return _Options(
        help=help_requested,
        only=None,
        list_steps=False,
        fail_fast=False,
        online=False,
        scoped=bool(paths) or scoped,
        verbose_ids=(),
        paths=paths,
        subcommand=name,
        validate_only=validate_only,
    )


def _is_verbose(token: str) -> bool:
    """Return whether ``token`` is one of the streaming spellings."""
    return (
        token == "--verbose"
        or token.startswith("--verbose=")
        or token == "--no-verbose"
    )


def _pre_verbose(invocation: Invocation) -> tuple[str, ...]:
    """Return the ids a pre-command ``--verbose`` names, or ``()`` for none.

    Dispatch records the flags as a set, so their order is gone; the positive
    flag wins that conflict, and a value-less spelling streams every step.
    """
    if "verbose" in invocation.flags:
        return _numbers(invocation.values.get("verbose", "")) or ("*",)
    return ()


def _verbose_token(token: str, current: tuple[str, ...]) -> tuple[str, ...]:
    """Return the streaming selection after ``token``, in the caller's order."""
    if token == "--verbose":
        return ("*",)
    if token == "--no-verbose":
        return ()
    return _numbers(token.removeprefix("--verbose="))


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
            verbose_ids=options.verbose_ids,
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
    lists to refuse a ``NN-*.sh`` file nothing would run any more, so the guard
    reads the home check-step code has now. WHY the repository root, not
    ``__file__``: an installed command ships a frozen store snapshot of ``src``,
    so the snapshot would be scanned while the live checkout is the tree a
    leftover step file would land in.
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


def _usage_error(error: UsageError, paint: Palette) -> None:
    """Write one F1 error line and the usage to stderr."""
    output.emit(
        _COMMAND,
        str(error),
        level=Level.ERROR,
        palette=paint,
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
    sys.stderr.write(_USAGE)
