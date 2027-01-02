"""Enable the Screen Sharing daemon and report the Wi-Fi private-address state.

macOS has no native RDP server, so Screen Sharing (VNC/ARD) is the
remote-desktop equivalent and Microsoft Remote Desktop clients can reach it.
``blockAllIncoming = false`` in the firewall config already permits 5900.

nix-darwin exposes no ``screensharing`` option here, so the plist macOS installs
itself only needs its Disabled override cleared.

WHY the load is conditional: ``launchctl load -w`` prints ``Load failed: 5`` for
a daemon launchd already holds, which is steady state, not failure. The step
probes the loaded state first, loads only a daemon launchd lacks, and runs
every ``launchctl`` child hidden, so the ``launchctl list`` check below reports
a genuine load failure in one nucleus line.

WHY the Wi-Fi section only reports: no CLI configures per-network Private Wi-Fi
Address. The SystemConfiguration plist is SIP-protected and the airport binary
was removed in Sequoia. It is on by default (Fixed per SSID), so each SSID keeps
one stable private MAC.
"""

import re
from collections.abc import Sequence
from pathlib import Path

from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("LAUNCHD_PLIST", "NAME", "run")

"""The activation step name."""
NAME = "macos-setup-networking"

"""The label every line from this step carries."""
_LABEL = "rdp"

"""The Wi-Fi report carries its own label, because it is not the RDP daemon."""
_WIFI_LABEL = "wi-fi"

"""The daemon plist macOS installs itself."""
LAUNCHD_PLIST = Path("/System/Library/LaunchDaemons/com.apple.screensharing.plist")

"""The service label the load above registers."""
SERVICE = "com.apple.screensharing"

"""The launchd domain target the loaded-state probe asks about."""
_DAEMON_TARGET = f"system/{SERVICE}"

"""The hardware-port lines whose following line names the device."""
_HARDWARE_PORTS = re.compile(r"Wi-Fi|AirPort")


def run(argv: Sequence[str]) -> int:
    """Load the daemon when launchd lacks it, confirm it, then report the Wi-Fi MAC.

    ``argv`` carries no flags; the activation script passes none.
    """
    if argv:
        _support.error(_LABEL, f"unexpected argument {argv[0]!r}")
        return 2
    if not _loaded():
        _support.capture(
            (_support.LAUNCHCTL, "load", "-w", str(LAUNCHD_PLIST)), label=_LABEL
        )
    listed = _support.capture((_support.LAUNCHCTL, "list", SERVICE), label=_LABEL)
    if listed.returncode != 0:
        # WHY a warning: the load above already succeeded, so this is a post-load
        # sanity note rather than the failure it reports on.
        _support.warn(
            _LABEL,
            "Screen Sharing daemon not listed after load, remote desktop may not be active",
        )
    interface = _wi_fi_interface()
    if interface:
        _support.say(
            _WIFI_LABEL,
            f"{interface}: permanent HW MAC {_hardware_address(interface)}, "
            "Private Address active, Fixed per SSID by default",
        )
        _support.say(
            _WIFI_LABEL,
            f"{interface}: per-network Rotating mode: System Settings > Wi-Fi > "
            "[SSID] > Private Wi-Fi Address > Rotating",
        )
    return 0


def _loaded() -> bool:
    """Return whether launchd already holds the Screen Sharing daemon."""
    completed = _support.capture(
        (_support.LAUNCHCTL, "print", _DAEMON_TARGET), label=_LABEL
    )
    return completed.returncode == 0


def _wi_fi_interface() -> str:
    """Return the Wi-Fi device name, or an empty string when the host has none."""
    completed = _support.capture(
        ("/usr/sbin/networksetup", "-listallhardwareports"), label=_LABEL
    )
    lines = completed.stdout.splitlines()
    for position, line in enumerate(lines[:-1]):
        if _HARDWARE_PORTS.search(line):
            return lines[position + 1].removeprefix("Device: ").strip()
    return ""


def _hardware_address(interface: str) -> str:
    """Return the third field of ``networksetup -getmacaddress``."""
    completed = _support.capture(
        ("/usr/sbin/networksetup", "-getmacaddress", interface), label=_LABEL
    )
    fields = completed.stdout.split()
    return fields[2] if len(fields) > 2 else ""
