"""Step 02: PSScriptAnalyzer over the PowerShell tree.

Syntax checking is ``nucleus check``'s job; this step runs the analyser only,
against the test settings file, which is why the call pins ``-OnlyStep PSSA``.
The analyser writes its own findings, so the step passes them through unchanged
and reports nothing of its own beyond the two section lines.
"""

from nucleus.core.steps import call
from nucleus_test import report
from nucleus_test.registration import RunContext, register_step

"""Public API of this module."""
__all__ = ("run",)

"""The step's stable id."""
_ID = "powershell-lint-test"

"""The step's position in the run."""
_NUMBER = 2

"""The step's display name."""
_NAME = "PowerShell lint (PSSA)"

"""The analyser driver, relative to the checkout."""
_DRIVER = "src/scripts/checks/check-pwsh.ps1"

"""The analyser settings the driver reads, relative to the checkout."""
_SETTINGS = "scripts/test-PSScriptAnalyzerSettings.psd1"


def run(context: RunContext, paths: tuple[str, ...]) -> int:
    """Run the analyser once and return its exit status.

    ``paths`` is unused: ``nucleus test`` takes no positional argument.
    """
    del paths
    report.print_step_message(
        context,
        "--- PSScriptAnalyzer lint (syntax runs in check step 2) ---",
    )
    completed = call(
        context,
        (
            "pwsh",
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-File",
            str(context.repo_root / _DRIVER),
            "-OnlyStep",
            "PSSA",
            "-Settings",
            str(context.repo_root / _SETTINGS),
        ),
    )
    report.print_raw(completed.stdout)
    report.print_raw(completed.stderr)
    report.print_step_message(context, "--- end PSScriptAnalyzer lint ---")
    return 0 if completed.ok else 1


register_step(_NUMBER, _ID, _NAME, run, tools=("pwsh",))
