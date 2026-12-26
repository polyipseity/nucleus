"""The service watchdog command entry point shared by every host.

The flags keep the ``--name value`` form the Windows scheduler handover passes.
A parse failure exits 2 and a watchdog failure exits 1, each after one error line
under the ``system/services`` label so service logs keep a stable command name.
"""

import sys
from collections.abc import Sequence

from nucleus.core import output, stream
from nucleus.core.output import Level
from nucleus_svc import watchdog

"""Public API of this module."""
__all__ = ("main",)

"""The command name every error line reports under."""
_COMMAND = "system/services"

"""The optional flags the watchdog accepts, each followed by one value."""
_FLAGS = ("--oneshot", "--scope")


def main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Run the watchdog once or forever from the parsed command-line flags."""
    parsed = _parse(argv)
    if parsed is None:
        return 2
    oneshot_value = parsed.get("--oneshot")
    oneshot = False if oneshot_value is None else _flag(oneshot_value)
    try:
        return watchdog.run(
            oneshot=oneshot, scope=parsed.get("--scope"), report=report, stage=stage
        )
    except watchdog.WatchdogError as cause:
        _error(str(cause))
        return 1


def _parse(argv: Sequence[str]) -> dict[str, str] | None:
    """Return ``name -> value`` flags, or ``None`` after reporting misuse."""
    found: dict[str, str] = {}
    index = 0
    while index < len(argv):
        token = argv[index]
        if token not in _FLAGS:
            _error(f"unknown argument: {token}")
            return None
        if index + 1 >= len(argv):
            _error(f"{token} requires a value")
            return None
        found[token] = argv[index + 1]
        index += 2
    return found


def _flag(value: str) -> bool:
    """Read the PowerShell-style boolean an apply passes as ``$true``."""
    return value.strip().lower() in {"1", "true", "yes"}


def _error(message: str) -> None:
    """Report one error line under the service command's label."""
    output.emit(
        _COMMAND,
        message,
        level=Level.ERROR,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
