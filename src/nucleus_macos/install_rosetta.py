"""Install Rosetta 2 once on Apple Silicon hosts.

``--agree-to-license`` keeps activation non-interactive. Declarative Nix daemon
support for x86_64-darwin is configured separately in ``base.nix`` through
``nix.extraOptions`` / ``extra-platforms``.

WHY not provisioned via Homebrew: Rosetta 2 is a macOS system component,
pre-installed on all Apple Silicon Macs. Homebrew casks declare
``requires_rosetta`` for x86_64 apps, but Rosetta itself is OS-managed and cannot
be installed that way.

WHY the probe suppresses both streams: ``pkgutil`` prints "No receipt for '...'
found" to stderr when absent, which would read as a spurious warning during
apply. The exit code alone determines presence; a real pkgutil failure surfaces
as a failed ``softwareupdate`` call.
"""

import subprocess
from collections.abc import Sequence

from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("NAME", "PACKAGE_ID", "run")

"""The activation step name."""
NAME = "macos-install-rosetta"

"""The label every line from this step carries."""
_LABEL = "rosetta"

"""The receipt whose presence means Rosetta is already installed."""
PACKAGE_ID = "com.apple.pkg.RosettaUpdateAuto"

"""The installer, which downloads about 500 MB on first use."""
SOFTWAREUPDATE = "/usr/sbin/softwareupdate"


def run(argv: Sequence[str]) -> int:
    """Install Rosetta when its receipt is absent.

    ``argv`` carries no flags; the activation script passes none.
    """
    if argv:
        _support.error(_LABEL, f"unexpected argument {argv[0]!r}")
        return 2
    installed = _support.run(("/usr/sbin/pkgutil", "--pkg-info", PACKAGE_ID))
    if installed.returncode == 0:
        return 0
    # WHY an uncaptured child: the download prints its progress to the activation
    # log for several minutes, and capturing it would hide that from the operator.
    completed = subprocess.run(
        (SOFTWAREUPDATE, "--install-rosetta", "--agree-to-license"),
        check=False,
    )
    if completed.returncode != 0:
        _support.fail(_LABEL, "installation failed.")
    return 0
