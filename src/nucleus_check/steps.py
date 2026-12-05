"""Step records, discovery of the numbered steps, and selection.

A step file declares its step through ``register_step``, and Python cannot
source shell, so discovery reads that declaration and validates it before
anything runs. The declaration names the step, the function it registers, and
the applicability tokens, so a malformed or duplicated step file fails loudly
instead of disappearing from the run. Every live step is ported and registered
from ``nucleus_check.checks``; a numbered file that declares a step still
becomes a record that cannot run, and the two kinds share one record so
selection, the mode, the deadline, and the table do not care which one a number
names.

The mode is the runner's decision, taken here rather than in a step body:
``step-runner.sh`` asked each declared mode whether the run's scope suited it,
and a step that read the tree as a whole never saw a scoped run at all.
"""

import re
import shlex
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from nucleus_check.registration import Mode, Registered, StepFn

"""Public API of this module."""
__all__ = (
    "DiscoveryError",
    "Mode",
    "Outcome",
    "Status",
    "Step",
    "UsageError",
    "discover",
    "function_of",
    "scoped_run",
    "select",
    "skip_state",
)


class Status(StrEnum):
    """A step's verdict: it passed, it failed, or it was not selected."""

    PASS = "pass"
    FAIL = "fail"
    SKIP = "skip"


@dataclass(frozen=True, slots=True)
class Step:
    """One check step: its number and name, its mode, and its file or its body.

    A ported step carries ``run``, the body the runner calls in this process. A
    numbered declaration file yields a record with ``path`` instead: nothing
    sources that file any more, so the record cannot run, and it exists so the
    runner names the file rather than ignoring a step that never executes.
    Exactly one is set, so a caller cannot write a step that runs twice or not
    at all. ``mode`` says which runs the step applies to.
    """

    number: int
    name: str
    mode: Mode = Mode.ANY
    path: Path | None = None
    run: StepFn | None = None

    def __post_init__(self) -> None:
        """Reject a step carrying both a shell file and a body, or neither."""
        if (self.path is None) == (self.run is None):
            raise ValueError(
                f"step {self.number:02d} needs exactly one of a shell file or a body"
            )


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
_STEP_NAME = re.compile(r"(?P<number>[0-9]{2})-.*\.sh")

"""The shell function that declares a step when the file is sourced."""
_REGISTER = "register_step"

"""The shell function that declares the external tools a step invokes."""
_REGISTER_TOOLS = "register_step_tools"

"""The argument counts ``register_step`` accepts after its own name."""
_ARGUMENT_COUNTS = frozenset({3, 4, 6})

"""The argument counts the runner does not honour, naming what they carry."""
_UNSUPPORTED_COUNTS = frozenset({7, 8})


@dataclass(frozen=True, slots=True)
class _Declaration:
    """The parts of a ``register_step`` call discovery reads.

    Nothing calls ``function`` any more, because no step file is sourced, but
    every field stays validated so a malformed declaration still fails loudly
    instead of passing as a step that would never run.
    """

    name: str
    function: str
    mode: Mode


def discover(
    checks_dir: Path, registered: Sequence[Registered] = ()
) -> tuple[Step, ...]:
    """Return every step under ``checks_dir``, ordered by number.

    ``registered`` is the Python table to merge in. A number a Python step
    claims needs no file, and a numbered file that claims a registered number
    is a hard error: the two forms must not disagree about who owns a step. Two
    registered steps claiming one number are refused for the same reason.
    The rest of this contract is the file form's, documented below.

    A file whose name starts with two digits and ends in ``.sh`` is a step
    candidate. A candidate that is empty, unreadable, or not a regular file is
    a hard error naming the file, as is one that declares no step, declares
    more than one, or carries a malformed declaration; so is a duplicate
    number among the files or in ``registered``. Twins (``.ps1``, ``.py``) and
    names outside that pattern are ignored, as the shell runner ignored them.

    The permission bit and the first line are not part of the contract: no
    step file is sourced any more, so neither decides anything. Discovery reads
    the declaration alone, and the body of a step lives in
    ``nucleus_check.checks``, where the file names nothing.

    A checks directory that cannot be listed is a hard error naming the path,
    never a traceback out of the iteration.
    """
    try:
        entries = sorted(checks_dir.iterdir(), key=lambda entry: entry.name)
    except OSError as error:
        raise DiscoveryError(f"{checks_dir}: cannot be read: {error}") from error
    candidates: list[tuple[int, Path]] = []
    for path in entries:
        match = _STEP_NAME.fullmatch(path.name)
        if match is None:
            continue
        if not path.is_file():
            raise DiscoveryError(f"{path.name}: not a regular file")
        candidates.append((int(match.group("number")), path))
    candidates.sort(key=lambda candidate: (candidate[0], candidate[1].name))
    python: dict[int, Registered] = {}
    for claim in registered:
        owner = python.get(claim.number)
        if owner is not None:
            raise DiscoveryError(
                f"step number {claim.number:02d} is also declared by the "
                f"Python step {owner.name!r}"
            )
        python[claim.number] = claim
    seen: dict[int, Path] = {}
    steps: list[Step] = []
    for number, path in candidates:
        if number in seen:
            raise DiscoveryError(
                f"{path.name}: step number {number:02d} is also declared by "
                f"{seen[number].name}"
            )
        seen[number] = path
        claim = python.get(number)
        if claim is not None:
            raise DiscoveryError(
                f"{path.name}: step number {number:02d} is also claimed by the "
                f"Python step {claim.name!r}"
            )
        declaration = _declaration(path)
        steps.append(
            Step(
                number=number,
                name=declaration.name,
                mode=declaration.mode,
                path=path,
            )
        )
    for number, claim in python.items():
        steps.append(
            Step(number=number, name=claim.name, mode=claim.mode, run=claim.run)
        )
    steps.sort(key=lambda step: step.number)
    return tuple(steps)


def function_of(step: Step) -> str:
    """Return the shell function ``step``'s declaration names.

    Only a file-form step declares one, and no step file is sourced any more,
    so this answer serves the discovery error path alone. A ported step carries
    its body instead, which makes asking for its function a caller mistake
    rather than an empty answer.
    """
    if step.path is None:
        raise ValueError(
            f"step {step.number:02d} is a Python step and declares no shell function"
        )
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


def scoped_run(scoped: bool, paths: Sequence[str]) -> bool:
    """Return whether this run is narrower than the whole repository.

    ``--scoped`` narrows the run even with no paths, which means an empty scope
    rather than a whole-tree one, and naming paths narrows it by itself. Every
    reader of the distinction asks this function, so the runner's two uses of it
    cannot drift apart.
    """
    return scoped or bool(paths)


def skip_state(step: Step, *, scoped: bool) -> str | None:
    """Return the state label for a step this run will not start, or ``None``.

    This is ``step-runner.sh``'s ``_step_run_state`` mode branch: a ``full`` step
    reads the tree as a whole, so a scoped run skips it, and a ``scoped`` step
    needs the caller's paths, so a whole-tree run skips it. The shell checked
    selection first and ran an explicitly selected step whatever its mode, so a
    caller only asks this about a step the caller did not name.
    """
    if step.mode is Mode.ANY:
        return None
    if step.mode is Mode.FULL and scoped:
        return f"not applicable (mode: {Mode.FULL.value})"
    if step.mode is Mode.SCOPED and not scoped:
        return f"not applicable (mode: {Mode.SCOPED.value})"
    return None


def _declaration(path: Path) -> _Declaration:
    """Return the step ``path`` declares, or raise naming the file and the defect.

    Nothing runs the declaration this reads: every live step carries its body in
    Python, so the answer only ever accompanies the error naming a numbered file
    discovery has to reject.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        raise DiscoveryError(f"{path.name}: cannot be read: {error}") from error
    if not text.strip():
        raise DiscoveryError(f"{path.name}: step file is empty")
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
        return _Declaration(name=arguments[2], function=arguments[3], mode=Mode.ANY)
    if len(arguments) == 6:
        return _Declaration(
            name=arguments[1], function=arguments[2], mode=_mode_of(path, arguments[4])
        )
    return _Declaration(name=arguments[1], function=arguments[2], mode=Mode.ANY)


def _mode_of(path: Path, token: str) -> Mode:
    """Return the mode ``token`` names, or raise naming the file and the token."""
    try:
        return Mode(token)
    except ValueError as error:
        expected = "|".join(mode.value for mode in Mode)
        raise DiscoveryError(
            f"{path.name}: unknown mode token '{token}' (expected {expected})"
        ) from error
