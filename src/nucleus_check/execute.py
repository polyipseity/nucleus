"""Run one check step as a child process and prepare the files it reads.

The step files are still shell. Each one is sourced in its own child, then its
registered function is called with the shared ``STEP_CTX`` array, exactly as
``src/scripts/lib/step-runner.sh`` calls it. The four file lists and the Nix
config the steps share are built once by ``prepare`` so a run does not repeat
the whole-tree discovery for every step.
"""

import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import process
from nucleus_check.steps import Outcome, Status, Step, function_of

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


"""The shell that builds the shared state once, before the first step."""
_PREPARE = r"""set -euo pipefail
checks=$1
repo=$2
out=$3
. "$checks/check-lib.sh"
printf '%s\n' "$(merge_nix_config)" >"$out/NIX_CONFIG"
cache_file_lists
write_list() {
  local name=$1
  local -n values="$name"
  if [ "${#values[@]}" -eq 0 ]; then
    : >"$out/$name"
  else
    printf '%s\0' "${values[@]}" >"$out/$name"
  fi
}
write_list CACHED_NIX_FILES
write_list CACHED_YAML_FILES
write_list CACHED_JSON_FILES
write_list CACHED_SHELL_FILES
"""

"""The shell that sources one step file and calls its registered function."""
_BOOTSTRAP = r"""set -euo pipefail
step=$1
repo=$2
cache=$3
function=$4
wave=$5
. "$step"
declare -A STEP_CTX=(
  [HAS_ARGS]=false
  [REPO_ROOT]="$repo"
  [_wave_tmpdir]="$wave"
  [FAIL_FAST]=false
  [VERBOSE_IDS]=VERBOSE_IDS
  [ONLINE]=false
  [SH_FILES]=SH_FILES
  [PS1_FILES]=PS1_FILES
  [PKR_FILES]=PKR_FILES
  [NIX_FILES]=NIX_FILES
  [CACHED_NIX_FILES]=CACHED_NIX_FILES
  [CACHED_YAML_FILES]=CACHED_YAML_FILES
  [CACHED_JSON_FILES]=CACHED_JSON_FILES
  [CACHED_SHELL_FILES]=CACHED_SHELL_FILES
  [POSITIONAL_ARGS]=POSITIONAL_ARGS
)
VERBOSE_IDS=()
SH_FILES=()
PS1_FILES=()
PKR_FILES=()
NIX_FILES=()
POSITIONAL_ARGS=()
mapfile -d '' -t CACHED_NIX_FILES <"$cache/CACHED_NIX_FILES"
mapfile -d '' -t CACHED_YAML_FILES <"$cache/CACHED_YAML_FILES"
mapfile -d '' -t CACHED_JSON_FILES <"$cache/CACHED_JSON_FILES"
mapfile -d '' -t CACHED_SHELL_FILES <"$cache/CACHED_SHELL_FILES"
# WHY the if: step-runner.sh calls the same function as an `if` condition, which
# suspends errexit inside it. A bare call would abort on the first unchecked
# command, so a step that probes an optional path would die before it could
# report its own verdict.
if "$function" STEP_CTX; then
  :
else
  exit $?
fi
"""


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
            "-c",
            _PREPARE,
            "check",
            str(checks_dir),
            str(repo_root),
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
    step: Step, *, repo_root: Path, files: Files, timeout: float | None
) -> Outcome:
    """Run ``step`` as a child and return its verdict.

    A zero exit is a pass; any other exit is a failure whose captured output is
    replayed. A child that overruns ``timeout`` is killed and reported with the
    shell runner's message. ``timeout`` of ``None`` sets no deadline.
    """
    started = time.monotonic()
    environment = _environment(repo_root, files.nix_config)
    argv = (
        "bash",
        "-c",
        _BOOTSTRAP,
        "check",
        str(step.path),
        str(repo_root),
        str(files.cache),
        function_of(step),
        str(files.wave),
    )
    try:
        completed = process.run(
            argv, cwd=repo_root, env=environment, timeout=timeout, check=False
        )
    except TimeoutError:
        # WHY widen: `process.run` only times out when it was given a deadline,
        # so a `None` here means the error is not the one this branch reports.
        if timeout is None:
            raise
        seconds = time.monotonic() - started
        message = f"step {step.number:02d} exceeded its {timeout:g}s timeout"
        sys.stdout.write(message + "\n")
        return Outcome(step=step, status=Status.FAIL, detail=message, seconds=seconds)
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
