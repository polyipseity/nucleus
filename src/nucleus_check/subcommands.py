"""The three ``nucleus check`` subcommands: Packer, shell, and PowerShell.

Each one is a standalone verb beside the pipeline: ``packer`` format-checks and
validates the Packer templates, ``sh`` lints shell scripts, and ``pwsh`` runs the
PowerShell step. The first two are
not pipeline steps of their own, so they run their work through the same step
bodies the pipeline uses and report it under the step that owns it.
"""

import os
import time
from pathlib import Path

from nucleus.core import stream
from nucleus.core.steps import nix_config, step_label, wave
from nucleus_check import report
from nucleus_check.checks import code_formatting
from nucleus_check.checks import registered as registered_steps
from nucleus_check.registration import StepContext

"""Public API of this module."""
__all__ = ("packer", "shell")

"""The step that owns both standalone verbs' work.

Step 01 runs the formatter and the Packer checks, so the ``packer`` and ``sh``
subcommands report under its number.
"""
_FORMAT_STEP = 1


def packer(
    repo_root: Path,
    run_dir: Path,
    paths: tuple[str, ...],
    *,
    validate_only: bool,
    timeout: float | None,
) -> int:
    """Format-check and validate the Packer templates, then return the verdict.

    With no paths the format check is recursive over the VM tree; with paths it
    covers only those. Validation always covers every template.
    """
    context = _context(_FORMAT_STEP, repo_root, run_dir, True, timeout)
    return code_formatting.run_packer(context, paths, validate_only=validate_only)


def shell(
    repo_root: Path,
    run_dir: Path,
    paths: tuple[str, ...],
    *,
    scoped: bool,
    timeout: float | None,
) -> int:
    """Lint the shell scripts the caller named, or every tracked one.

    No paths and ``--scoped`` is an empty scope, which reports that it checked
    nothing rather than falling back to the whole tree. Otherwise the list is
    ``git ls-files '*.sh'``.
    """
    context = _context(_FORMAT_STEP, repo_root, run_dir, bool(paths) or scoped, timeout)
    if paths:
        return code_formatting.run_shell(context, paths)
    if scoped:
        report.print_step_message(context, "no shell scripts to check in scoped mode.")
        return 0
    files = _tracked_shell(repo_root, context)
    if files is None:
        return 1
    if not files:
        report.print_step_message(context, "no shell scripts to check.")
        return 0
    return code_formatting.run_shell(context, files)


def _tracked_shell(repo_root: Path, context: StepContext) -> tuple[str, ...] | None:
    """Return every tracked ``.sh`` file, or none after reporting why it cannot.

    ``git ls-files`` lists tracked files only, so a path ``.gitignore`` excludes
    is already out and this repeats no ignore state. A submodule's files are not
    listed either, which is why the vendored trees need no exclusion here.
    """
    completed = stream.run(
        ("git", "-C", str(repo_root), "ls-files", "*.sh"),
        display=stream.Display.HIDDEN,
        label=context.label,
        reason=stream.HiddenReason.PROTOCOL,
        cwd=repo_root,
        env=context.environment(),
        timeout=context.remaining(),
        check=False,
    )
    if not completed.ok:
        report.print_step_output(context, completed)
        report.print_step_error(
            context,
            "cannot list the tracked shell files: git exited with status "
            f"{completed.returncode}",
        )
        return None
    return tuple(line for line in completed.stdout.splitlines() if line)


def _context(
    number: int,
    repo_root: Path,
    run_dir: Path,
    has_args: bool,
    timeout: float | None,
) -> StepContext:
    """Return the context a subcommand's step body reads.

    A subcommand discovers no shared file lists, so the cached lists stay empty;
    the body it runs takes its own scope or finds its own files.
    """
    started = time.monotonic()
    name = next(step.name for step in registered_steps() if step.number == number)
    return StepContext(
        number=number,
        label=step_label("check", number, name),
        repo_root=repo_root,
        wave=wave(run_dir),
        nix_config=nix_config(os.environ.get("NIX_CONFIG")),
        has_args=has_args,
        deadline=None if timeout is None else started + timeout,
        shell_paths=(),
        powershell_paths=(),
        packer_paths=(),
        nix_paths=(),
        cached_nix_paths=(),
        cached_yaml_paths=(),
        cached_json_paths=(),
        cached_shell_paths=(),
    )
