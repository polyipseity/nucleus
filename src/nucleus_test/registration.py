"""The test steps' registry and the context their bodies receive.

``nucleus test`` names a step by its stable id, so each record carries one and
``--list-steps``, ``--only-steps``, and ``--verbose=<ids>`` all select by it. A
test step may also declare a timeout multiplier, the external tools its body
starts, and a prepare hook. The context carries the run state a shell step
received in ``STEP_CTX``; ``nucleus test`` takes no positional paths, so a
whole-tree run is the only scope this command knows.
"""

import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import roots
from nucleus.core.platform_ import Host, current_host
from nucleus.core.steps import Mode, Registry, Step

"""Public API of this module."""
__all__ = (
    "REGISTRY",
    "PrepareFn",
    "RunContext",
    "host_capability_unmet",
    "machine_key_path",
    "prerequisite_unmet",
    "register_step",
    "registered",
)


@dataclass(frozen=True, slots=True)
class RunContext:
    """Everything one test run hands a step: its number, inputs, and deadline.

    ``number`` is the step's two-digit position, which prefixes its header and
    its ``[step NN]`` marker. ``wave`` is the run's scratch directory, where the
    shell steps kept their shared result files, and ``nix_config`` is the
    prepared ``NIX_CONFIG`` every nix child receives. ``quiet`` is the caller's
    ``--quiet``. ``nix_files`` is the prepared list of ``tests/**/*.nix`` a
    whole-tree run evaluates, built once per run. ``deadline`` is the
    ``time.monotonic()`` instant the step must finish by, or ``None`` when the
    run set no limit.
    """

    number: int
    repo_root: Path
    wave: Path
    nix_config: str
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

"""The prerequisite tokens a test step may declare."""
_REQUIREMENTS = frozenset({"nix", "sops-machine-key"})

"""The declared tokens naming a host capability, which no prepare can supply."""
_HOST_CAPABILITIES = frozenset({"nix"})

"""The test steps, registered by ``nucleus_test.checks`` when it imports."""
REGISTRY: Registry[RunContext] = Registry()

"""The environment variable that overrides the machine age key path."""
_MACHINE_KEY_ENV = "NUCLEUS_MACHINE_AGE_KEY_FILE"

"""The path, under the SYSTEM root, of the derived machine age key."""
_MACHINE_KEY = Path("sops") / "age" / "machine.txt"


def register_step(
    number: int,
    step_id: str,
    name: str,
    run: StepFn,
    *,
    mode: Mode = Mode.ANY,
    requires: tuple[str, ...] = (),
    multiplier: float = 1.0,
    tools: tuple[str, ...] = (),
    prepare: PrepareFn | None = None,
) -> None:
    """Record ``run`` as the step with ``number``, or raise ``ValueError``.

    Registration happens at import time, so a bad declaration fails loudly
    instead of disappearing from a run. The shared registry refuses the
    duplicate and malformed declarations; this wrapper adds the prerequisite
    tokens the command can evaluate, so a token no step here can satisfy is a
    declaration mistake rather than a run-time surprise. A step may declare
    more than one, because the configuration eval needs both Nix and the
    machine key.
    """
    expected = "|".join(sorted(_REQUIREMENTS))
    for token in requires:
        if token not in _REQUIREMENTS:
            raise ValueError(f"unknown requires token '{token}' (expected {expected})")
    REGISTRY.register(
        Step(
            number=number,
            name=name,
            run=run,
            id=step_id,
            mode=mode,
            requires=requires,
            multiplier=multiplier,
            tools=tools,
            prepare=prepare,
        )
    )


def registered() -> tuple[Step[RunContext], ...]:
    """Return every registered test step, ordered by number."""
    return REGISTRY.registered()


def machine_key_path() -> Path:
    """Return the machine age key path, honouring the CI override.

    The override wins, and an empty value is ignored rather than read as a path.
    """
    override = os.environ.get(_MACHINE_KEY_ENV)
    if bool(override) and current_host() is not Host.WINDOWS:
        return Path(override)
    return roots.defaults(current_host()).system / _MACHINE_KEY


def prerequisite_unmet(token: str) -> bool:
    """Return whether this run cannot satisfy the declared prerequisite ``token``.

    Nix is unavailable on Windows, so a step that evaluates the flake has
    nothing to run there and is skipped instead of failing on a missing binary.
    The machine key is a file, so its token is unmet wherever the host key has
    not been materialized yet. Every declared token is answered here; a token
    that is not is a declaration the registration already refused.
    """
    if token == "nix":
        return current_host() is Host.WINDOWS
    if token == "sops-machine-key":
        return not machine_key_path().is_file()
    raise ValueError(f"unknown requires token '{token}'")


def host_capability_unmet(token: str) -> bool:
    """Return whether ``token`` names a capability this host cannot gain during a run.

    A declared token is one of two kinds. A host capability is a property of
    the machine itself -- Nix is installed on it, or it is not -- and no
    prepare hook can supply it, so running that step's prepare first only turns
    a clean skip into a crash. A preparable input is a file a prepare hook
    creates, and the machine age key is the case that matters: CI has none, so
    the configuration eval's own hook generates one before the prerequisite
    gating that step is asked. Every declared token is answered here, and only
    a host capability can be unmet.
    """
    if token not in _REQUIREMENTS:
        raise ValueError(f"unknown requires token '{token}'")
    return token in _HOST_CAPABILITIES and prerequisite_unmet(token)
