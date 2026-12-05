"""The Python steps, as one readable table from step number to body.

Each module beside this one implements a step; this table is the only place the
numbers and display names live, so the registry order, the ``--list-steps``
output, and the modules cannot drift apart.
"""

from nucleus_check.checks import code_formatting, powershell_lint
from nucleus_check.registration import StepFn, register_step, registered

"""Public API of this module: the populated registry, read by the runner."""
__all__ = ("registered",)

"""The steps this package implements: number, display name, and body."""
_STEPS: tuple[tuple[int, str, StepFn], ...] = (
    (1, "Code formatting and linting", code_formatting.run),
    (2, "PowerShell syntax", powershell_lint.run),
)


def _register_all() -> None:
    """Record every step in ``_STEPS``, so the loop leaves no module globals."""
    for number, name, run in _STEPS:
        register_step(number, name, run)


_register_all()
