"""Running another nucleus command from a checkout in a child interpreter.

A command that delegates to a second nucleus command (``gc`` to ``logs``, the
post-apply steps to their refreshers) names this driver: the same interpreter,
the checkout's ``src`` on ``sys.path``, and the command module's ``main``
called with the caller's arguments. The child keeps the parent's streams, so a
delegation streams and reports its own exit status.
"""

import sys
from pathlib import Path

"""Public API of this module."""
__all__ = ("command_argv", "command_driver")

"""The child driver; ``argv[1]`` is the ``src`` root and ``argv[2]`` the command.

WHY the module layout, not the ``nucleus.commands`` entry points: a store tree
carries no installed-distribution metadata, and the package beside every
command is already named for it.
"""
_DRIVER = """import sys
sys.path.insert(0, sys.argv[1])
from importlib import import_module
from nucleus import Invocation
command = sys.argv[2]
raise SystemExit(import_module(f"nucleus_{command}").main(Invocation(command, tuple(sys.argv[3:]), frozenset(), {})))
"""


def command_driver() -> str:
    """Return the ``-c`` program that runs one nucleus command from a checkout.

    The child takes the checkout's ``src`` root as ``argv[1]``, the command name
    as ``argv[2]``, and the command's arguments after it.
    """
    return _DRIVER


def command_argv(source: Path, command: str, *arguments: str) -> tuple[str, ...]:
    """Return the argv that runs ``command`` from ``source`` in a child interpreter."""
    return (sys.executable, "-c", command_driver(), str(source), command, *arguments)
