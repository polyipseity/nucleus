"""The ``nucleus utils`` command: file utilities, activation bookkeeping, and the harness bridge."""

import importlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from nucleus import Invocation

"""Public API of this module."""
__all__ = ("main",)


def main(invocation: Invocation) -> int:
    """Dispatch one ``nucleus utils`` invocation and return its exit code."""
    cli = importlib.import_module("nucleus_utils.cli")
    return cli.main(invocation)
