"""The ``nucleus test`` entry point: flags, discovery, execution, and status.

The surface is the one the POSIX shell runner published, including its exit
codes: a caller mistake or a failed step exits 1, and a malformed
``NUCLEUS_STEP_TIMEOUT`` exits 2. The usage text is byte-identical to what that
runner printed, because the command must not change what a caller reads.

``NUCLEUS_STEP_PROGRESS_INTERVAL`` is still validated so a bad value fails where
it always did. Its heartbeat line is not emitted: the shell polled a work queue
every quarter second, and this runner starts one step at a time in this process,
so there is no queue to report on.
"""

import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from nucleus import Invocation
from nucleus.core import output, repo
from nucleus.core.output import Level, Palette
from nucleus_test import report, runner
from nucleus_test.checks import registered as registered_steps
from nucleus_test.registration import Registered
from nucleus_test.steps import UsageError, select

"""Public API of this module."""
__all__ = ("main",)

"""The label every line this command writes carries."""
_COMMAND = "test"

"""The usage line and description printed for ``--help`` and a usage error.

The usage line keeps the ``test.sh`` program name the shell runner printed, and
the description is its text unchanged, because a caller scripting against that
output must keep reading the same bytes.
"""
_USAGE = """usage: test.sh [-h|--help] [-q|--quiet] [--fail-fast|--no-fail-fast] [--verbose[=<ids>]] [--no-verbose] [--only-steps=<ids>] [--list-steps]
  Run the repository test suite. With --quiet, suppress success/progress output across applicable steps (failures always shown). With --verbose, stream all step output (default: headers + summaries only). --verbose=<ids> streams only the specified comma-separated step IDs. --fail-fast exits immediately on first failure (default); --no-fail-fast accumulates all failures. --only-steps=<ids> runs only the steps with the given comma-separated IDs. --list-steps prints registered step IDs.
"""

"""The exit code for a caller mistake and for a failed step."""
_FAILURE_EXIT = 1

"""The exit code for a malformed timeout, which the shell runner also used."""
_TIMEOUT_EXIT = 2

"""The per-step deadline the shell runner uses when the environment sets none."""
_DEFAULT_TIMEOUT = 600

"""The environment variable that overrides the base per-step deadline."""
_TIMEOUT_ENV = "NUCLEUS_STEP_TIMEOUT"

"""The environment variable that sets the progress heartbeat interval."""
_PROGRESS_ENV = "NUCLEUS_STEP_PROGRESS_INTERVAL"


@dataclass(frozen=True, slots=True)
class _Options:
    """The runner arguments ``main`` resolved before touching the tree."""

    help: bool
    list_steps: bool
    only: tuple[str, ...] | None
    quiet: bool
    fail_fast: bool
    verbose_ids: tuple[str, ...]
    timeout: int | None
    has_args: bool


def main(invocation: Invocation) -> int:
    """Run ``nucleus test`` and return its exit code, never raising for a caller mistake.

    A bare invocation runs the suite; ``-h``/``--help`` prints the usage and
    exits 0, and so does ``--list-steps``. An unknown argument, an unknown step
    id, or a malformed timeout exits 1 or 2 as the shell script did, and a
    missing tool or an undiscoverable checkout exits 1.
    """
    paint = output.palette()
    try:
        options = _parse(invocation)
        if options.help:
            sys.stdout.write(_USAGE)
            return 0
        if options.list_steps:
            for step in registered_steps():
                sys.stdout.write(f"{step.step_id}\n")
            return 0
        steps = registered_steps()
        chosen = steps if options.only is None else select(steps, options.only)
        return _run(steps, chosen, options, paint)
    except UsageError as error:
        _usage_error(error, paint)
        return _FAILURE_EXIT
    except _MalformedSeconds as error:
        report.print_error(str(error), paint=paint)
        return _TIMEOUT_EXIT
    except (runner.RunnerError, repo.RepositoryError) as error:
        report.print_error(str(error), paint=paint)
        return _FAILURE_EXIT


def _parse(invocation: Invocation) -> _Options:
    """Return the options ``invocation`` carries, or raise ``UsageError``."""
    supported = {
        "fail-fast",
        "help",
        "list-steps",
        "no-fail-fast",
        "no-verbose",
        "only-steps",
        "quiet",
        "verbose",
    }
    unsupported = invocation.flags - supported
    if unsupported:
        name = sorted(unsupported)[0]
        raise UsageError(f"--{name} is not supported by nucleus test")
    only = (
        _ids(invocation.values["only-steps"])
        if "only-steps" in invocation.values
        else None
    )
    verbose_ids = (
        _ids(invocation.values["verbose"]) or ("*",)
        if "verbose" in invocation.flags
        else ()
    )
    help_requested = False
    list_steps = "list-steps" in invocation.flags
    quiet = "quiet" in invocation.flags
    fail_fast = "no-fail-fast" not in invocation.flags
    if "fail-fast" in invocation.flags:
        fail_fast = True
    for token in invocation.args:
        if token in ("-h", "--help"):
            help_requested = True
        elif token in ("-q", "--quiet"):
            quiet = True
        elif token == "--fail-fast":
            fail_fast = True
        elif token == "--no-fail-fast":
            fail_fast = False
        elif token == "--verbose":
            verbose_ids = ("*",)
        elif token.startswith("--verbose="):
            verbose_ids = _ids(token.removeprefix("--verbose="))
        elif token == "--list-steps":
            list_steps = True
        elif token == "--no-verbose":
            verbose_ids = ()
        elif token.startswith("--only-steps="):
            only = _ids(token.removeprefix("--only-steps="))
        elif token.startswith("-"):
            raise UsageError(f"unsupported argument '{token}'")
        else:
            # WHY an error rather than a path: `nucleus test` runs the whole
            # suite and takes no positional argument, exactly as the shell did.
            raise UsageError(f"unexpected argument '{token}'")
    return _Options(
        help=help_requested,
        list_steps=list_steps,
        only=only,
        quiet=quiet,
        fail_fast=fail_fast,
        verbose_ids=verbose_ids,
        timeout=_timeout(),
        has_args=False,
    )


def _ids(raw: str) -> tuple[str, ...]:
    """Split a comma-separated step list, trimming and collapsing as the shell did."""
    return tuple(part.strip() for part in raw.split(",") if part.strip())


def _whole_seconds(name: str, default: int) -> int:
    """Return ``name`` as a whole number, or ``default`` when it is unset."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    if not raw.isdigit():
        raise _MalformedSeconds(name, raw)
    return int(raw)


class _MalformedSeconds(Exception):
    """A whole-seconds environment variable held something else."""

    def __init__(self, name: str, raw: str) -> None:
        """Name the variable and the value that was refused."""
        super().__init__(f"{name} must be whole seconds (got '{raw}')")
        self.name = name


def _timeout() -> int | None:
    """Return the base per-step deadline, or ``None`` when the caller disabled it."""
    seconds = _whole_seconds(_TIMEOUT_ENV, _DEFAULT_TIMEOUT)
    return None if seconds == 0 else seconds


def _progress_interval() -> int:
    """Return the progress heartbeat interval, refusing a value the shell refused."""
    return _whole_seconds(_PROGRESS_ENV, 15)


def _run(
    steps: tuple[Registered, ...],
    chosen: tuple[Registered, ...],
    options: _Options,
    paint: Palette,
) -> int:
    """Prepare the run, dispatch the selected steps, and report the verdict."""
    _progress_interval()
    runner.preflight()
    repo_root = repo.repository_root()
    _announce_pin()
    for step in steps:
        if step.prepare is None:
            continue
        if step.prepare(repo_root) != 0:
            raise runner.RunnerError(
                f"step {step.number:02d} ({step.step_id}) could not prepare its inputs"
            )
    settings = runner.Options(
        only=options.only,
        quiet=options.quiet,
        fail_fast=options.fail_fast,
        verbose_ids=options.verbose_ids,
        timeout=options.timeout,
        has_args=options.has_args,
    )
    with tempfile.TemporaryDirectory(prefix="nucleus-test-") as temporary:
        files = runner.prepare(repo_root, Path(temporary))
        return runner.run(steps, chosen, repo_root, files, settings, paint)


def _announce_pin() -> None:
    """Write the two ``nix pinning`` lines the shell printed before dispatch."""
    if os.environ.get("NUCLEUS_PINNED_NIXPKGS"):
        report.print_message("nix pinning: pinned (NUCLEUS_PINNED_NIXPKGS set)")
        return
    report.print_message(
        "nix pinning: unpinned (will resolve from flakeInputs when needed)"
    )
    report.print_message(
        "nix pinning hint: if fetch/GC/403 blocks resolution, rerun with "
        'NUCLEUS_PINNED_NIXPKGS="$NIX_PATH_PIN" nucleus test '
        "(no NIX_PATH=, no nix_path prefix)"
    )


def _usage_error(error: Exception, paint: Palette) -> None:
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
