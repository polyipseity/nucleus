"""The flags ``nucleus bootstrap`` resolves, with the shell's defaults.

Both scripts fed the same five values to their platform flows, so one immutable
record carries them instead of a per-platform copy. ``passthrough`` holds the
arguments after ``--`` already word-split the way the shell's unquoted ``$*``
split them.
"""

from dataclasses import dataclass

"""Public API of this module."""
__all__ = ("Options",)


@dataclass(frozen=True, slots=True)
class Options:
    """Every bootstrap flag, after the environment defaults are applied."""

    apply: bool = False
    ai_sync: bool = True
    replica_sync: bool = False
    target_user: str = ""
    with_check_deps: bool = False
    force_admin: bool = False
    help: bool = False
    passthrough: tuple[str, ...] = ()
