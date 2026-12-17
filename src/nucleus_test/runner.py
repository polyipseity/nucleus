"""Preparing one test run and dispatching its steps.

This module is the test command's configuration of the shared runner: the
prepared file list, the preflight probe for the tools the steps declare, the
per-step context, and the policy that captures each body for replay. The loop,
the reporting, and the child policy live in ``nucleus.core.steps``.
"""

import os
import re
import shutil
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from nucleus.core import process
from nucleus.core.steps import (
    Capture,
    Headers,
    Order,
    Outcome,
    Policy,
    Reporter,
    RunnerError,
    Status,
    Step,
    environment,
    nix_config,
    run,
    skip_states,
    wave,
)
from nucleus.core.steps import (
    execute as execute_step,
)
from nucleus.core.tree import Tree, TreeError
from nucleus_test.registration import RunContext, prerequisite_unmet

"""Public API of this module."""
__all__ = (
    "REPORTER",
    "Files",
    "Options",
    "RunnerError",
    "dispatch",
    "execute",
    "preflight",
    "prepare",
)


"""The reporter every line ``nucleus test`` writes carries."""
REPORTER = Reporter("test", marker=False)

"""The policy's fixed knobs: skip headers up front, number order, capture, start and finish lines."""
_POLICY = Policy(
    order=Order.NUMBER,
    headers=Headers.UPFRONT,
    capture=True,
    fail_fast=True,
    progress=True,
    bound_return=False,
    scale_timeout=True,
)

"""The directory holding the Nix test files the shell's A6 exclusion skips."""
_NIX_TEST_DIRECTORY = "tests"

"""The helper library beside the test files, which is not itself a test file.

ref: allow-and-deny-lists.instructions.md#A6 -- test helper library excluded from
the namespace of test files
"""
_NIX_TEST_LIBRARY = "lib.nix"

"""The third-party modules the suites import, which the runner probes once.

WHY ``yaml`` alone: the suites that need ``jsonschema``, ``nltk``, and
``textstat`` run the ``writing-lint`` skill, which declares them in its own PEP 723
header and reaches them through ``uv run --script``. They are not dependencies of
this project, so probing this interpreter for them rejected every run while their
absence was harmless.
"""
_REQUIRED_MODULES = ("yaml",)

"""The interpreter that runs the steps, which is the one probing for modules.

WHY ``sys.executable`` and not a PATH ``python3``: a PATH lookup finds whatever
interpreter the caller's shell resolves, which is not the managed environment the
rest of the run uses. Probing it reported missing modules that the real
interpreter had, and a bare ``python3`` outside the environment reported them
missing for a different reason. The runner runs under the managed interpreter, so
that is the one to ask.
"""
_PYTHON = sys.executable

"""The no-scope convention's marker in a step's captured output.

A step that emits through ``say`` prefixes its label, so a real line reads
``test: 0 Nix files in scope``; an unlabelled line starts with the count. The
pattern matches the count after either a line start or a ``: `` label prefix.
"""
_NO_SCOPE = re.compile(r"(^|: )0 .+ in scope")


@dataclass(frozen=True, slots=True)
class Files:
    """The prepared run state every step shares: its scratch directory and inputs."""

    wave: Path
    nix_config: str
    nix_files: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Options:
    """The runner arguments ``main`` resolved before touching the tree."""

    only: tuple[str, ...] | None
    quiet: bool
    fail_fast: bool
    verbose_ids: tuple[str, ...]
    timeout: int | None


def preflight(
    steps: Sequence[Step[RunContext]],
    chosen: Sequence[Step[RunContext]],
    *,
    explicit: bool,
) -> None:
    """Fail the run once, up front, when a tool an in-scope step needs is missing.

    ``preflight_check`` required the whole tool set before dispatch rather than
    discovering a gap inside one suite, and this keeps that property: the run is
    refused before the first step starts. What changed is the set: it is the
    tools the steps this run will actually start declare, so a step a
    prerequisite skips on this host contributes nothing, and a tool only an
    out-of-scope step names is not demanded here. ``git`` is required in
    addition on every host, because the prepared file list reads it.
    """
    for tool in (*_required_tools(steps, chosen, explicit=explicit), "git"):
        if shutil.which(tool) is None:
            raise RunnerError(f"{tool} is required but was not found in PATH")
    if not _modules_available():
        raise RunnerError(
            f"{_PYTHON} is missing a package the test runtime needs "
            f"({', '.join(_REQUIRED_MODULES)})"
        )


def _required_tools(
    steps: Sequence[Step[RunContext]],
    chosen: Sequence[Step[RunContext]],
    *,
    explicit: bool,
) -> tuple[str, ...]:
    """Return every tool a step this run will start declares, sorted.

    The steps are the ones :func:`skip_states` leaves runnable, which is the
    loop's own answer to what it dispatches, so this cannot gate a step the
    loop skips.
    """
    states = skip_states(
        steps,
        chosen,
        explicit=explicit,
        scoped=False,
        unmet=prerequisite_unmet,
    )
    return tuple(
        sorted(
            {
                tool
                for step in steps
                if states[step.number] is None
                for tool in step.tools
            }
        )
    )


def _modules_available() -> bool:
    """Return whether the interpreter can import every module the suites import."""
    completed = process.run(
        (
            _PYTHON,
            "-c",
            "import " + ", ".join(_REQUIRED_MODULES),
        ),
        check=False,
    )
    return completed.ok


def prepare(repo_root: Path, run_dir: Path) -> Files:
    """Build the shared scratch directory, Nix config, and test file list.

    The list is ``find tests -name '*.nix' ! -name 'lib.nix'`` through the
    gitignore filter and a sort. The exclusion is self-pruning: once the helper
    library moves, the exclusion is stale and this fails naming it instead of
    silently scanning a directory that holds it.
    """
    if not (repo_root / _NIX_TEST_DIRECTORY / _NIX_TEST_LIBRARY).is_file():
        raise RunnerError(
            f"stale exclusion: {_NIX_TEST_DIRECTORY}/{_NIX_TEST_LIBRARY} no longer "
            "exists — remove the helper-library exclusion from the test file list"
        )
    tree = _tree(repo_root)
    try:
        found = tree.files((_NIX_TEST_DIRECTORY,), names=("*.nix",))
        kept = tuple(
            path for path in found if path.rsplit("/", 1)[-1] != _NIX_TEST_LIBRARY
        )
        nix_files = tuple(sorted(tree.gitignored(kept), key=_byte_order))
    except TreeError as error:
        raise RunnerError(f"cannot prepare the Nix test file list: {error}") from error
    return Files(
        wave=wave(run_dir),
        nix_config=nix_config(os.environ.get("NIX_CONFIG")),
        nix_files=nix_files,
    )


def execute(
    step: Step[RunContext],
    context: RunContext,
    *,
    timeout: float | None,
    arguments: Sequence[str] = (),
) -> tuple[Outcome[RunContext], Capture]:
    """Run ``step``'s body with its streams captured, and return its verdict."""
    return execute_step(
        step,
        context,
        timeout=timeout,
        capture=True,
        reporter=REPORTER,
        arguments=arguments,
        bound_return=False,
    )


def dispatch(
    steps: Sequence[Step[RunContext]],
    chosen: Sequence[Step[RunContext]],
    options: Options,
    repo_root: Path,
    files: Files,
) -> int:
    """Dispatch ``chosen`` and return the run's exit code.

    A step whose mode or prerequisite does not suit the run is skipped with the
    reason in its header and a dash row, and every such header is printed before
    the first step starts. An explicitly selected step runs whatever its mode:
    the shell checked ``--only-steps`` before the mode.
    """

    def run_one(
        step: Step[RunContext], deadline: float | None
    ) -> tuple[Outcome[RunContext], Capture]:
        """Run one step with the context its body reads."""
        context = _context(step, repo_root, files, options, deadline)
        return execute(step, context, timeout=deadline)

    return run(
        steps,
        chosen,
        explicit=options.only is not None,
        scoped=False,
        base_timeout=options.timeout,
        execute=run_one,
        reporter=REPORTER,
        policy=replace(_POLICY, fail_fast=options.fail_fast),
        unmet=prerequisite_unmet,
        verbose_ids=options.verbose_ids,
        replay=_replay(options.verbose_ids),
    )


def _replay(
    verbose_ids: Sequence[str],
) -> Callable[[Outcome[RunContext], Capture], bool]:
    """Return the rule that decides which captures the summary carries.

    A step's output is replayed when the caller asked to stream its id, when it
    failed, and when it passed having found nothing in scope, which is
    ``aggregate_results``' own three rules.
    """

    def replay(outcome: Outcome[RunContext], capture: Capture) -> bool:
        """Return whether this step's capture belongs in the summary."""
        if outcome.status is Status.FAIL:
            return True
        if "*" in verbose_ids or outcome.step.id in verbose_ids:
            return True
        return any(_NO_SCOPE.search(line) for line in capture.lines)

    return replay


def _context(
    step: Step[RunContext],
    repo_root: Path,
    files: Files,
    options: Options,
    timeout: float | None,
) -> RunContext:
    """Return the context ``step`` receives from the run's prepared state."""
    return RunContext(
        number=step.number,
        repo_root=repo_root,
        wave=files.wave,
        nix_config=files.nix_config,
        quiet=options.quiet,
        deadline=None if timeout is None else time.monotonic() + timeout,
        nix_files=files.nix_files,
    )


def _tree(repo_root: Path) -> Tree:
    """Return the walk the prepared list reads, rooted at the checkout."""
    return Tree(root=repo_root, environment=environment(repo_root), timeout=None)


def _byte_order(path: str) -> bytes:
    """Return the key that sorts ``path`` in the C locale, as ``LC_ALL=C sort`` did."""
    return path.encode()
