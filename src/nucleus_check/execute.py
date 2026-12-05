"""Run one check step and prepare the files it reads.

Every step has a Python body, so a step runs in this process with the data a
:class:`~nucleus_check.registration.StepContext` carries and its lines reach the
console without a capture to replay. The four file lists and the Nix config the
steps share are built once by ``prepare`` so a run does not repeat the
whole-tree discovery for every step.
"""

import os
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from nucleus_check.policy.tree import Tree, TreeError
from nucleus_check.registration import StepContext, StepFn
from nucleus_check.steps import Outcome, Status, Step, scoped_run

"""Public API of this module."""
__all__ = ("Files", "RunnerError", "execute", "prepare")


@dataclass(frozen=True, slots=True)
class Files:
    """The working files and settings one run hands to every step."""

    wave: Path
    nix_config: str
    cached_nix_paths: tuple[str, ...]
    cached_yaml_paths: tuple[str, ...]
    cached_json_paths: tuple[str, ...]
    cached_shell_paths: tuple[str, ...]


class RunnerError(Exception):
    """The runner could not prepare or start a step."""


"""The Nix settings every step's nix child receives, before ``min-free``."""
_NIX_FEATURES = "experimental-features = nix-command flakes"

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
    wave = run_dir / "wave"
    wave.mkdir()
    tree = Tree(root=repo_root, environment=_environment(repo_root), timeout=None)
    try:
        return Files(
            wave=wave,
            nix_config=_nix_config(os.environ.get("NIX_CONFIG")),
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
    step: Step,
    *,
    repo_root: Path,
    files: Files,
    timeout: float | None,
    arguments: Sequence[str] = (),
    scoped: bool = False,
) -> Outcome:
    """Run ``step`` and return its verdict.

    A step without a Python body is an error naming it: every check step is a
    Python step, so no shell step is left to source. A zero exit from the body is
    a pass and any other exit is a failure. The body is bounded through its
    context and writes as it goes; an overrun is reported with the shell
    runner's message, and ``timeout`` of ``None`` sets no deadline.
    ``arguments`` are the caller's positional paths, which a step receives after
    its own inputs. ``scoped`` says the caller asked for a scoped run, so an
    empty path list means an empty scope rather than a whole-tree run.
    """
    if step.run is None:
        raise RunnerError(
            f"step {step.number:02d} ({step.name}) has no Python body; every check "
            "step is a Python step, so a shell step cannot run"
        )
    started = time.monotonic()
    return _execute(
        step,
        step.run,
        repo_root=repo_root,
        files=files,
        timeout=timeout,
        arguments=arguments,
        scoped=scoped,
        started=started,
    )


def _execute(
    step: Step,
    run: StepFn,
    *,
    repo_root: Path,
    files: Files,
    timeout: float | None,
    arguments: Sequence[str],
    scoped: bool,
    started: float,
) -> Outcome:
    """Run ``step``'s body in this process and return its verdict.

    A failure replays nothing: the body writes straight to the console, unlike a
    child whose capture had to be replayed. Nothing can kill this process from
    outside, so the body gives every child it starts the context's remaining
    time and the deadline below stays as the backstop for a body that overruns on
    its own.
    """
    context = _context(step, repo_root, files, timeout, arguments, scoped, started)
    try:
        code = run(context, tuple(arguments))
    except TimeoutError:
        # WHY widen: a body only raises this when a child it bounded was killed,
        # which it can only do when the run set a deadline.
        if timeout is None:
            raise
        return _overrun(step, timeout, started)
    except OSError as error:
        raise RunnerError(f"cannot run step {step.number:02d}: {error}") from error
    if timeout is not None and time.monotonic() - started > timeout:
        return _overrun(step, timeout, started)
    seconds = time.monotonic() - started
    if code == 0:
        return Outcome(step=step, status=Status.PASS, detail="", seconds=seconds)
    return Outcome(
        step=step,
        status=Status.FAIL,
        detail=f"exited with status {code}",
        seconds=seconds,
    )


def _overrun(step: Step, timeout: float, started: float) -> Outcome:
    """Return the failure the shell runner reports for a step past its deadline."""
    seconds = time.monotonic() - started
    message = f"step {step.number:02d} exceeded its {timeout:g}s timeout"
    sys.stdout.write(message + "\n")
    return Outcome(step=step, status=Status.FAIL, detail=message, seconds=seconds)


def _context(
    step: Step,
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


def _nix_config(inherited: str | None) -> str:
    """Return ``merge_nix_config``'s output: the caller's config, the features, ``min-free``."""
    if inherited:
        return f"{inherited}\n{_NIX_FEATURES}\nmin-free = 0"
    return f"{_NIX_FEATURES}\nmin-free = 0"


def _environment(repo_root: Path) -> dict[str, str]:
    """Return this process's environment with the run's root set, as the lists were built."""
    environment = dict(os.environ)
    environment["NUCLEUS_REPO_ROOT"] = str(repo_root)
    return environment
