"""Run one check step and prepare the files it reads.

A shell step is sourced in its own child, then its registered function is called
with the shared ``STEP_CTX`` array, exactly as
``src/scripts/lib/step-runner.sh`` calls it. A Python step runs in this process
with the same data as a :class:`~nucleus_check.registration.StepContext`, so its
lines reach the console without a capture to replay. The four file lists and the
Nix config the steps share are built once by ``prepare`` so a run does not
repeat the whole-tree discovery for every step. The two shell programs live in
``scripts/`` beside this module, because the embedded-content policy keeps file
content out of string literals; packaging copies the directory with the package.
"""

import os
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import fs, process
from nucleus_check.registration import StepContext, StepFn
from nucleus_check.steps import Outcome, Status, Step, function_of, scoped_run

"""Public API of this module."""
__all__ = ("Files", "RunnerError", "execute", "prepare")


@dataclass(frozen=True, slots=True)
class Files:
    """The working files and settings one run hands to every step child."""

    cache: Path
    wave: Path
    nix_config: str


class RunnerError(Exception):
    """The runner could not prepare or start a step."""


"""The directory holding the shell programs this module starts."""
_SCRIPTS = Path(__file__).resolve().parent / "scripts"


def _program(name: str) -> Path:
    """Return the shell program ``name`` shipped beside this module."""
    return _SCRIPTS / name


def prepare(repo_root: Path, checks_dir: Path, run_dir: Path) -> Files:
    """Build the shared file lists and Nix config for one run, under ``run_dir``.

    The preparation child sources the same ``check-lib.sh`` the steps use, so
    the lists are discovered and gitignore-filtered exactly as the shell runner
    does. A preparation failure is a hard error carrying the child's stderr.
    """
    cache = run_dir / "cache"
    wave = run_dir / "wave"
    cache.mkdir()
    wave.mkdir()
    environment = _environment(repo_root, None)
    completed = process.run(
        (
            "bash",
            str(_program("prepare.sh")),
            str(checks_dir),
            str(cache),
        ),
        cwd=repo_root,
        env=environment,
        check=False,
    )
    if not completed.ok:
        detail = completed.stderr.strip()
        if not detail:
            detail = f"exited with status {completed.returncode}"
        raise RunnerError(f"cannot prepare the check file lists: {detail}")
    config_path = cache / "NIX_CONFIG"
    try:
        nix_config = config_path.read_text(encoding="utf-8").removesuffix("\n")
    except OSError as error:
        raise RunnerError(f"cannot read {config_path}: {error}") from error
    return Files(cache=cache, wave=wave, nix_config=nix_config)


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

    A zero exit is a pass, any other exit is a failure. A shell child that
    overruns ``timeout`` is killed and its captured output replayed; a Python
    body is bounded through its context and writes as it goes. Either way an
    overrun is reported with the shell runner's message, and ``timeout`` of
    ``None`` sets no deadline. ``arguments`` are the caller's positional paths,
    which a step receives after its own inputs, exactly as ``step-runner.sh``
    passed ``POSITIONAL_ARGS``. ``scoped`` says the caller asked for a scoped
    run, so an empty path list means an empty scope rather than a whole-tree
    run, which is what the shell runner's ``--scoped`` decided.
    """
    started = time.monotonic()
    if step.run is not None:
        return _execute_python(
            step,
            step.run,
            repo_root=repo_root,
            files=files,
            timeout=timeout,
            arguments=arguments,
            scoped=scoped,
            started=started,
        )
    environment = _environment(repo_root, files.nix_config)
    argv = (
        "bash",
        str(_program("bootstrap.sh")),
        str(step.path),
        str(repo_root),
        str(files.cache),
        function_of(step),
        str(files.wave),
        *arguments,
    )
    try:
        completed = process.run(
            argv,
            cwd=repo_root,
            env=environment,
            timeout=timeout,
            check=False,
            # WHY: a stalled nix or pwsh grandchild would otherwise hold the
            # pipes open and outlive the step that started it.
            new_session=True,
        )
    except TimeoutError:
        # WHY widen: `process.run` only times out when it was given a deadline,
        # so a `None` here means the error is not the one this branch reports.
        if timeout is None:
            raise
        return _overrun(step, timeout, started)
    except OSError as error:
        raise RunnerError(f"cannot run step {step.number:02d}: {error}") from error
    seconds = time.monotonic() - started
    if completed.ok:
        return Outcome(step=step, status=Status.PASS, detail="", seconds=seconds)
    sys.stdout.write(completed.stdout)
    sys.stderr.write(completed.stderr)
    return Outcome(
        step=step,
        status=Status.FAIL,
        detail=f"exited with status {completed.returncode}",
        seconds=seconds,
    )


def _execute_python(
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
    shell child whose capture had to be replayed. Nothing can kill this process
    from outside, so the body gives every child it starts the context's
    remaining time and the deadline below stays as the backstop for a body that
    overruns on its own.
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

    The lists are built the way ``src/nucleus_check/scripts/bootstrap.sh`` fills
    them: the caller's paths split by extension, and the prepared whole-tree
    lists read back from the cache the preparation child wrote. ``has_args`` is
    true for a scoped run even when it named no paths, because an empty scope is
    still a scope and a step reports it instead of scanning the whole tree.
    """
    return StepContext(
        number=step.number,
        repo_root=repo_root,
        cache=files.cache,
        wave=files.wave,
        nix_config=files.nix_config,
        has_args=scoped_run(scoped, arguments),
        deadline=None if timeout is None else started + timeout,
        shell_paths=_matching(arguments, ".sh"),
        powershell_paths=_matching(arguments, ".ps1"),
        packer_paths=_matching(arguments, ".pkr.hcl"),
        nix_paths=_matching(arguments, ".nix"),
        cached_nix_paths=_cached(files.cache / "CACHED_NIX_FILES"),
        cached_yaml_paths=_cached(files.cache / "CACHED_YAML_FILES"),
        cached_json_paths=_cached(files.cache / "CACHED_JSON_FILES"),
        cached_shell_paths=_cached(files.cache / "CACHED_SHELL_FILES"),
    )


def _matching(paths: Sequence[str], suffix: str) -> tuple[str, ...]:
    """Return the ``paths`` that end in ``suffix``, in the order given."""
    return tuple(path for path in paths if path.endswith(suffix))


def _cached(path: Path) -> tuple[str, ...]:
    """Return the NUL-separated entries of the prepared list at ``path``."""
    try:
        text = fs.read_text(path)
    except OSError as error:
        raise RunnerError(f"cannot read {path}: {error}") from error
    return tuple(entry for entry in text.split("\0") if entry)


def _environment(repo_root: Path, nix_config: str | None) -> dict[str, str]:
    """Return this process's environment with the run's root and Nix config set.

    ``nix_config`` of ``None`` leaves any inherited ``NIX_CONFIG`` in place,
    which is what preparation needs: ``merge_nix_config`` appends to it.
    """
    environment = dict(os.environ)
    environment["NUCLEUS_REPO_ROOT"] = str(repo_root)
    if nix_config is not None:
        environment["NIX_CONFIG"] = nix_config
    return environment
