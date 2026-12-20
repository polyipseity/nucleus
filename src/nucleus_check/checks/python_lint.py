"""Step 04: ruff lints the scoped Python files or the whole tree.

A scoped run hands ruff only the caller's ``.py`` and ``.pyi`` files, and a scope
with none of them skips without starting a child. A whole-tree run passes no
paths, so ruff's own configuration selects the tree. Auto-fixing stays on, so fixable
violations are repaired while a non-zero exit still fails the step.
"""

import shutil

from nucleus.core import process
from nucleus_check import report
from nucleus_check.registration import StepContext

"""Public API of this module."""
__all__ = ("run",)


def run(context: StepContext, paths: tuple[str, ...]) -> int:
    """Lint the Python files in scope with ruff and return its exit code.

    ``paths`` is filtered only in a scoped run, preserving the caller's order;
    a whole-tree run passes no path arguments.
    """
    if shutil.which("uv") is None:
        report.print_step_error(context, "uv is required but was not found in PATH")
        return 1
    scoped = (
        tuple(path for path in paths if path.endswith((".py", ".pyi")))
        if context.has_args
        else ()
    )
    if context.has_args and not scoped:
        report.print_step_message(context, "0 Python files in scope — ruff not run.")
        return 0
    environment = context.environment()
    # WHY: a prek Python hook exports its own VIRTUAL_ENV, which breaks uv run.
    if "VIRTUAL_ENV" in environment:
        del environment["VIRTUAL_ENV"]
    # WHY --no-sync: the caller already synced the environment, and a nested sync
    # can replace the running entry point on Windows.
    completed = process.run(
        ("uv", "run", "--locked", "--no-sync", "ruff", "check", "--fix", *scoped),
        cwd=context.repo_root,
        env=environment,
        timeout=context.remaining(),
        check=False,
        new_session=True,
    )
    report.print_step_output(context, completed)
    if not completed.ok:
        report.print_step_error(
            context, f"ruff check failed with exit code {completed.returncode}"
        )
        return completed.returncode
    report.print_step_message(context, "ruff check passed.")
    return 0
