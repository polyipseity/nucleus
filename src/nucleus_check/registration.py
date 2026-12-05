"""The check steps' table and the context their bodies receive.

``nucleus check`` names a step by its two-digit number, so its registry is keyed
by number and its steps carry no id. The context carries the data the shell's
``STEP_CTX`` array carried, so a ported body reads exactly what its shell form
read; the deadline is the one addition, because an in-process body cannot be
killed from outside and must bound its own children instead.
"""

import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from nucleus.core.platform_ import Host, current_host
from nucleus.core.steps import Registry, Step

"""Public API of this module."""
__all__ = ("REGISTRY", "StepContext", "StepFn", "prerequisite_unmet", "registered")


@dataclass(frozen=True, slots=True)
class StepContext:
    """Everything one run hands a check step: its identity, inputs, and deadline.

    ``number`` is the step's two-digit position, which the F2 marker prefixes to
    every line the step writes. ``repo_root`` is the checkout the step operates
    on, and ``wave`` and ``nix_config`` are the prepared run state. ``has_args``
    says whether the caller scoped the run, by paths or by ``--scoped``, which is
    what tells a whole-tree run from a scoped one; a scoped run that named no
    paths is a scope that is empty. The four ``*_paths`` lists are the caller's
    paths split by extension, and the four ``cached_*_paths`` lists are the
    prepared whole-tree discoveries, both exactly as ``STEP_CTX`` held them.
    ``deadline`` is the ``time.monotonic()`` instant the step must finish by, or
    ``None`` when the run set no limit. ``online`` says the caller asked for the
    network-gated checks, so a step that would need the network reads it and
    reports what it could not do instead of ignoring the request.
    """

    number: int
    repo_root: Path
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
    online: bool = False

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


"""A check step's body: the run's context and the caller's paths, to an exit code."""
type StepFn = Callable[[StepContext, tuple[str, ...]], int]

"""The check steps, registered by ``nucleus_check.checks`` when it imports."""
REGISTRY: Registry[StepContext] = Registry()


def registered() -> tuple[Step[StepContext], ...]:
    """Return every registered check step, ordered by number."""
    return REGISTRY.registered()


def prerequisite_unmet(token: str) -> bool:
    """Return whether this run cannot satisfy the declared prerequisite ``token``.

    Nix is unavailable on Windows, so the flake evaluation has nothing to run
    there and the step is skipped instead of failing on a missing binary. Every
    other token the table declares is satisfiable on every host.
    """
    return token == "nix" and current_host() is Host.WINDOWS
