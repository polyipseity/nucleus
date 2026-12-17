"""Preparing the check run and dispatching its steps.

The four file lists and the Nix config the check steps share are built once by
:func:`prepare`, so a run does not repeat the whole-tree discovery for every
step. Dispatch is the shared runner with the check command's policy: a step's
header is written just before it starts, the caller's selection order is the
dispatch order, and each body's output is captured for the summary to replay
when the caller asked for it, when the step failed, or when it found nothing in
scope.
"""

import os
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from nucleus.core.pssa import POWERSHELL_SUFFIXES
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
    wave,
)
from nucleus.core.steps import (
    execute as execute_step,
)
from nucleus.core.tree import Tree, TreeError
from nucleus_check.registration import StepContext, prerequisite_unmet

"""Public API of this module."""
__all__ = (
    "REPORTER",
    "Files",
    "RunnerError",
    "dispatch",
    "execute",
    "prepare",
)


@dataclass(frozen=True, slots=True)
class Files:
    """The working files and settings one run hands to every step."""

    wave: Path
    nix_config: str
    cached_nix_paths: tuple[str, ...]
    cached_yaml_paths: tuple[str, ...]
    cached_json_paths: tuple[str, ...]
    cached_shell_paths: tuple[str, ...]


"""The reporter every line ``nucleus check`` writes carries."""
REPORTER = Reporter("check")

"""The dispatch policy: inline headers, caller order, captured output, no fail-fast."""
_POLICY = Policy(
    order=Order.SELECTED,
    headers=Headers.INLINE,
    capture=True,
    fail_fast=False,
    progress=False,
    bound_return=True,
    scale_timeout=False,
)

"""The marker a step's own line carries when it found nothing in scope.

the runner matches ``(^|: )0 .+ in scope``: a step reports through
``report.print_step_message``, so a real line reads ``[step NN] check: 0 Nix
files in scope`` and never starts with ``0``.
"""
_NO_SCOPE = re.compile(r"(^|: )0 .+ in scope")

"""The vendored tree no prepared list may name."""
_VENDOR = "*/vendor/*"

"""The one vendored directory the ``.nix`` and ``.sh`` lists stop at."""
_TOP_LEVEL_VENDOR = "./vendor"


def prepare(repo_root: Path, run_dir: Path) -> Files:
    """Build the shared file lists and Nix config for one run, under ``run_dir``.

    Each list comes from a name match over the checkout, the gitignore filter,
    and a sort. The ``.nix`` and ``.sh`` lists skip the top-level ``./vendor``
    only, which is ``find . -path ./vendor -prune``: a ``vendor`` directory
    further down stays part of the list. The YAML list excludes ``*/vendor/*``
    at any depth, and the JSON list reads ``src`` only and drops
    ``*.schema.json``. A symlink whose name matches is listed, because
    ``find -name`` printed it. The Nix config carries the caller's inherited
    ``NIX_CONFIG``, the feature set, and ``min-free = 0``, which keeps Nix
    auto-GC from deleting a flake input mid-run.
    """
    tree = Tree(root=repo_root, environment=environment(repo_root), timeout=None)
    try:
        return Files(
            wave=wave(run_dir),
            nix_config=nix_config(os.environ.get("NIX_CONFIG")),
            cached_nix_paths=_listed(
                tree, ".", ("*.nix",), prune_paths=(_TOP_LEVEL_VENDOR,)
            ),
            cached_yaml_paths=_listed(
                tree, ".", ("*.yml", "*.yaml"), exclude=(_VENDOR,)
            ),
            cached_json_paths=_listed(
                tree,
                "src",
                ("*.json",),
                exclude=(_VENDOR, "*.schema.json"),
            ),
            cached_shell_paths=_listed(
                tree, ".", ("*.sh",), prune_paths=(_TOP_LEVEL_VENDOR,)
            ),
        )
    except TreeError as error:
        raise RunnerError(f"cannot prepare the check file lists: {error}") from error


def execute(
    step: Step[StepContext],
    *,
    repo_root: Path,
    files: Files,
    timeout: float | None,
    arguments: Sequence[str] = (),
    scoped: bool = False,
    online: bool = False,
    capture: bool = False,
) -> Outcome[StepContext]:
    """Run ``step`` in this process and return its verdict.

    A zero exit from the body is a pass and any other exit is a failure. The
    body is bounded through its context; an overrun is reported with the shell
    runner's message. ``arguments`` are the caller's positional paths, which a
    step receives after its own inputs. ``scoped`` is the run's final scope: true
    for ``--scoped`` or a named path, false for a whole-tree run, including
    ``--full`` with paths. ``online`` asks for the network-gated checks.
    ``capture`` holds the body's output for the summary to replay.
    """
    started = time.monotonic()
    outcome, _capture = _execute(
        step,
        repo_root=repo_root,
        files=files,
        timeout=timeout,
        arguments=arguments,
        scoped=scoped,
        online=online,
        capture=capture,
        started=started,
    )
    return outcome


def _execute(
    step: Step[StepContext],
    *,
    repo_root: Path,
    files: Files,
    timeout: float | None,
    arguments: Sequence[str],
    scoped: bool,
    online: bool,
    capture: bool,
    started: float,
) -> tuple[Outcome[StepContext], Capture]:
    """Run ``step`` and answer with its verdict and the capture it wrote.

    The header is dropped from the capture because this command writes every
    header inline, before the step starts, so a replay that repeated it would
    print the same section twice. ``test`` keeps it: an upfront header is written
    before any step runs, and the replay is what shows it in place.
    """
    context = _context(
        step, repo_root, files, timeout, arguments, scoped, online, started
    )
    outcome, written = execute_step(
        step,
        context,
        timeout=timeout,
        capture=capture,
        reporter=REPORTER,
        arguments=arguments,
        bound_return=True,
    )
    return outcome, replace(written, header="")


def _replay() -> Callable[[Outcome[StepContext], Capture], bool]:
    """Return the rule that decides which captures the summary carries.

    A step's output is replayed when it failed and when it passed having found
    nothing in scope. A number the caller streams already showed its output when
    the step ended, so the summary does not repeat it.
    """

    def replay(outcome: Outcome[StepContext], capture: Capture) -> bool:
        """Return whether this step's capture belongs in the summary."""
        if outcome.status is Status.FAIL:
            return True
        return any(_NO_SCOPE.search(line) for line in capture.lines)

    return replay


def _number(step: Step[StepContext]) -> str:
    """Return the two-digit number this surface names a step by."""
    return f"{step.number:02d}"


def dispatch(
    steps: Sequence[Step[StepContext]],
    chosen: Sequence[Step[StepContext]],
    *,
    repo_root: Path,
    files: Files,
    timeout: float | None,
    paths: Sequence[str],
    scoped: bool,
    explicit: bool,
    fail_fast: bool,
    verbose_ids: Sequence[str],
    online: bool,
) -> int:
    """Run ``chosen`` in order, then print the table for every discovered step.

    A step whose mode does not fit this run's scope, or whose declared
    prerequisite this host cannot satisfy, is skipped with the reason in its
    header and a dash row, which is what the runner reports. An
    explicitly selected step runs whatever its mode: the shell checked
    ``--only-steps`` before the mode, so a caller who names a whole-repository
    step asks for it even in a scoped run. ``fail_fast`` stops at the first
    failure; ``verbose_ids`` names the step numbers whose output streams live.
    """

    def run_one(
        step: Step[StepContext], deadline: float | None
    ) -> tuple[Outcome[StepContext], Capture]:
        """Run one step and answer with the capture the summary may replay."""
        return _execute(
            step,
            repo_root=repo_root,
            files=files,
            timeout=deadline,
            arguments=paths,
            scoped=scoped,
            online=online,
            capture=True,
            started=time.monotonic(),
        )

    return run(
        steps,
        chosen,
        explicit=explicit,
        scoped=scoped,
        base_timeout=timeout,
        execute=run_one,
        reporter=REPORTER,
        policy=replace(_POLICY, fail_fast=fail_fast),
        unmet=prerequisite_unmet,
        verbose_ids=verbose_ids,
        verbose_key=_number,
        replay=_replay(),
    )


def _context(
    step: Step[StepContext],
    repo_root: Path,
    files: Files,
    timeout: float | None,
    arguments: Sequence[str],
    scoped: bool,
    online: bool,
    started: float,
) -> StepContext:
    """Return the context ``step`` receives from the run's prepared state.

    The caller's paths split by extension, and the prepared whole-tree lists
    arrive as ``STEP_CTX`` held them. ``has_args`` is the run's final scope: true
    for ``--scoped`` even when it named no paths, because an empty scope is
    still a scope and a step reports it instead of scanning the whole tree.
    """
    return StepContext(
        number=step.number,
        repo_root=repo_root,
        wave=files.wave,
        nix_config=files.nix_config,
        has_args=scoped,
        deadline=None if timeout is None else started + timeout,
        shell_paths=_matching(arguments, ".sh"),
        powershell_paths=_matching(arguments, POWERSHELL_SUFFIXES),
        packer_paths=_matching(arguments, ".pkr.hcl"),
        nix_paths=_matching(arguments, ".nix"),
        cached_nix_paths=files.cached_nix_paths,
        cached_yaml_paths=files.cached_yaml_paths,
        cached_json_paths=files.cached_json_paths,
        cached_shell_paths=files.cached_shell_paths,
        online=online,
    )


def _matching(paths: Sequence[str], suffix: str | tuple[str, ...]) -> tuple[str, ...]:
    """Return the ``paths`` that end in ``suffix``, in the order given."""
    return tuple(path for path in paths if path.endswith(suffix))


def _listed(
    tree: Tree,
    directory: str,
    names: tuple[str, ...],
    *,
    exclude: tuple[str, ...] = (),
    prune: tuple[str, ...] = (),
    prune_paths: tuple[str, ...] = (),
) -> tuple[str, ...]:
    """Return the ``directory`` entries matching ``names``, minus the ignored ones."""
    found = tree.files(
        (directory,),
        names=names,
        exclude=exclude,
        prune=prune,
        prune_paths=prune_paths,
        entries=True,
    )
    return tuple(sorted(tree.gitignored(found)))
