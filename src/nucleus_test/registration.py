"""The test steps' registration table and the context their bodies receive.

``nucleus check`` registers a step by importing a module that calls
:func:`nucleus_check.registration.register_step`. A test step has a different
identity: ``--list-steps``, ``--only-steps``, and ``--verbose=<ids>`` all name a
step by its stable id rather than by its number, and a test step carries a
timeout multiplier and the external tools its body starts. This module keeps
those declarations beside the mode token that ``nucleus check`` already
defines, so the two commands agree on what an applicability mode is.
"""

import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from nucleus_check.registration import Mode

"""Public API of this module."""
__all__ = (
    "Mode",
    "Registered",
    "StepFn",
    "RunContext",
    "register_step",
    "registered",
)


@dataclass(frozen=True, slots=True)
class RunContext:
    """Everything one test run hands a step: its identity, inputs, and deadline.

    ``number`` is the step's two-digit position, which prefixes its header and
    its ``[step NN]`` marker. ``step_id`` is the stable name ``--only-steps``
    and ``--verbose`` accept. ``wave`` is the run's scratch directory, where the
    shell steps kept their shared result files, and ``nix_config`` is the
    prepared ``NIX_CONFIG`` every nix child receives. ``has_args`` says whether
    the caller scoped the run; ``nucleus test`` accepts no paths, so it is true
    only for ``--scoped``. ``quiet`` is the caller's ``--quiet``. ``nix_files``
    is the prepared list of ``tests/**/*.nix`` a whole-tree run evaluates, built
    once per run. ``deadline`` is the ``time.monotonic()`` instant the step must
    finish by, or ``None`` when the run set no limit.
    """

    number: int
    step_id: str
    repo_root: Path
    wave: Path
    nix_config: str
    has_args: bool
    quiet: bool
    deadline: float | None
    nix_files: tuple[str, ...]

    def environment(self) -> dict[str, str]:
        """Return this process's environment with the run's root and Nix config set.

        A child the step starts reads the checkout from ``NUCLEUS_REPO_ROOT``,
        exactly as the shell step's child did, because the suite it runs may
        live in a store snapshot while the tree to test lives elsewhere.
        """
        environment = dict(os.environ)
        environment["NUCLEUS_REPO_ROOT"] = str(self.repo_root)
        environment["NIX_CONFIG"] = self.nix_config
        return environment

    def remaining(self) -> float | None:
        """Return the seconds left before the step's deadline, or ``None`` when unlimited.

        Every child the step starts is given this, so a stalled tool ends the
        step instead of outliving it.
        """
        if self.deadline is None:
            return None
        return max(self.deadline - time.monotonic(), 0.0)


"""A test step's body: the run's context and the caller's arguments, to an exit code."""
type StepFn = Callable[[RunContext, tuple[str, ...]], int]

"""A hook a step runs once per run, before any step is dispatched or skipped."""
type PrepareFn = Callable[[Path], int]


"""The prerequisite tokens a step may declare."""
_REQUIREMENTS = frozenset({"none", "sops-machine-key"})


@dataclass(frozen=True, slots=True)
class Registered:
    """One test step: its identity, its applicability, its tools, and its body.

    ``multiplier`` scales the run's base per-step timeout, which is how the
    shell runner gave the configuration eval and the suite sweep a longer bound
    than the rest. ``tools`` are the external commands ``preflight`` requires
    once this step will run. ``prepare`` runs before dispatch, which is what
    lets the configuration eval provision its CI key before the prerequisite
    that gates it is asked.
    """

    number: int
    step_id: str
    name: str
    run: StepFn
    mode: Mode = Mode.ANY
    requires: str = "none"
    multiplier: float = 1.0
    tools: tuple[str, ...] = ()
    prepare: PrepareFn | None = None


"""The registered test steps, keyed by the number each one claims."""
_REGISTERED: dict[int, Registered] = {}


def register_step(
    number: int,
    step_id: str,
    name: str,
    run: StepFn,
    *,
    mode: Mode = Mode.ANY,
    requires: str = "none",
    multiplier: float = 1.0,
    tools: tuple[str, ...] = (),
    prepare: PrepareFn | None = None,
) -> None:
    """Record ``run`` as the step with ``number``, or raise ``ValueError``.

    Registration happens at import time, so a bad declaration fails loudly
    instead of disappearing from a run: the number must fit the two-digit form
    every step uses, the id must be non-empty and digit-free as the shell
    runner required, the multiplier must be positive, and a number another step
    already claims is refused rather than silently replaced.
    """
    if not 1 <= number <= 99:
        raise ValueError(f"step number must be 1-99 (got {number})")
    if not step_id:
        raise ValueError("step id must not be empty")
    if any(character.isdigit() for character in step_id):
        raise ValueError(f"step id '{step_id}' contains a forbidden digit")
    if not name:
        raise ValueError("step name must not be empty")
    if multiplier <= 0:
        raise ValueError(f"timeout multiplier must be positive (got {multiplier})")
    if requires not in _REQUIREMENTS:
        expected = "|".join(sorted(_REQUIREMENTS))
        raise ValueError(f"unknown requires token '{requires}' (expected {expected})")
    existing = _REGISTERED.get(number)
    if existing is not None:
        raise ValueError(
            f"step number {number:02d} is already registered by {existing.step_id!r}"
        )
    if any(step.step_id == step_id for step in _REGISTERED.values()):
        raise ValueError(f"step id '{step_id}' is already registered")
    _REGISTERED[number] = Registered(
        number=number,
        step_id=step_id,
        name=name,
        run=run,
        mode=mode,
        requires=requires,
        multiplier=multiplier,
        tools=tools,
        prepare=prepare,
    )


def registered() -> tuple[Registered, ...]:
    """Return every registered test step, ordered by number."""
    return tuple(sorted(_REGISTERED.values(), key=lambda step: step.number))
