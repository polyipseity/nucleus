"""The Python steps' registration table and the context their bodies receive.

The shell runner discovers a step by sourcing its numbered file. A Python step
has no file to source, so ``nucleus_check.checks`` calls :func:`register_step`
when that package is imported, and discovery reads the table beside the
numbered files. The context carries the data the shell's ``STEP_CTX`` array
carried, so a ported body reads exactly what its shell form read; the deadline
is the one addition, because an in-process body cannot be killed from outside
and must bound its own children instead.
"""

import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

"""Public API of this module."""
__all__ = (
    "Mode",
    "Registered",
    "StepContext",
    "StepFn",
    "register_step",
    "registered",
)


@dataclass(frozen=True, slots=True)
class StepContext:
    """Everything one run hands a Python step: its identity, inputs, and deadline.

    ``number`` is the step's two-digit position, which the F2 marker prefixes to
    every line the step writes. ``repo_root`` is the checkout the step operates
    on, and ``cache``, ``wave``, and ``nix_config`` are the prepared run state
    the shell child also received. ``has_args`` says whether the caller scoped
    the run, by paths or by ``--scoped``, which is what tells a whole-tree run
    from a scoped one; a scoped run that named no paths is a scope that is empty.
    The four ``*_paths`` lists are the caller's paths split by extension,
    and the four ``cached_*_paths`` lists are the prepared whole-tree
    discoveries, both exactly as ``STEP_CTX`` held them. ``deadline`` is the
    ``time.monotonic()`` instant the step must finish by, or ``None`` when the
    run set no limit.
    """

    number: int
    repo_root: Path
    cache: Path
    wave: Path
    nix_config: str
    has_args: bool
    deadline: float | None
    shell_paths: tuple[str, ...]
    powershell_paths: tuple[str, ...]
    packer_paths: tuple[str, ...]
    nix_paths: tuple[str, ...]
    cached_nix_paths: tuple[str, ...]
    cached_yaml_paths: tuple[str, ...]
    cached_json_paths: tuple[str, ...]
    cached_shell_paths: tuple[str, ...]

    def environment(self) -> dict[str, str]:
        """Return this process's environment with the run's root and Nix config set.

        A child the step starts reads the checkout from ``NUCLEUS_REPO_ROOT``,
        exactly as the shell step's child did, because the step file it runs may
        live in a store snapshot while the tree to check lives elsewhere.
        """
        environment = dict(os.environ)
        environment["NUCLEUS_REPO_ROOT"] = str(self.repo_root)
        environment["NIX_CONFIG"] = self.nix_config
        return environment

    def remaining(self) -> float | None:
        """Return the seconds left before the step's deadline, or ``None`` when unlimited.

        Every child the step starts is given this, so a stalled tool ends the
        step instead of outliving it, which is what the shell runner's deadline
        did for the whole child process group.
        """
        if self.deadline is None:
            return None
        return max(self.deadline - time.monotonic(), 0.0)


"""A Python step's body: the run's context and the caller's paths, to an exit code."""
type StepFn = Callable[[StepContext, tuple[str, ...]], int]


class Mode(StrEnum):
    """Which runs a step applies to, in the tokens ``step-runner.sh`` declares.

    ``any`` runs in every run, ``full`` reads the tree as a whole and so cannot
    run in a scoped one, and ``scoped`` needs the caller's paths and so cannot
    run in a whole-tree one. The runner decides this, never the step body.
    """

    ANY = "any"
    FULL = "full"
    SCOPED = "scoped"


@dataclass(frozen=True, slots=True)
class Registered:
    """One Python step: the number it claims, the name it shows, its mode, and its body."""

    number: int
    name: str
    run: StepFn
    mode: Mode = Mode.ANY


"""The registered Python steps, keyed by the number each one claims."""
_REGISTERED: dict[int, Registered] = {}


def register_step(
    number: int, name: str, run: StepFn, *, mode: Mode = Mode.ANY
) -> None:
    """Record ``run`` as the step with ``number``, or raise ``ValueError``.

    Registration happens at import time, so a bad declaration fails loudly
    instead of disappearing from a run: the number must fit the two-digit form
    every step file uses, the name must not be empty, and a number another
    Python step already claims is refused rather than silently replaced. The
    mode is the shell ``register_step`` call's, and a step that reads the tree
    as a whole must declare ``Mode.FULL`` so a scoped run skips it.
    """
    if not 1 <= number <= 99:
        raise ValueError(f"step number must be 1-99 (got {number})")
    if not name:
        raise ValueError("step name must not be empty")
    existing = _REGISTERED.get(number)
    if existing is not None:
        raise ValueError(
            f"step number {number:02d} is already registered by {existing.name!r}"
        )
    _REGISTERED[number] = Registered(number=number, name=name, run=run, mode=mode)


def registered() -> tuple[Registered, ...]:
    """Return every registered Python step, ordered by number."""
    return tuple(sorted(_REGISTERED.values(), key=lambda step: step.number))
