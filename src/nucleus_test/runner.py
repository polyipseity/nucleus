"""Preparing one test run, dispatching its steps, and reporting the verdict.

The shell runner started up to ``PARALLEL_JOBS`` step children through a work
queue and serialized the nix ones behind a lock. This runner starts one step at
a time in this process, which is what the ``nucleus check`` port settled on:
nothing shared between two steps can race, so the lock has no work to do. Each
step's two streams are captured together and replayed as one stream, which is
the shape ``step-runner.sh`` produced by redirecting both into one FIFO.
"""

import contextlib
import io
import os
import shutil
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import process
from nucleus.core.output import Palette
from nucleus_check.policy.tree import Tree, TreeError
from nucleus_test import report
from nucleus_test.registration import Registered, RunContext
from nucleus_test.steps import Outcome, Status, skip_state

"""Public API of this module."""
__all__ = (
    "Files",
    "Options",
    "RunnerError",
    "effective_timeout",
    "execute",
    "preflight",
    "prepare",
    "run",
)

"""The Nix settings every step's nix child receives, before ``min-free``."""
_NIX_FEATURES = "experimental-features = nix-command flakes"

"""The directory holding the Nix test files the shell's A6 exclusion skips."""
_NIX_TEST_DIRECTORY = "tests"

"""The helper library beside the test files, which is not itself a test file.

ref: allow-and-deny-lists.instructions.md#A6 -- test helper library excluded from
the namespace of test files
"""
_NIX_TEST_LIBRARY = "lib.nix"

"""The commands the suites this run dispatches need, as ``preflight_check`` fixed them."""
_REQUIRED_TOOLS = (
    "bash",
    "check-jsonschema",
    "find",
    "jq",
    "nix",
    "nix-instantiate",
    "pwsh",
    "python3",
    "xargs",
)

"""The third-party modules the suites import, which the runner probes once."""
_REQUIRED_MODULES = ("jsonschema", "nltk", "textstat", "yaml")


@dataclass(frozen=True, slots=True)
class Files:
    """The prepared run state every step shares: its scratch directory and inputs."""

    wave: Path
    nix_config: str
    nix_files: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Options:
    """The runner arguments ``main`` resolved before touching the tree."""

    only: tuple[str, ...] | None
    quiet: bool
    fail_fast: bool
    verbose_ids: tuple[str, ...]
    timeout: int | None
    has_args: bool


class RunnerError(Exception):
    """The runner could not prepare or start a step."""


def preflight() -> None:
    """Fail the run once, up front, when a tool the steps need is missing.

    ``preflight_check`` required the whole tool set before dispatch rather than
    discovering a gap inside one suite, and it required the interpreter's
    third-party modules for the same reason.
    """
    for tool in (*_REQUIRED_TOOLS, "git"):
        if shutil.which(tool) is None:
            raise RunnerError(f"{tool} is required but was not found in PATH")
    if not _modules_available():
        raise RunnerError(
            "python3 is missing a package the test runtime needs "
            "(PyYAML, jsonschema, nltk, textstat)"
        )


def _modules_available() -> bool:
    """Return whether the interpreter can import every module the suites import."""
    completed = process.run(
        (
            "python3",
            "-c",
            "import " + ", ".join(_REQUIRED_MODULES),
        ),
        check=False,
    )
    return completed.ok


def prepare(repo_root: Path, run_dir: Path) -> Files:
    """Build the shared scratch directory, Nix config, and test file list.

    The list is ``find tests -name '*.nix' ! -name 'lib.nix'`` through the
    gitignore filter and a sort. The exclusion is self-pruning: once the helper
    library moves, the exclusion is stale and this fails naming it instead of
    silently scanning a directory that holds it.
    """
    wave = run_dir / "wave"
    wave.mkdir()
    tree = Tree(root=repo_root, environment=_environment(repo_root), timeout=None)
    if not (repo_root / _NIX_TEST_DIRECTORY / _NIX_TEST_LIBRARY).is_file():
        raise RunnerError(
            f"stale exclusion: {_NIX_TEST_DIRECTORY}/{_NIX_TEST_LIBRARY} no longer "
            "exists — remove the helper-library exclusion from the test file list"
        )
    try:
        found = tree.files((_NIX_TEST_DIRECTORY,), names=("*.nix",))
        kept = tuple(
            path for path in found if path.rsplit("/", 1)[-1] != _NIX_TEST_LIBRARY
        )
        nix_files = tuple(sorted(tree.gitignored(kept), key=_byte_order))
    except TreeError as error:
        raise RunnerError(f"cannot prepare the Nix test file list: {error}") from error
    return Files(
        wave=wave,
        nix_config=_nix_config(os.environ.get("NIX_CONFIG")),
        nix_files=nix_files,
    )


def effective_timeout(base: int | None, step: Registered) -> int | None:
    """Return ``step``'s deadline in whole seconds, or ``None`` when the run sets none.

    This is ``_step_effective_timeout_seconds``: the multiplier scales the base
    and a positive base never yields a bound below one second. ``None`` stays
    unlimited, which is what ``NUCLEUS_STEP_TIMEOUT=0`` asks for.
    """
    if base is None:
        return None
    if base <= 0:
        return base
    return max(round(base * step.multiplier), 1)


def execute(
    step: Registered,
    context: RunContext,
    *,
    timeout: int | None,
    arguments: Sequence[str] = (),
) -> tuple[Outcome, report.Capture]:
    """Run ``step``'s body with its streams captured, and return its verdict.

    The body's two streams are captured into one buffer, because
    ``step-runner.sh`` redirected both into one FIFO and the replay therefore
    interleaved them in the order they were written. A child the body bounded
    with the context's remaining time raises ``TimeoutError``, which is the
    overrun ``step-runner.sh`` reported as the step's own message.
    """
    started = time.monotonic()
    buffer = io.StringIO()
    code = 0
    try:
        with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
            code = step.run(context, tuple(arguments))
    # WHY TimeoutError first: it subclasses OSError, so the broader clause would
    # report an overrun as a step that could not start.
    except TimeoutError:
        seconds = time.monotonic() - started
        message = f"step {step.number:02d} exceeded its {timeout}s timeout"
        capture = report.Capture(
            header=f"=== [{step.number:02d}] {step.name} ===",
            lines=(f"test: {message}",),
        )
        return (
            Outcome(step=step, status=Status.FAIL, detail=message, seconds=seconds),
            capture,
        )
    except OSError as error:
        message = f"cannot run step {step.number:02d}: {error}"
        raise RunnerError(message) from error
    seconds = time.monotonic() - started
    capture = report.Capture(
        header=f"=== [{step.number:02d}] {step.name} ===",
        lines=tuple(buffer.getvalue().splitlines()),
    )
    status = Status.PASS if code == 0 else Status.FAIL
    detail = "" if code == 0 else f"exited with status {code}"
    return Outcome(step=step, status=status, detail=detail, seconds=seconds), capture


def run(
    steps: Sequence[Registered],
    chosen: Sequence[Registered],
    repo_root: Path,
    files: Files,
    options: Options,
    paint: Palette,
) -> int:
    """Dispatch ``chosen`` in order, then print the table and the run's verdict.

    A step whose mode or prerequisite does not suit the run is skipped with the
    reason in its header and a dash row, which is what ``step-runner.sh``
    reported, and every such header is printed before the first step starts.
    An explicitly selected step runs whatever its mode: the shell checked
    ``--only-steps`` before the mode.
    """
    selected = {step.number for step in chosen}
    explicit = options.only is not None
    runnable: list[Registered] = []
    outcomes: dict[int, Outcome] = {}
    for step in steps:
        if explicit:
            state = None if step.number in selected else "not-selected"
        else:
            state = skip_state(step, has_args=options.has_args)
        if state is None:
            runnable.append(step)
            continue
        report.print_header(step, paint, state=state)
        outcomes[step.number] = Outcome(
            step=step, status=Status.SKIP, detail=state, seconds=0.0
        )
    captures: dict[int, report.Capture] = {}
    started = time.monotonic()
    total = len(runnable)
    for index, step in enumerate(runnable, start=1):
        report.print_message(
            f"[{index}/{total}] step {step.number:02d} {step.name} started", paint=paint
        )
        timeout = effective_timeout(options.timeout, step)
        context = _context(step, repo_root, files, options, timeout)
        outcome, capture = execute(step, context, timeout=timeout)
        outcomes[step.number] = outcome
        captures[step.number] = capture
        if _is_verbose(step, options.verbose_ids):
            report.print_capture(
                capture, paint=paint, marker=step.number, stream=sys.stderr
            )
        report.print_message(
            f"step {step.number:02d} finished ({_duration(outcome.seconds)})",
            paint=paint,
        )
        if outcome.status is Status.FAIL and options.fail_fast:
            _report_fail_fast(step, outcome, capture, paint)
            return 1
    wall_seconds = time.monotonic() - started
    table = tuple(outcomes[step.number] for step in steps)
    report.print_summary(
        table,
        paint=paint,
        wall_seconds=wall_seconds,
        captures=captures,
        verbose_ids=options.verbose_ids,
    )
    failed = any(outcome.status is Status.FAIL for outcome in table)
    return 1 if failed else 0


def _report_fail_fast(
    step: Registered, outcome: Outcome, capture: report.Capture, paint: Palette
) -> None:
    """Write the one-row abort report and the failure line a fail-fast run ends with.

    ``_report_fail_fast`` printed no totals: the run never reached the summary,
    so there was no honest sum of steps or wall clock to print.
    """
    report.print_blank()
    report.print_row(outcome, paint)
    report.print_capture(capture, paint=paint)
    report.print_blank()
    report.print_failure((step.number,), paint=paint)


def _context(
    step: Registered,
    repo_root: Path,
    files: Files,
    options: Options,
    timeout: int | None,
) -> RunContext:
    """Return the context ``step`` receives from the run's prepared state."""
    return RunContext(
        number=step.number,
        step_id=step.step_id,
        repo_root=repo_root,
        wave=files.wave,
        nix_config=files.nix_config,
        has_args=options.has_args,
        quiet=options.quiet,
        deadline=None if timeout is None else time.monotonic() + timeout,
        nix_files=files.nix_files,
    )


def _is_verbose(step: Registered, verbose_ids: Sequence[str]) -> bool:
    """Return whether this step's output streams while it runs."""
    return "*" in verbose_ids or step.step_id in verbose_ids


def _nix_config(inherited: str | None) -> str:
    """Return ``merge_nix_config``'s output: the caller's config, the features, ``min-free``."""
    if inherited:
        return f"{inherited}\n{_NIX_FEATURES}\nmin-free = 0"
    return f"{_NIX_FEATURES}\nmin-free = 0"


def _environment(repo_root: Path) -> dict[str, str]:
    """Return this process's environment with the run's root set, as the list was built."""
    environment = dict(os.environ)
    environment["NUCLEUS_REPO_ROOT"] = str(repo_root)
    return environment


def _byte_order(path: str) -> bytes:
    """Return the key that sorts ``path`` in the C locale, as ``LC_ALL=C sort`` did."""
    return path.encode()


def _duration(seconds: float) -> str:
    """Return a duration in the shell runner's ``S.mmm s`` shape."""
    return f"{seconds:.3f} s"
