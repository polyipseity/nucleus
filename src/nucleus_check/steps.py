"""Step records, discovery of the numbered step files, and selection.

The shell runner discovers a step by sourcing its file, which calls
``register_step``; Python cannot source shell, so discovery reads the same
declaration and validates it before anything runs. The declaration names the
step, the function the child calls, and the applicability tokens the shell
runner used, so a malformed or duplicated step file fails loudly instead of
disappearing from the run.
"""

import os
import re
import shlex
import stat
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

"""Public API of this module."""
__all__ = (
    "DiscoveryError",
    "Outcome",
    "Status",
    "Step",
    "UsageError",
    "discover",
    "function_of",
    "select",
)


class Status(StrEnum):
    """A step's verdict: it passed, it failed, or it was not selected."""

    PASS = "pass"
    FAIL = "fail"
    SKIP = "skip"


@dataclass(frozen=True, slots=True)
class Step:
    """One numbered step file and the name its registration declares."""

    number: int
    name: str
    path: Path


@dataclass(frozen=True, slots=True)
class Outcome:
    """One step's verdict, the detail behind it, and how long it took."""

    step: Step
    status: Status
    detail: str
    seconds: float


class DiscoveryError(Exception):
    """A step tree that cannot be run as it stands."""


class UsageError(Exception):
    """A caller mistake in the runner's own arguments."""


"""The file-name shape a discoverable step must have."""
_STEP_NAME = re.compile(r"(?P<number>\d{2})-(?P<label>.+)\.sh")

"""The shell function that declares a step when the file is sourced."""
_REGISTER = "register_step"

"""The shell function that declares the external tools a step invokes."""
_REGISTER_TOOLS = "register_step_tools"

"""The argument counts ``register_step`` accepts after its own name."""
_ARGUMENT_COUNTS = frozenset({3, 4, 6})

"""The argument counts the runner does not honour, naming what they carry."""
_UNSUPPORTED_COUNTS = frozenset({7, 8})

"""The marker a step file carries when it declares its own interpreter."""
_SHEBANG = "#!"


@dataclass(frozen=True, slots=True)
class _Declaration:
    """The parts of a ``register_step`` call the runner acts on."""

    name: str
    function: str


def discover(checks_dir: Path) -> tuple[Step, ...]:
    """Return every numbered step file under ``checks_dir``, ordered by number.

    A file whose name starts with two digits and ends in ``.sh`` is a step
    candidate. A candidate that declares no step, declares more than one, or
    carries a malformed declaration is a hard error naming the file; so is a
    duplicate number. Twins (``.ps1``, ``.py``) and helper files are ignored.

    A step file that starts with a shebang declares its own interpreter, so it
    is a script in its own right and must carry the executable bit; losing the
    bit is a hard error naming the file and its mode, never a silent run.
    A step file without a shebang is a library the child sources under bash
    (``# shellcheck shell=bash``, as the runner's own steps do), and the mode
    bit is not part of that contract.
    """
    candidates: list[tuple[int, Path]] = []
    for path in checks_dir.iterdir():
        match = _STEP_NAME.fullmatch(path.name)
        if match is None or not path.is_file():
            continue
        candidates.append((int(match.group("number")), path))
    candidates.sort(key=lambda candidate: (candidate[0], candidate[1].name))
    seen: dict[int, Path] = {}
    steps: list[Step] = []
    for number, path in candidates:
        if number in seen:
            raise DiscoveryError(
                f"{path.name}: step number {number:02d} is also declared by "
                f"{seen[number].name}"
            )
        seen[number] = path
        declaration = _declaration(path)
        steps.append(Step(number=number, name=declaration.name, path=path))
    return tuple(steps)


def function_of(step: Step) -> str:
    """Return the shell function ``step`` registers for its child to call."""
    return _declaration(step.path).function


def select(steps: Sequence[Step], numbers: Sequence[str]) -> tuple[Step, ...]:
    """Return ``steps`` named by ``numbers``, in the order the caller gave them.

    A number that is not two digits or names no discovered step is a usage
    error listing the known numbers. A repeated number runs once.
    """
    known = ", ".join(f"{step.number:02d}" for step in steps)
    by_number = {step.number: step for step in steps}
    chosen: list[Step] = []
    seen: set[int] = set()
    for token in numbers:
        if not token.isdigit():
            raise UsageError(
                f"unknown step number '{token}' in --only-steps (known: {known})"
            )
        number = int(token)
        step = by_number.get(number)
        if step is None:
            raise UsageError(
                f"unknown step number '{token}' in --only-steps (known: {known})"
            )
        if number not in seen:
            chosen.append(step)
            seen.add(number)
    return tuple(chosen)


def _declaration(path: Path) -> _Declaration:
    """Return the step ``path`` declares, or raise naming the file and the defect."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        raise DiscoveryError(f"{path.name}: cannot be read: {error}") from error
    if text.startswith(_SHEBANG) and not os.access(path, os.X_OK):
        mode = stat.S_IMODE(path.stat().st_mode)
        raise DiscoveryError(
            f"{path.name}: step file declares its own interpreter but is not "
            f"executable (mode {mode:04o})"
        )
    lines = [
        line.strip()
        for line in text.splitlines()
        if line.strip().startswith(f"{_REGISTER} ")
        and not line.strip().startswith(f"{_REGISTER_TOOLS}")
    ]
    if not lines:
        raise DiscoveryError(
            f"{path.name}: not a runnable step (no {_REGISTER} declaration)"
        )
    if len(lines) > 1:
        raise DiscoveryError(
            f"{path.name}: declares {len(lines)} steps; one file must declare one"
        )
    try:
        parts = shlex.split(lines[0], comments=True)
    except ValueError as error:
        raise DiscoveryError(
            f"{path.name}: malformed {_REGISTER} declaration: {error}"
        ) from error
    arguments = parts[1:]
    if len(arguments) in _UNSUPPORTED_COUNTS:
        raise DiscoveryError(
            f"{path.name}: {_REGISTER} with a timeout multiplier and a timeout "
            f"scope is not supported yet (found {len(arguments)} arguments); "
            "declare 3, 4, or 6"
        )
    if len(arguments) not in _ARGUMENT_COUNTS:
        raise DiscoveryError(
            f"{path.name}: {_REGISTER} takes 3, 4, or 6 arguments, "
            f"found {len(arguments)}"
        )
    if len(arguments) == 4:
        match = _STEP_NAME.fullmatch(path.name)
        if match is None:
            raise DiscoveryError(f"{path.name}: file name carries no step number")
        if arguments[1] != match.group("number"):
            raise DiscoveryError(
                f"{path.name}: {_REGISTER} declares step number {arguments[1]}, "
                f"not {match.group('number')}"
            )
        return _Declaration(name=arguments[2], function=arguments[3])
    return _Declaration(name=arguments[1], function=arguments[2])
