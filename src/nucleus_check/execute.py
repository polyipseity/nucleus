"""Preparing the check run and dispatching its steps.

The four file lists and the Nix config the check steps share are built once by
:func:`prepare`, so a run does not repeat the whole-tree discovery for every
step. Dispatch is the shared runner with the check command's policy: a step's
header is written just before it starts, the caller's selection order is the
dispatch order, and a body writes straight to the console.
"""

import os
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from nucleus.core.steps import (
    Capture,
    Headers,
    Order,
    Outcome,
    Policy,
    Reporter,
    RunnerError,
    Step,
    environment,
    nix_config,
    run,
    scoped_run,
    section_title,
    wave,
)
from nucleus.core.steps import (
    execute as execute_step,
)
from nucleus.core.tree import Tree, TreeError
from nucleus_check.registration import StepContext, prerequisite_unmet

"""Public API of this module."""
__all__ = (
    "Files",
    "REPORTER",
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

"""The dispatch policy: inline headers, caller order, live output, no fail-fast."""
_POLICY = Policy(
    order=Order.SELECTED,
    headers=Headers.INLINE,
    capture=False,
    fail_fast=False,
    progress=False,
    bound_return=True,
    scale_timeout=False,
)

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
) -> Outcome[StepContext]:
    """Run ``step`` in this process and return its verdict.

    A zero exit from the body is a pass and any other exit is a failure. The
    body is bounded through its context and writes as it goes; an overrun is
    reported with the shell runner's message. ``arguments`` are the caller's
    positional paths, which a step receives after its own inputs. ``scoped``
    says the caller asked for a scoped run, so an empty path list means an empty
    scope rather than a whole-tree run.
    """
    started = time.monotonic()
    context = _context(step, repo_root, files, timeout, arguments, scoped, started)
    outcome, _capture = execute_step(
        step,
        context,
        timeout=timeout,
        capture=False,
        reporter=REPORTER,
        arguments=arguments,
        bound_return=True,
    )
    return outcome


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
) -> int:
    """Run ``chosen`` in order, then print the table for every discovered step.

    A step whose mode does not fit this run's scope, or whose declared
    prerequisite this host cannot satisfy, is skipped with the reason in its
    header and a dash row, which is what ``step-runner.sh`` reported. An
    explicitly selected step runs whatever its mode: the shell checked
    ``--only-steps`` before the mode, so a caller who names a whole-repository
    step asks for it even in a scoped run.
    """

    def run_one(
        step: Step[StepContext], deadline: float | None
    ) -> tuple[Outcome[StepContext], Capture]:
        """Run one step and answer with the capture the check policy discards."""
        outcome = execute(
            step,
            repo_root=repo_root,
            files=files,
            timeout=deadline,
            arguments=paths,
            scoped=scoped,
        )
        return outcome, Capture(header=section_title(step), lines=())

    return run(
        steps,
        chosen,
        explicit=explicit,
        scoped=scoped_run(scoped, paths),
        base_timeout=timeout,
        execute=run_one,
        reporter=REPORTER,
        policy=_POLICY,
        unmet=prerequisite_unmet,
    )


def _context(
    step: Step[StepContext],
    repo_root: Path,
    files: Files,
    timeout: float | None,
    arguments: Sequence[str],
    scoped: bool,
    started: float,
) -> StepContext:
    """Return the context ``step`` receives from the run's prepared state.

    The caller's paths split by extension, and the prepared whole-tree lists
    arrive as ``STEP_CTX`` held them. ``has_args`` is true for a scoped run even
    when it named no paths, because an empty scope is still a scope and a step
    reports it instead of scanning the whole tree.
    """
    return StepContext(
        number=step.number,
        repo_root=repo_root,
        wave=files.wave,
        nix_config=files.nix_config,
        has_args=scoped_run(scoped, arguments),
        deadline=None if timeout is None else started + timeout,
        shell_paths=_matching(arguments, ".sh"),
        powershell_paths=_matching(arguments, ".ps1"),
        packer_paths=_matching(arguments, ".pkr.hcl"),
        nix_paths=_matching(arguments, ".nix"),
        cached_nix_paths=files.cached_nix_paths,
        cached_yaml_paths=files.cached_yaml_paths,
        cached_json_paths=files.cached_json_paths,
        cached_shell_paths=files.cached_shell_paths,
    )


def _matching(paths: Sequence[str], suffix: str) -> tuple[str, ...]:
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
