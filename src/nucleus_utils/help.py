"""Render ``nucleus utils`` help from the one declarative grammar."""

from nucleus.core.cli import render_help
from nucleus_utils.spec import COMMAND_SPEC

"""Public API of this module."""
__all__ = ("render",)


def render(*command: str) -> str:
    """Return the canonical help text for one utils command path."""
    return render_help(COMMAND_SPEC, command=tuple(command))
