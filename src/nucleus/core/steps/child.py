"""Starting one child for a step, with the run's environment and deadline.

A step that starts a tool needs the same five settings: the repository root as
the working directory, the prepared environment, the time the step has left, the
step's source label for its streamed lines, and a process group so a stalled nix
or pwsh child cannot outlive the step that started it. Keeping that in one place
means a step body names the command it runs rather than repeating the policy.
"""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Protocol

from nucleus.core import stream
from nucleus.core.process import Completed

"""Public API of this module."""
__all__ = ("ChildContext", "run")


class ChildContext(Protocol):
    """What a step context must expose for a child to inherit the run's policy."""

    @property
    def label(self) -> str:
        """Return the F1 source label this step's lines and children carry."""
        ...

    @property
    def repo_root(self) -> Path:
        """Return the checkout the step operates on."""
        ...

    def environment(self) -> Mapping[str, str]:
        """Return this process's environment with the run's root and Nix config set."""
        ...

    def remaining(self) -> float | None:
        """Return the seconds left before the step's deadline, or none when unlimited."""
        ...


def run(
    context: ChildContext,
    argv: Sequence[str],
    *,
    environment: Mapping[str, str] | None = None,
    input: str | None = None,
) -> Completed:
    """Stream one child in ``argv`` from the repository root, never raising.

    ``environment`` overrides the run's prepared environment for one child,
    which is how the configuration eval retries a nix call with a different
    ``NIX_CONFIG`` without changing what later children inherit.
    """
    return stream.run(
        argv,
        display=stream.Display.LIVE,
        label=context.label,
        cwd=context.repo_root,
        env=context.environment() if environment is None else environment,
        input=input,
        timeout=context.remaining(),
        check=False,
    )
