"""The ``nucleus test`` entry point: flags, discovery, execution, and status.

A caller mistake or a failed step exits 1, and a malformed
``NUCLEUS_STEP_TIMEOUT`` exits 2.
"""

import os
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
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
from nucleus_test import report, runner
from nucleus_test.checks import registered as registered_steps
from nucleus_test.registration import RunContext, host_capability_unmet

"""Public API of this module."""
__all__ = ("main",)

"""The label every line this command writes carries."""
_COMMAND = "test"

"""The usage line and description printed for ``--help`` and a usage error."""
_USAGE = """usage: nucleus test [-h|--help] [-q|--quiet] [--fail-fast|--no-fail-fast] [--only-steps=<ids>] [--list-steps]
  Run the repository test suite. With --quiet, suppress step start/finish lines and the passing verdict (failures always shown). --fail-fast exits immediately on first failure (default); --no-fail-fast accumulates all failures. --only-steps=<ids> runs only the steps with the given comma-separated IDs. --list-steps prints registered step IDs.
"""

"""The exit code for a caller mistake and for a failed step."""
_FAILURE_EXIT = 1

"""The exit code for a malformed timeout."""
_TIMEOUT_EXIT = 2

"""The per-step deadline when the environment sets none."""
_DEFAULT_TIMEOUT = 600

"""The environment variable that overrides the base per-step deadline."""
_TIMEOUT_ENV = "NUCLEUS_STEP_TIMEOUT"


@dataclass(frozen=True, slots=True)
class _Options:
    """The runner arguments ``main`` resolved before touching the tree."""

    help: bool
    list_steps: bool
    only: tuple[str, ...] | None
    quiet: bool
    fail_fast: bool


def main(invocation: Invocation) -> int:
    """Run ``nucleus test`` and return its exit code, never raising for a caller mistake.

    A bare invocation runs the suite; ``-h``/``--help`` prints the usage and
    exits 0, and so does ``--list-steps``. An unknown argument or unknown step
    id exits 1, a malformed timeout exits 2, and a missing tool or an
    undiscoverable checkout exits 1.
    """
    paint = output.palette()
    try:
        options = _parse(invocation)
        if options.help:
            sys.stdout.write(_USAGE)
            return 0
        if options.list_steps:
            for step in registered_steps():
                sys.stdout.write(f"{step.id}\n")
            return 0
        steps = registered_steps()
        chosen = steps if options.only is None else _select(steps, options.only)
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
    """Return the options ``invocation`` carries, or raise ``UsageError``.

    The precedence between the two spellings of a pair is explicit rather than
    positional: a set-only conflict resolves to the positive flag, whichever
    order dispatch recorded, and a token after the command overrides it in the
    order the caller wrote. The deadline is not read here, so ``--help`` and
    ``--list-steps`` answer even when ``NUCLEUS_STEP_TIMEOUT`` is malformed.
    """
    unsupported = invocation.flags - COMMAND_FLAGS[_COMMAND]
    if unsupported:
        name = min(unsupported)
        raise UsageError(f"--{name} is not supported by nucleus test")
    only = (
        _ids(invocation.values["only-steps"])
        if "only-steps" in invocation.values
        else None
    )
    help_requested = False
    list_steps = "list-steps" in invocation.flags
    quiet = "quiet" in invocation.flags
    fail_fast = "no-fail-fast" not in invocation.flags
    if "fail-fast" in invocation.flags:
        fail_fast = True
    index = 0
    while index < len(invocation.args):
        token = invocation.args[index]
        if token in ("-h", "--help"):
            help_requested = True
        elif token in ("-q", "--quiet"):
            quiet = True
        elif token == "--fail-fast":
            fail_fast = True
        elif token == "--no-fail-fast":
            fail_fast = False
        elif token == "--list-steps":
            list_steps = True
        elif token == "--only-steps":
            if index + 1 >= len(invocation.args):
                raise UsageError("--only-steps needs a value")
            index += 1
            only = _ids(invocation.args[index])
        elif token.startswith("--only-steps="):
            only = _ids(token.removeprefix("--only-steps="))
        elif token.startswith("-"):
            raise UsageError(f"unsupported argument '{token}'")
        elif not token.startswith("-"):
            # WHY an error rather than a path: `nucleus test` runs the whole
            # suite and takes no positional argument.
            raise UsageError(f"unexpected argument '{token}'")
        index += 1
    return _Options(
        help=help_requested,
        list_steps=list_steps,
        only=only,
        quiet=quiet,
        fail_fast=fail_fast,
    )


def _ids(raw: str) -> tuple[str, ...]:
    """Split a comma-separated step list, trimming and dropping empty entries."""
    return tuple(part.strip() for part in raw.split(",") if part.strip())


def _select(
    steps: Sequence[Step[RunContext]], ids: Sequence[str]
) -> tuple[Step[RunContext], ...]:
    """Return the steps ``ids`` names, with the surface's id key."""
    return select(steps, ids, key=lambda step: step.id, label="id")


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


def _timeout() -> int | None:
    """Return the base per-step deadline, or ``None`` when the caller disabled it."""
    seconds = _whole_seconds(_TIMEOUT_ENV, _DEFAULT_TIMEOUT)
    return None if seconds == 0 else seconds


def _run(
    steps: tuple[Step[RunContext], ...],
    chosen: tuple[Step[RunContext], ...],
    options: _Options,
    paint: Palette,
) -> int:
    """Prepare the run, dispatch the selected steps, and report the verdict."""
    timeout = _timeout()
    runner.preflight(steps, chosen, explicit=options.only is not None)
    repo_root = repo.repository_root()
    _announce_pin()
    for step in steps:
        if step.prepare is None or not _host_capabilities_met(step):
            continue
        if step.prepare(repo_root) != 0:
            raise runner.RunnerError(
                f"step {step.number:02d} ({step.id}) could not prepare its inputs"
            )
    settings = runner.Options(
        only=options.only,
        quiet=options.quiet,
        fail_fast=options.fail_fast,
        timeout=timeout,
    )
    with tempfile.TemporaryDirectory(prefix="nucleus-test-") as temporary:
        files = runner.prepare(repo_root, Path(temporary))
        return runner.dispatch(steps, chosen, settings, repo_root, files)


def _host_capabilities_met(step: Step[RunContext]) -> bool:
    """Return whether every host-capability prerequisite of ``step`` holds here.

    A prepare hook runs for every step before dispatch and before any
    prerequisite is evaluated, because a preparable input is exactly what a
    hook supplies: on CI the configuration eval's hook makes the machine key
    that step's own prerequisite asks about. A host capability is the other
    kind, and no hook installs Nix on Windows, so running that step's prepare
    there would only turn a clean skip into a crash. The full unmet set is not
    the question: filtering by it would skip every provisioning hook.
    """
    return not any(host_capability_unmet(token) for token in step.requires)


def _announce_pin() -> None:
    """Write the ``nix pinning`` lines that report the pin state before dispatch."""
    if bool(os.environ.get("NUCLEUS_PINNED_NIXPKGS")):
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
