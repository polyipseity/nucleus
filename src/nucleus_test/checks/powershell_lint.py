"""Step 02: PSScriptAnalyzer over every tracked PowerShell file.

Syntax checking is ``nucleus check``'s job; this step runs the analyzer only,
against the test settings file, which is the full-rule configuration. The
selection, the process split, and the parse live in :mod:`nucleus.core.pssa`;
this module reports each finding under the step label.
"""

from pathlib import Path

from nucleus.core import pssa
from nucleus_test import report
from nucleus_test.registration import RunContext, register_step

"""Public API of this module."""
__all__ = ("run",)

"""The step's stable id."""
_ID = "powershell-lint-test"

"""The step's position in the run."""
_NUMBER = 2

"""The step's display name."""
_NAME = "PowerShell lint with PSSA"

"""The analyzer settings the check reads, relative to the checkout."""
_SETTINGS = Path("scripts") / "test-PSScriptAnalyzerSettings.psd1"


def run(context: RunContext, paths: tuple[str, ...]) -> int:
    """Analyze every tracked PowerShell file and return the step's verdict.

    ``paths`` is unused: ``nucleus test`` takes no positional argument.
    """
    del paths
    return _analyze(context)


def _analyze(context: RunContext) -> int:
    """Run the analyzer over the tracked tree and report what it found."""
    try:
        targets = pssa.tracked_paths(context)
        resolved = pssa.resolve_paths(context, targets)
        diagnostics = pssa.analyse(
            context, resolved, settings=context.repo_root / _SETTINGS
        )
    except pssa.PssaError as error:
        report.print_step_error(context, str(error))
        return 1
    for diagnostic in diagnostics:
        report.print_step_error(context, pssa.format_diagnostic(diagnostic))
    if diagnostics:
        report.print_step_error(context, "PowerShell lint check failed.")
        return 1
    report.print_step_message(
        context, f"PowerShell lint check passed for {len(resolved)} files."
    )
    return 0


register_step(_NUMBER, _ID, _NAME, run, tools=("git", "pwsh"))
