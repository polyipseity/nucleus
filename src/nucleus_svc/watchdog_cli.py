"""The service watchdog command entry point shared by every host.

The flags keep the ``--name value`` form the Windows scheduler handover passes.
A parse failure exits 2 and a watchdog failure exits 1, each after one error line
under the ``system services`` label so service logs keep a stable command name.
"""

import sys
from collections.abc import Sequence

from nucleus.core import cli as core_cli
from nucleus.core import output, stream
from nucleus.core.cli import Parsed
from nucleus.core.output import Level
from nucleus_svc import watchdog
from nucleus_svc.daemon_spec import DAEMON_SPEC

"""Public API of this module."""
__all__ = ("main",)

"""The command name every error line reports under."""
_COMMAND = "system services"


def main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Run the watchdog once or forever from the shared daemon parser."""
    try:
        parsed = core_cli.parse(
            DAEMON_SPEC, ("daemon", "watchdog", *argv), allow_hidden=True
        )
    except core_cli.UsageError as error:
        return core_cli.fail_usage(DAEMON_SPEC, error)
    if parsed.help:
        return core_cli.write_help(DAEMON_SPEC, parsed.command)
    return run(parsed, report=report, stage=stage)


def run(
    parsed: Parsed, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Run the watchdog with the options already parsed by the shared grammar."""
    oneshot = (
        _flag(core_cli.value(parsed, "oneshot"))
        if "oneshot" in parsed.values
        else False
    )
    scope = core_cli.value(parsed, "scope") if "scope" in parsed.values else None
    try:
        return watchdog.run(oneshot=oneshot, scope=scope, report=report, stage=stage)
    except watchdog.WatchdogError as cause:
        _error(str(cause))
        return 1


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
