"""The ``nucleus check`` entry point: flags, discovery, execution, and status."""

import os
import sys
import tempfile
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from nucleus import Invocation
from nucleus.core import output, repo
from nucleus.core.output import Level, Palette
from nucleus_check import report
from nucleus_check.checks import registered as registered_steps
from nucleus_check.execute import Files, RunnerError, execute, prepare
from nucleus_check.steps import (
    DiscoveryError,
    Outcome,
    Status,
    Step,
    UsageError,
    discover,
    scoped_run,
    select,
    skip_state,
)

"""Public API of this module."""
__all__ = ("main",)

"""The label every line this command writes carries."""
_COMMAND = "check"

"""The usage line and description printed for ``--help`` and a usage error."""
_USAGE = """usage: nucleus check [-h|--help] [--only-steps <number>[,...]] [--scoped]
                     [--list-steps] [<path>...]
  Run repository validation steps by their number.
  --only-steps <number>[,...]  Run only these steps, in the order given.
  --scoped                     Treat the run as scoped, even with no paths.
  --list-steps                 Print each step's number and name, then exit.
  <path>...                    Pass these paths to every step as arguments.
"""

"""The exit code for a caller mistake, which retrying correctly can fix."""
_USAGE_EXIT = 2

"""The exit code for a failed step."""
_FAILURE_EXIT = 1

"""The per-step deadline the shell runner uses when the environment sets none."""
_DEFAULT_TIMEOUT = 600


@dataclass(frozen=True, slots=True)
class _Options:
    """The runner arguments ``main`` resolved before touching the tree."""

    help: bool
    only: tuple[str, ...] | None
    list_steps: bool
    scoped: bool
    timeout: int | None
    paths: tuple[str, ...]


def main(invocation: Invocation) -> int:
    """Run ``nucleus check`` and return its exit code, never raising for a caller mistake.

    A bare invocation and ``-h``/``--help`` print the usage and exit 0. An
    unknown argument, an unknown step number, or a malformed
    ``NUCLEUS_STEP_TIMEOUT`` exits 2; a tree that cannot be discovered or a
    step child that cannot be started exits 1.
    """
    paint = output.palette()
    try:
        options = _parse(invocation)
        if options.help:
            sys.stdout.write(_USAGE)
            return 0
        if options.list_steps:
            _print_steps()
            return 0
        return _run(options, paint)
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
    """Return the options ``invocation`` carries, or raise ``UsageError``."""
    unsupported = invocation.flags - {
        "help",
        "only-steps",
        "scoped",
        "list-steps",
    }
    if unsupported:
        name = sorted(unsupported)[0]
        raise UsageError(f"--{name} is not supported by nucleus check")
    only = (
        _numbers(invocation.values["only-steps"])
        if "only-steps" in invocation.values
        else None
    )
    help_requested = False
    list_steps = "list-steps" in invocation.flags
    scoped = "scoped" in invocation.flags
    args = invocation.args
    paths: list[str] = []
    index = 0
    while index < len(args):
        token = args[index]
        if token in ("-h", "--help"):
            help_requested = True
        elif token == "--scoped":
            # WHY a scope rather than no scope: the shell runner set HAS_ARGS
            # for --scoped even with no paths, so a step that reports an empty
            # scope short-circuited where a whole-tree run would have scanned.
            scoped = True
        elif token == "--list-steps":
            list_steps = True
        elif token == "--only-steps":
            if index + 1 >= len(args):
                raise UsageError("--only-steps needs a value")
            index += 1
            only = _numbers(args[index])
        elif token.startswith("--only-steps="):
            only = _numbers(token.removeprefix("--only-steps="))
        elif token.startswith("-"):
            raise UsageError(f"unsupported argument '{token}'")
        else:
            # WHY a path rather than a usage error: the pre-commit hook appends
            # the changed files, and the shell runner passed its positional
            # arguments to every step in order. A step that ignores them is
            # unaffected; step 01 narrows its formatting to the files given.
            paths.append(token)
        index += 1
    return _Options(
        help=help_requested,
        only=only,
        list_steps=list_steps,
        scoped=scoped,
        timeout=_timeout(),
        paths=tuple(paths),
    )


def _numbers(raw: str) -> tuple[str, ...] | None:
    """Split a comma-separated step list, treating an empty list as no selection."""
    tokens = tuple(part.strip() for part in raw.split(",") if part.strip())
    return tokens or None


def _timeout() -> int | None:
    """Return the per-step deadline from ``NUCLEUS_STEP_TIMEOUT``, or none when zero."""
    raw = os.environ.get("NUCLEUS_STEP_TIMEOUT")
    if raw is None:
        return _DEFAULT_TIMEOUT
    if not raw.isdigit():
        raise UsageError(f"NUCLEUS_STEP_TIMEOUT must be whole seconds (got '{raw}')")
    seconds = int(raw)
    return None if seconds == 0 else seconds


def _run(options: _Options, paint: Palette) -> int:
    """Discover, prepare, run the selected steps, and report the table."""
    repo_root = _repository_root()
    checks_dir = _checks_directory(repo_root)
    steps = discover(checks_dir / "check-steps", registered_steps())
    chosen = steps if options.only is None else select(steps, options.only)
    with tempfile.TemporaryDirectory(prefix="nucleus-check-") as temporary:
        files = prepare(repo_root, Path(temporary))
        return _run_steps(
            steps,
            chosen,
            repo_root,
            files,
            options.timeout,
            options.paths,
            options.scoped,
            options.only is not None,
            paint,
        )


def _print_steps() -> None:
    """Write one line per discovered step, number then name, and run nothing."""
    repo_root = _repository_root()
    for step in discover(
        _checks_directory(repo_root) / "check-steps", registered_steps()
    ):
        sys.stdout.write(f"{step.number:02d} {step.name}\n")


def _run_steps(
    steps: Sequence[Step],
    chosen: Sequence[Step],
    repo_root: Path,
    files: Files,
    timeout: int | None,
    paths: Sequence[str],
    scoped: bool,
    explicit: bool,
    paint: Palette,
) -> int:
    """Run ``chosen`` in order, then print the table for every discovered step.

    A step whose mode does not fit this run's scope is skipped with the reason in
    its header and a dash row, which is what ``step-runner.sh`` reported. An
    explicitly selected step runs whatever its mode: the shell checked
    ``--only-steps`` before the mode, so a caller who names a whole-repository
    step asks for it even in a scoped run.
    """
    started = time.monotonic()
    narrowed = scoped_run(scoped, paths)
    outcomes: dict[int, Outcome] = {}
    for step in chosen:
        state = None if explicit else skip_state(step, scoped=narrowed)
        report.print_header(step, paint, state=state)
        if state is not None:
            outcomes[step.number] = Outcome(
                step=step, status=Status.SKIP, detail=state, seconds=0.0
            )
            continue
        outcomes[step.number] = execute(
            step,
            repo_root=repo_root,
            files=files,
            timeout=timeout,
            arguments=paths,
            scoped=scoped,
        )
    wall_seconds = time.monotonic() - started
    table = tuple(
        outcomes.get(
            step.number,
            Outcome(step=step, status=Status.SKIP, detail="not-selected", seconds=0.0),
        )
        for step in steps
    )
    report.print_summary(table, paint=paint, wall_seconds=wall_seconds)
    failed = any(outcome.status is Status.FAIL for outcome in outcomes.values())
    return _FAILURE_EXIT if failed else 0


def _checks_directory(repo_root: Path) -> Path:
    """Return the check library directory, which holds the step twins and helpers.

    WHY the repository root, not ``__file__``: an installed command ships a
    frozen store snapshot of ``src``, so a ``__file__``-relative directory would
    discover the snapshot's steps and a step fix would not take effect until the
    next apply. The live checkout is the tree the run must exercise.
    """
    live = repo_root / "src" / "scripts" / "checks"
    if live.is_dir():
        return live
    return Path(__file__).resolve().parents[1] / "scripts" / "checks"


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
