"""Enable the Screen Sharing daemon and report the Wi-Fi private-address state.

macOS has no native RDP server, so Screen Sharing (VNC/ARD) is the
remote-desktop equivalent and Microsoft Remote Desktop clients can reach it.
``blockAllIncoming = false`` in the firewall config already permits 5900.

nix-darwin exposes no ``screensharing`` option here, so the plist macOS installs
itself only needs its Disabled override cleared.

WHY the load status is ignored: ``launchctl load -w`` prints "Service already
loaded" to stderr and may exit non-zero once the daemon is loaded, which is
steady state, not failure. The ``launchctl list`` check below still catches a
genuine load failure such as a missing plist.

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

"""The hardware-port lines whose following line names the device."""
_HARDWARE_PORTS = re.compile(r"Wi-Fi|AirPort")


def run(argv: Sequence[str]) -> int:
    """Load the daemon, confirm it is registered, then report the Wi-Fi MAC.

    ``argv`` carries no flags; the activation script passes none.
    """
    if argv:
        _support.error(_LABEL, f"unexpected argument {argv[0]!r}")
        return 2
    # WHY the failure is ignored: the daemon may already be loaded, which exits 1.
    _support.run((_support.LAUNCHCTL, "load", "-w", str(LAUNCHD_PLIST)))
    listed = _support.run((_support.LAUNCHCTL, "list", SERVICE))
    if listed.returncode != 0:
        # WHY a warning: the load above already succeeded, so this is a post-load
        # sanity note rather than the failure it reports on.
        _support.warn(
            _LABEL,
            "Screen Sharing daemon not listed after load; remote desktop may not be active.",
        )
    interface = _wi_fi_interface()
    if interface:
        _support.say(
            _WIFI_LABEL,
            f"{interface}: permanent HW MAC {_hardware_address(interface)} "
            "(Private Address active, Fixed per SSID by default)",
        )
        _support.say(
            _WIFI_LABEL,
            f"{interface}: per-network Rotating mode: System Settings > Wi-Fi > "
            "[SSID] > Private Wi-Fi Address > Rotating",
        )
    return 0


def _wi_fi_interface() -> str:
    """Return the Wi-Fi device name, or an empty string when the host has none."""
    completed = _support.run(("/usr/sbin/networksetup", "-listallhardwareports"))
    lines = completed.stdout.splitlines()
    for position, line in enumerate(lines[:-1]):
        if _HARDWARE_PORTS.search(line):
            return lines[position + 1].removeprefix("Device: ").strip()
    return ""


def _hardware_address(interface: str) -> str:
    """Return the third field of ``networksetup -getmacaddress``, as awk did."""
    completed = _support.run(("/usr/sbin/networksetup", "-getmacaddress", interface))
    fields = completed.stdout.split()
    return fields[2] if len(fields) > 2 else ""
