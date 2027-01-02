"""Drive the BetterDisplay command line for the headless virtual screen.

The activation step and the heartbeat both converge the same virtual screen, so
the probe, the expected specification, and the discard-and-recreate sequence
live here once. Every call names an absolute binary, because activation and
launchd both run with a store-only PATH.
"""

import time
from dataclasses import dataclass
from typing import Literal

from nucleus_macos import _support

"""Public API of this module."""
__all__ = (
    "APP",
    "BIN",
    "DISPLAY_NAME",
    "OPEN",
    "PGREP",
    "START_TIMEOUT",
    "Probe",
    "ProbeState",
    "app_running",
    "converge",
    "probe",
    "spec_matches",
    "start_app",
    "tag_ids",
    "verify",
)

"""The BetterDisplay command line inside its app bundle."""
BIN = "/Applications/BetterDisplay.app/Contents/MacOS/BetterDisplay"

"""The app bundle the start command opens."""
APP = "/Applications/BetterDisplay.app"

"""The app launcher."""
OPEN = "/usr/bin/open"

"""The process matcher, which activation's PATH does not carry."""
PGREP = "/usr/bin/pgrep"

"""The virtual screen this module converges."""
DISPLAY_NAME = "HeadlessDisplay"

"""How many seconds the start command waits for the app to appear."""
START_TIMEOUT = 15

"""The states a probe can observe."""
ProbeState = Literal["healthy", "anomaly", "missing"]


@dataclass(frozen=True)
class Probe:
    """One probe's state, and the raw value the app reported."""

    state: ProbeState
    observed: str


def app_running() -> bool:
    """Report whether a BetterDisplay process is running."""
    return _support.capture((PGREP, "-x", "BetterDisplay")).returncode == 0


def start_app() -> bool:
    """Open the app in the background and wait for its process to appear.

    WHY the open result is not checked and a bounded poll decides instead: open
    can report failure while LaunchServices still starts the app, and the
    process appearing is the condition the caller needs.
    """
    _support.run((OPEN, "-g", "-a", APP))
    for _ in range(START_TIMEOUT):
        if app_running():
            return True
        time.sleep(1)
    return app_running()


def probe() -> Probe:
    """Read the virtual screen's connected state and classify it."""
    completed = _support.capture(
        (BIN, "get", f"-name={DISPLAY_NAME}", "-connected"),
    )
    observed = completed.stdout.strip()
    if completed.returncode != 0 or not observed or observed == "Failed.":
        return Probe("missing", observed)
    if observed == "on,on":
        return Probe("healthy", observed)
    return Probe("anomaly", observed)


def tag_ids() -> list[str]:
    """Return the sorted, unique tag identifiers the screen currently owns."""
    completed = _support.capture(
        (BIN, "get", "-identifiers", f"-name={DISPLAY_NAME}"),
    )
    if completed.returncode != 0:
        return []
    found: set[str] = set()
    for line in completed.stdout.splitlines():
        if '"tagID"' not in line:
            continue
        fields = line.split('"')
        if len(fields) >= 4:
            found.add(fields[3])
    return sorted(found)


def spec_matches() -> bool:
    """Report whether the screen carries the declared virtual-screen spec."""
    hidpi = _value("-virtualScreenHiDPI")
    if hidpi != "on":
        return False
    if _value("-aspectWidth") != "16":
        return False
    if _value("-aspectHeight") != "10":
        return False
    if _value("-multiplierStep") != "80":
        return False
    resolution = _value("-resolution")
    return resolution is not None and resolution != ""


def converge() -> bool:
    """Discard every tag the screen owns, then create it with the declared spec."""
    for tag in tag_ids():
        if _support.run((BIN, "discard", f"-tagID={tag}")).returncode != 0:
            return False
    created = _support.run(
        (
            BIN,
            "create",
            "-type=VirtualScreen",
            f"-virtualScreenName={DISPLAY_NAME}",
            "-aspectWidth=16",
            "-aspectHeight=10",
            "-multiplierStep=80",
            "-virtualScreenHiDPI=on",
            "-connected=on",
        )
    )
    return created.returncode == 0


def verify() -> bool:
    """Report whether the screen is healthy, single, and on the declared spec."""
    if probe().state != "healthy":
        return False
    if len(tag_ids()) != 1:
        return False
    return spec_matches()


def _value(flag: str) -> str | None:
    """Return one screen property, or ``None`` when the app rejects the read."""
    completed = _support.capture((BIN, "get", f"-name={DISPLAY_NAME}", flag))
    if completed.returncode != 0:
        return None
    return completed.stdout.strip()
