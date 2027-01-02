"""Keep a converged BetterDisplay virtual screen alive at a fixed interval.

The launchd agent owns restart accounting; this loop only probes, converges a
missing screen, and records success once per healthy transition. A host without
the app is idle: the loop records that state once and keeps polling. It exits
non-zero when an app it has seen disappears or convergence fails, so the
watchdog sees the crash instead of a silent no-op.
"""

import time
from collections.abc import Sequence

from nucleus_macos import _support, betterdisplay
from nucleus_svc import context, health_records, registry

"""Public API of this module."""
__all__ = ("INSTANCE", "INTERVAL", "NAME", "run")

"""The service instance name, which is also its health-record key."""
INSTANCE = "betterdisplay-heartbeat"

"""The step name."""
NAME = "macos-heartbeat-betterdisplay"

"""The label every line from this step carries."""
_LABEL = "betterdisplay"

"""The probe interval in seconds."""
INTERVAL = 60

"""The one argument the loop accepts, which ends it after the first cycle."""
_ONCE = "--once"


def run(argv: Sequence[str]) -> int:
    """Probe until the loop is asked to stop, the app is lost, or converge fails."""
    arguments = tuple(argv)
    if arguments not in ((), (_ONCE,)):
        _support.error(_LABEL, f"unexpected argument {arguments[0]!r}")
        return 2
    once = arguments == (_ONCE,)
    store = health_records.HealthStore.for_scope(
        registry.scope_of_document(context.services_document(), INSTANCE)
    )
    seen_running = False
    idle_recorded = False
    healthy_previous = False
    last_anomaly: str | None = None
    while True:
        if not betterdisplay.app_running():
            if seen_running:
                return 1
            if not idle_recorded:
                store.set_success(INSTANCE)
                idle_recorded = True
        else:
            seen_running = True
            idle_recorded = False
            current = betterdisplay.probe()
            if current.state == "healthy":
                if not healthy_previous:
                    store.set_success(INSTANCE)
                healthy_previous = True
                last_anomaly = None
            elif current.state == "anomaly":
                if current.observed != last_anomaly:
                    _support.warn(
                        _LABEL,
                        "headless display probe returned unexpected state: "
                        f"{current.observed}",
                    )
                    last_anomaly = current.observed
                healthy_previous = False
            elif betterdisplay.converge():
                store.set_success(INSTANCE)
                healthy_previous = True
                last_anomaly = None
            else:
                return 1
        if once:
            return 0
        time.sleep(INTERVAL)
