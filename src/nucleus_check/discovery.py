"""Discovering the check steps from the command's table.

Every live check step is registered in Python, so discovery is the registry plus
one guard: the numbered shell step files the shell runner sourced are gone, and
a numbered ``.sh`` file left in the check library is a hard error rather than a
step that silently cannot run. Discovery still reads the checkout's live
directory, so a step can never come from the installed command's frozen store
snapshot.
"""

import re
from collections.abc import Sequence
from pathlib import Path

from nucleus.core.steps import Step
from nucleus_check.registration import StepContext

"""Public API of this module."""
__all__ = ("DiscoveryError", "discover")


class DiscoveryError(Exception):
    """A step tree that cannot be run as it stands."""


"""The file-name shape the shell runner used to discover a step from."""
_STEP_NAME = re.compile(r"[0-9]{2}-.*\.sh")


def discover(
    checks_dir: Path, registered: Sequence[Step[StepContext]] = ()
) -> tuple[Step[StepContext], ...]:
    """Return every check step, ordered by number.

    A checks directory that cannot be listed is a hard error naming the path,
    never a traceback out of the iteration. A numbered ``.sh`` file is a hard
    error too: nothing sources a step file any more, so a step left there would
    never run, and the error names it instead of hiding it behind a dash row.
    Twins (``.ps1``, ``.py``) and names outside that pattern are ignored.
    """
    try:
        entries = sorted(checks_dir.iterdir(), key=lambda entry: entry.name)
    except OSError as error:
        raise DiscoveryError(f"{checks_dir}: cannot be read: {error}") from error
    for path in entries:
        if _STEP_NAME.fullmatch(path.name):
            raise DiscoveryError(
                f"{path.name}: no Python body; every check step is registered"
            )
    return tuple(sorted(registered, key=lambda step: step.number))
