"""Step 03: the ``pytest`` step inside ``nucleus test``.

The step runs pytest through uv and reports its output. A failing run always
prints the child's capture before the error line, and a passing run prints it
unless the caller asked for quiet output.
"""

import shutil

from nucleus.core.steps import call
from nucleus_test import report
from nucleus_test.registration import RunContext, register_step

"""Public API of this module."""
__all__ = ("run",)

"""The step's stable id."""
_ID = "pytest"

"""The step's position in the run."""
_NUMBER = 3

"""The step's display name."""
_NAME = "Python tests (pytest)"


def run(context: RunContext, paths: tuple[str, ...]) -> int:
    """Run pytest through uv and return its exit code.

    This is the ``pytest`` step inside ``nucleus test``. ``paths`` is unused:
    ``nucleus test`` takes no positional argument.
    """
    del paths
    if shutil.which("uv") is None:
        report.print_step_error(context, "uv is required but was not found in PATH")
        return 1
    environment = context.environment()
    # WHY: a prek Python hook exports its own VIRTUAL_ENV, which breaks uv run.
    if "VIRTUAL_ENV" in environment:
        del environment["VIRTUAL_ENV"]
    # WHY --no-sync: the caller already synced the environment, and a nested sync
    # can replace the running entry point on Windows.
    completed = call(
        context,
        ("uv", "run", "--locked", "--no-sync", "pytest"),
        environment=environment,
    )
    output = completed.stdout + completed.stderr
    if not completed.ok:
        report.print_raw(output)
        report.print_step_error(
            context, f"pytest failed with exit code {completed.returncode}"
        )
        return completed.returncode
    if not context.quiet:
        report.print_raw(output)
    report.print_step_message(context, "pytest passed.")
    return 0


register_step(_NUMBER, _ID, _NAME, run, tools=("uv",))
