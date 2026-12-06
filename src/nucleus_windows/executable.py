"""Locating a managed executable among ordered candidate paths.

The PowerShell surface took a name and candidates and threw when none existed.
This keeps both: the first candidate that exists wins, and an empty or absent
list is a named error rather than a silently missing tool.
"""

from __future__ import annotations

from pathlib import Path

"""Public API of this module."""
__all__ = ("ExecutableError", "resolve")


class ExecutableError(LookupError):
    """No candidate path for a named executable exists on disk."""


def resolve(name: str, candidates: tuple[str, ...]) -> str:
    """Return the first candidate that exists, or raise for ``name``.

    A blank candidate is skipped, matching the PowerShell loop's truthiness
    check, so a caller may pass a conditional path without filtering it first.
    """
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return candidate
    raise ExecutableError(f"Unable to resolve managed executable path for '{name}'.")
