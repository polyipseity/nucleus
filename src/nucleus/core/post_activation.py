"""Run the post-activation user jobs of one host in the host's own Python process.

Each host declares its ordered job tuple and this module carries the loop, so
macOS and Windows share one behaviour: an argument vector with no shell, the
interpreter that runs the apply, a closed stdin, and one failure that names every
failed job instead of stopping the jobs after it. The caller turns the raised
error into the stage failure.

WHY a Python job list: a shell line would put the quoting inside a string, could
not name a Python entry point, and would stall the tail of the apply whenever the
job reads the terminal.
"""

import importlib
import os
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import NoReturn

from nucleus.core import output, stream, terminal_state
from nucleus.core.output import Level
from nucleus.core.progress import Progress

"""Public API of this module."""
__all__ = ("Job", "PostActivationError", "run")

"""The command name every line reports under."""
_COMMAND = "post-activation-user-jobs"

"""The environment variable that puts the package parent on the child's path."""
_PATH_ENV = "PYTHONPATH"

"""The noun the count line uses, so its wording lives in one place."""
_JOB = "post-activation user jobs"

"""The line a run opens with when the host declares no job."""
_NO_JOB = "no job for this host"


@dataclass(frozen=True, slots=True)
class Job:
    """One post-activation job, as the host declares it."""

    name: str
    """The name reported when this job fails."""
    module: str
    """The module the package runs for this job."""
    args: tuple[str, ...] = ()
    """The arguments handed to ``module``, in order, with no quoting applied."""


class PostActivationError(RuntimeError):
    """A job failed, two jobs share a name, or the package cannot run."""

    def __init__(
        self, message: str, *, failures: Mapping[str, int] | None = None
    ) -> None:
        """Store ``message`` plus every failed job name with its exit status."""
        super().__init__(message)
        self.failures: Mapping[str, int] = MappingProxyType(
            {} if failures is None else dict(failures)
        )


def run(
    jobs: Sequence[Job],
    *,
    package: str,
    report: stream.Report | None = None,
    stage: str = "post-apply",
    progress: Progress | None = None,
) -> None:
    """Run every job of ``package`` in declared order and collect the failures.

    An empty ``jobs`` is a host with nothing to do and reports so, because a host
    that declares no job has no gap to close. The terminal the jobs run in is
    repaired on the way out, so a cancelled job cannot leave it broken.

    Raises:
        PostActivationError: When two jobs share a name, the package cannot be
            resolved, or one or more jobs exited non-zero. A failure is collected
            rather than raised immediately, so every later job still runs.
    """
    if not jobs:
        _emit(_NO_JOB)
        return
    # WHY before any job runs: a failure is reported by name, so two jobs sharing
    # one would collapse into a line that names neither of them.
    names: set[str] = set()
    for job in jobs:
        if job.name in names:
            _fail(f"the job name {job.name!r} is declared more than once")
        names.add(job.name)
    _emit(f"{_JOB}: {len(jobs)}")
    source = _source_root(package)
    # WHY the whole loop at once: a cancelled job leaves the terminal in whatever
    # state it reached, and a list that stops at its second job must be repaired
    # too, so one guard spans every job instead of one guard per job.
    with terminal_state.guard():
        failures = _run_jobs(
            jobs,
            package=package,
            source=source,
            report=report,
            stage=stage,
            progress=progress,
        )
    # WHY after the guard: the terminal is repaired before the failure propagates.
    if failures:
        _fail(_failure_message(failures), failures=failures)


def _run_jobs(
    jobs: Sequence[Job],
    *,
    package: str,
    source: Path,
    report: stream.Report | None,
    stage: str,
    progress: Progress | None,
) -> dict[str, int]:
    """Run every job in declared order and return the failed names with their statuses."""
    failures: dict[str, int] = {}
    for job in jobs:
        status = _run_job(
            job,
            package=package,
            source=source,
            report=report,
            stage=stage,
            progress=progress,
        )
        if status != 0:
            failures[job.name] = status
    return failures


def _source_root(package: str) -> Path:
    """Return the directory that puts ``package`` on a child's import path.

    Raises:
        PostActivationError: When ``package`` cannot be imported, is not a package,
            or has no file, so its directory would have to be guessed.
    """
    # WHY import it instead of reading ``sys.modules``: an installed package the
    # apply has not imported yet is importable, and its jobs can run.
    try:
        module = importlib.import_module(package)
    except ImportError as error:
        # WHY the error text: an import that breaks inside the package is a
        # different defect from a missing one, and only the text tells them apart.
        _fail(
            f"the package {package!r} is not importable, {error},"
            " so its jobs cannot run"
        )
    origin = module.__file__
    # WHY the empty check too: a module with a blank file name cannot be resolved.
    if origin is None or origin == "":
        _fail(f"the package {package!r} has no file, so its jobs cannot run")
    path = Path(origin).resolve()
    # WHY: ``parents[1]`` is the package directory's parent only when the origin is
    # the package's ``__init__.py``; a single-file module would resolve to its
    # grandparent and half-work.
    if path.name != "__init__.py":
        _fail(
            f"the module {package!r} is not a package: its file is {path.name!r},"
            " not '__init__.py', so its jobs cannot run"
        )
    # WHY parents[1]: ``-m <package>`` resolves the package from the directory
    # above the package's own module file, which is the directory to export.
    return path.parents[1]


def _run_job(
    job: Job,
    *,
    package: str,
    source: Path,
    report: stream.Report | None,
    stage: str,
    progress: Progress | None,
) -> int:
    """Run one job under this interpreter with a closed stdin and answer its status."""
    return stream.run(
        (sys.executable, "-m", package, job.module, *job.args),
        display=stream.Display.LIVE,
        label=_COMMAND,
        env=_environment(source),
        # WHY empty input: it hands the child a pipe the parent closes at once,
        # so a child that reads stdin sees EOF instead of the apply's terminal.
        input="",
        check=False,
        report=report,
        stage=stage,
        progress=progress,
    ).returncode


def _environment(source: Path) -> dict[str, str]:
    """Return the child environment with ``source`` first on ``PYTHONPATH``.

    The inherited value is kept after ``source``, so a child that already resolves
    its packages from the apply's environment keeps working.
    """
    root = str(source)
    inherited = os.environ.get(_PATH_ENV)
    # WHY the empty check too: a set-but-empty value would otherwise append a bare
    # separator, which is not the same path the absent case hands the child.
    if inherited is None or inherited == "":
        return {_PATH_ENV: root}
    return {_PATH_ENV: f"{root}{os.pathsep}{inherited}"}


def _failure_message(failures: Mapping[str, int]) -> str:
    """Return one line naming every failed job and its exit status."""
    return "; ".join(f"{name} exited {status}" for name, status in failures.items())


def _fail(message: str, *, failures: Mapping[str, int] | None = None) -> NoReturn:
    """Report ``message`` on stderr and raise it with the failed jobs it names.

    The console line reports under the command name and the raised error carries
    the bare message plus every failed job name and status.
    """
    _emit(message, Level.ERROR)
    raise PostActivationError(message, failures=failures)


def _emit(message: str, level: Level | None = None) -> None:
    """Write one console line under this module's command name."""
    output.emit(
        _COMMAND,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
