"""The flags ``nucleus bootstrap`` resolves, with the defaults.

One immutable record carries the values both platform flows read.
``apply_arguments`` holds every token after ``apply`` exactly as they arrived, so
an argument containing a space stays one argument. ``None`` means bootstrap only;
an empty tuple means apply with no arguments.
"""

from dataclasses import dataclass

"""Public API of this module."""
__all__ = ("Options",)


@dataclass(frozen=True, slots=True)
class Options:
    """Every bootstrap flag, after the environment defaults are applied."""

    with_check_deps: bool = False
    force_admin: bool = False
    help: bool = False
    apply_arguments: tuple[str, ...] | None = None
