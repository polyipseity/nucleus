"""Starting one child for a test step, with the run's environment and deadline.

Every step that starts a tool needs the same four settings: the repository root
as the working directory, the prepared environment, the time the step has left,
and its own process group so a stalled nix or pwsh child cannot outlive the step
that started it. Keeping that in one place means a step body names the command
it runs rather than repeating the policy.
"""

from collections.abc import Mapping, Sequence

from nucleus.core import process
from nucleus.core.process import Completed
from nucleus_test.registration import RunContext

"""Public API of this module."""
__all__ = ("call",)


def call(
    context: RunContext,
    argv: Sequence[str],
    *,
    environment: Mapping[str, str] | None = None,
) -> Completed:
    """Start one child in ``argv`` from the repository root, never raising.

    ``environment`` overrides the run's prepared environment for one child,
    which is how the configuration eval retries a nix call with a different
    ``NIX_CONFIG`` without changing what later children inherit.
    """
    return process.run(
        argv,
        cwd=context.repo_root,
        env=context.environment() if environment is None else environment,
        timeout=context.remaining(),
        check=False,
        new_session=True,
    )
