"""Step 01: formatting and linting across the tree, then Packer validation.

The shell step ran ``treefmt`` and then ``scripts/check.sh packer
--validate-only``. Both stay children: ``treefmt`` owns every formatter in the
tree, and the Packer verb validates each template in its own directory with the
variables that template requires and filters one documented warning, so the step
keeps calling that verb rather than growing a second implementation of it.
"""

from nucleus.core import process
from nucleus_check import report
from nucleus_check.registration import StepContext

"""Public API of this module."""
__all__ = ("run",)


def run(context: StepContext, paths: tuple[str, ...]) -> int:
    """Format and lint the tree or ``paths``, then validate the Packer templates.

    A run without positional paths formats the whole tree and validates every
    template; a scoped run formats only ``paths`` and validates only the
    templates among them, reporting that it validated none when it has none.
    Returns ``treefmt``'s exit code when formatting fails, otherwise the Packer
    verb's.
    """
    treefmt = process.run(
        ("treefmt", *paths) if context.has_args else ("treefmt",),
        cwd=context.repo_root,
        env=context.environment(),
        timeout=context.remaining(),
        check=False,
        # WHY: each child leads its own process group, so the deadline takes the
        # grandchildren a formatter or Packer spawned along with it.
        new_session=True,
    )
    report.print_step_output(context, treefmt)
    if not treefmt.ok:
        report.print_step_error(
            context, f"treefmt failed with exit code {treefmt.returncode}"
        )
        return treefmt.returncode
    report.print_step_message(context, "treefmt OK.")

    if context.packer_paths:
        packer_exit = _validate_packer(context, context.packer_paths)
    elif not context.has_args:
        packer_exit = _validate_packer(context, ())
    else:
        report.print_step_message(
            context, "0 Packer templates in scope — check-packer not run."
        )
        packer_exit = 0
    if packer_exit == 0:
        report.print_step_message(context, "Packer template validation passed.")
    return packer_exit


def _validate_packer(context: StepContext, paths: tuple[str, ...]) -> int:
    """Run the Packer validation verb over ``paths`` and return its exit code."""
    completed = process.run(
        (
            "bash",
            str(context.repo_root / "scripts" / "check.sh"),
            "packer",
            "--validate-only",
            *paths,
        ),
        cwd=context.repo_root,
        env=context.environment(),
        timeout=context.remaining(),
        check=False,
        new_session=True,
    )
    report.print_step_output(context, completed)
    return completed.returncode
