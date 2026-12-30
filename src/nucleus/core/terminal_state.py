"""Repair the terminal that the post-activation jobs ran in.

A job that is cancelled leaves whatever it set on the terminal behind, and those
machine modes outlive the process that set them: a Python REPL child that
disabled autowrap (DECAWM) makes the prompt draw past the right edge, and
resizing does not help. ``guard`` snapshots the attributes before the jobs run,
puts them back on the way out, and switches autowrap and cursor visibility back
on, so the tail of a cancelled apply returns a usable terminal.
"""

import contextlib
import os
import sys
from collections.abc import Generator
from typing import cast

if sys.platform != "win32":
    import termios

"""Public API of this module."""
__all__ = ("guard",)

"""The descriptor that names the terminal the apply reads from."""
_STDIN = 0

"""The device that names this process's controlling terminal."""
_TERMINAL = "/dev/tty"

"""The escape that turns autowrap (DECAWM) back on."""
_AUTOWRAP_ON = "\x1b[?7h"

"""The escape that shows the cursor again."""
_CURSOR_VISIBLE = "\x1b[?25h"

"""The escapes that repair both machine modes, written together."""
_REPAIR = _AUTOWRAP_ON + _CURSOR_VISIBLE

"""The shape of the attributes ``termios`` hands back and takes again."""
type _Attributes = list[int | list[int]]


@contextlib.contextmanager
def guard() -> Generator[None]:
    """Put the terminal back the way it was when the wrapped body finishes.

    The body may leave the terminal in raw mode with autowrap and the cursor
    switched off, and it may raise; both are repaired on the way out, before the
    error reaches the caller. With no controlling terminal this does nothing.
    """
    saved = _snapshot()
    try:
        yield
    finally:
        if saved is not None:
            _restore(saved)


def _snapshot() -> _Attributes | None:
    """Return the terminal's attributes to restore, or ``None`` without a terminal."""
    # WHY the platform check first: ``termios`` is bound only on POSIX, so a
    # Windows host would raise ``NameError`` before ``hasattr`` could answer.
    # WHY the member check too: a type checker that reads every platform reports
    # the members of that module as possibly missing.
    if sys.platform == "win32" or not hasattr(termios, "tcgetattr"):
        return None
    if not sys.stdin.isatty():
        return None
    return cast("_Attributes", termios.tcgetattr(_STDIN))


def _restore(saved: _Attributes) -> None:
    """Put ``saved`` back on the terminal and switch the two machine modes on again."""
    # WHY the modes first: they must be repaired even when the attributes cannot
    # be put back, so a terminal that refuses one still gets the other.
    _repair_modes()
    # WHY the member check: ``termios`` carries these members on POSIX only, the
    # same limitation ``_snapshot`` guards against.
    if hasattr(termios, "tcsetattr") and hasattr(termios, "TCSADRAIN"):
        termios.tcsetattr(_STDIN, termios.TCSADRAIN, saved)


def _repair_modes() -> None:
    """Write the escapes that switch autowrap and the cursor back on to the terminal."""
    # WHY: DECAWM and cursor visibility have no termios equivalent, so the two
    # machine modes are repaired by their escape sequences, and those go to the
    # controlling terminal instead of ``sys.stdout``, which the apply replaces
    # with a tee that feeds the run log and would swallow them.
    try:
        descriptor = os.open(_TERMINAL, os.O_WRONLY)
    except OSError:
        # WHY silent: a process without a terminal has nothing to repair, and the
        # cleanup must not replace the failure already on its way to the caller.
        return
    try:
        os.write(descriptor, _REPAIR.encode("ascii"))
    finally:
        os.close(descriptor)
