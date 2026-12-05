"""Step verdicts, selection by id, and the reason a step will not start.

The id is the unit ``nucleus test`` selects by, so the two caller mistakes are
named where the caller can see them: an unknown id lists the ids that exist, and
a repeated id runs once. The skip reason is the runner's decision, taken here
rather than in a step body: ``step-runner.sh`` asked each declared mode and
prerequisite whether the run suited the step, and a step never probed its own.
"""

import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import roots
from nucleus.core.platform_ import Host, current_host
from nucleus_check.steps import Status
from nucleus_test.registration import Mode, Registered

"""Public API of this module."""
__all__ = (
    "Outcome",
    "Status",
    "UsageError",
    "machine_key_path",
    "select",
    "skip_state",
)


@dataclass(frozen=True, slots=True)
class Outcome:
    """One step's verdict, the detail behind it, and how long it took."""

    step: Registered
    status: Status
    detail: str
    seconds: float


class UsageError(Exception):
    """A caller mistake in the runner's own arguments."""


"""The environment variable that overrides the machine age key path."""
_MACHINE_KEY_ENV = "NUCLEUS_MACHINE_AGE_KEY_FILE"

"""The path, under the SYSTEM root, of the derived machine age key."""
_MACHINE_KEY = Path("sops") / "age" / "machine.txt"


def machine_key_path() -> Path:
    """Return the machine age key path, honouring the CI override.

    This is ``nucleus_machine_age_key_path`` from ``src/scripts/lib/lib.sh``:
    the override wins, and an empty value is ignored rather than read as a path.
    """
    override = os.environ.get(_MACHINE_KEY_ENV)
    if override and current_host() is not Host.WINDOWS:
        return Path(override)
    return roots.defaults(current_host()).system / _MACHINE_KEY


def select(steps: Sequence[Registered], ids: Sequence[str]) -> tuple[Registered, ...]:
    """Return ``steps`` named by ``ids``, in the order the caller gave them.

    An id that names no discovered step is a usage error listing the known ids,
    which is what ``validate_only_steps`` reported before the run started. A
    repeated id runs once.
    """
    known = ", ".join(step.step_id for step in steps)
    by_id = {step.step_id: step for step in steps}
    chosen: list[Registered] = []
    seen: set[str] = set()
    for token in ids:
        step = by_id.get(token)
        if step is None:
            raise UsageError(
                f"unknown step id '{token}' in --only-steps (known: {known})"
            )
        if step.step_id not in seen:
            chosen.append(step)
            seen.add(step.step_id)
    return tuple(chosen)


def skip_state(step: Registered, *, has_args: bool) -> str | None:
    """Return the state label for a step this run will not start, or ``None``.

    This is ``step-runner.sh``'s ``_step_run_state`` mode and prerequisite
    branches. The platform branch has no Python counterpart: the steps this
    command registers all run on either POSIX host, and Windows keeps its own
    ``scripts/test.ps1``. The shell checked selection first and ran an
    explicitly selected step whatever its mode, so a caller only asks this about
    a step the caller did not name.
    """
    if step.mode is Mode.FULL and has_args:
        return f"not applicable (mode: {Mode.FULL.value})"
    if step.mode is Mode.SCOPED and not has_args:
        return f"not applicable (mode: {Mode.SCOPED.value})"
    if step.requires == "sops-machine-key" and not machine_key_path().is_file():
        return "not applicable (requires: sops-machine-key)"
    return None
