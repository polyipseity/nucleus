"""The mount-table reads a cloud-mount restart needs before it reloads a job.

A reload that starts while the previous volume is still attached gets the new
mount destroyed as a duplicate, leaving the drive missing until the next reboot.
Every bounded probe and the two waits live here.
"""

import os
import sys
import time
from collections.abc import Sequence

from nucleus.core import stream
from nucleus.core.identity import SVC
from nucleus_svc import console, timing

"""Public API of this module."""
__all__ = (
    "contains",
    "remount_until",
    "state",
    "wait_released",
)

"""How long the mount table may take before its read is undeterminable."""
_MOUNT_BOUND_SECONDS = 10.0


def state(
    mount_point: str,
    bound: float = _MOUNT_BOUND_SECONDS,
    *,
    announce: bool = True,
) -> str:
    """Classify the mount table for ``mount_point``, keeping the undeterminable case apart.

    WHY the bound: a hung mount blocks the mount table inside the kernel, and
    these scripts have no ``timeout`` binary to lean on, so a probe that can
    touch a mount carries its own.
    WHY the announcements follow ``announce``: the first read of a wait streams
    live, while every later poll is hidden with a background reason so a whole
    timeout does not repeat the mount-table child's output on each tick. Callers
    that report use the token; callers that act use :func:`contains`.
    """
    try:
        if announce:
            completed = stream.run(
                ("mount",),
                display=stream.Display.LIVE,
                label=SVC.name,
                timeout=bound,
                check=False,
                out=sys.stderr,
                err=sys.stderr,
            )
        else:
            completed = stream.run(
                ("mount",),
                display=stream.Display.HIDDEN,
                label=SVC.name,
                reason=stream.HiddenReason.BACKGROUND,
                timeout=bound,
                check=False,
                out=sys.stderr,
                err=sys.stderr,
            )
    except TimeoutError:
        return "unknown:probe-bound"
    if not completed.ok:
        return f"unknown:mount-status-{completed.returncode}"
    if not completed.stdout:
        return "absent:empty"
    if f" on {mount_point} (" in completed.stdout:
        return "present"
    return "absent:not-listed"


def contains(mount_point: str, *, announce: bool = True) -> bool:
    """Return whether ``mount_point`` may be mounted, warning on the two unknowable reads.

    Callers act on a "not mounted" answer by starting a mount on top of the
    volume, so an undeterminable table must keep reading as present.
    """
    kind = state(mount_point, announce=announce)
    match kind:
        case "present":
            return True
        case "absent:empty":
            console.warn(
                f"the mount table is empty, assuming '{mount_point}' is not mounted",
                label="svc-instances",
            )
            return False
        case "absent:not-listed":
            return False
        case "unknown:probe-bound":
            return True
        case _:
            console.warn(
                f"could not read the mount table, mount exited {kind.rsplit('-', 1)[-1]}, "
                f"assuming '{mount_point}' is mounted",
                label="svc-instances",
            )
            return True


def wait_released(mount_point: str, timeout: float = 30.0) -> bool:
    """Wait until ``mount_point`` leaves the mount table, bounded by ``timeout``."""
    if not mount_point:
        return True
    interval = _poll_interval(0.5)
    attempts = int(timeout / interval + 0.999999)
    ticks = 0
    announce = True
    while contains(mount_point, announce=announce):
        announce = False
        if ticks >= attempts:
            return False
        timing.sleep(interval)
        ticks += 1
    return True


def remount_until(
    mount_point: str,
    target: str,
    prefix: Sequence[str],
    budget: float,
    *,
    interval: float = 5.0,
    max_launches: int = 4,
) -> bool:
    """Kick a stopped mount agent until the volume attaches, within ``budget``.

    WHY the retry: a mount provider can refuse the first attempts right after
    its own restart while a later one serves the volume, and the mount agent
    does not retry such a refusal, so the bounded retry belongs to the command
    that wants the mount up.
    A launch still in flight is never interrupted: an attach may take its own
    bound, and kicking it again would destroy an attempt that could still
    succeed. An unreadable table polls without spending a launch, and the budget
    still ends that run.
    WHY two bounds: the budget is wall clock from the first poll, and the seconds
    slept are a second bound on that same budget, because every poll also pays
    the reader's own time.
    """
    start = time.monotonic()
    slept = 0.0
    launches = 1
    announced = False
    first = True
    while True:
        current = state(mount_point, announce=first)
        first = False
        if current == "present":
            return True
        if (
            time.monotonic() - start >= budget
            or slept >= budget
            or launches >= max_launches
        ):
            return False
        if current.startswith("unknown:"):
            if not announced:
                console.notice(
                    f"the mount table for '{mount_point}' could not be read, "
                    f"{current.removeprefix('unknown:')}, waiting up to "
                    f"{budget:g}s for it",
                    label="svc-instances",
                )
                announced = True
        else:
            completed = stream.run(
                (*prefix, "launchctl", "print", target),
                display=stream.Display.LIVE,
                label=SVC.name,
                out=sys.stderr,
                err=sys.stderr,
                check=False,
            )
            if "state = running" not in completed.stdout:
                stream.run(
                    (*prefix, "launchctl", "kickstart", "-k", target),
                    display=stream.Display.LIVE,
                    label=SVC.name,
                    out=sys.stderr,
                    err=sys.stderr,
                    check=False,
                )
                launches += 1
        timing.sleep(interval)
        slept += interval


def _poll_interval(default: float) -> float:
    """Return the poll interval, honouring the suite's override."""
    raw = os.environ.get("NUCLEUS_TEST_POLL_INTERVAL")
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if value > 0 else default
