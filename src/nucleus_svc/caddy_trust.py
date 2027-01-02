"""Trust Caddy's locally managed CA root, restarting the proxy when it is down.

``caddy trust`` talks to the admin API, so a proxy that is not running cannot be
trusted: a bounded poll waits for one that is still starting, on either path,
and the launchd restart on the elevated path clears one that sits in the penalty
box. The trust itself reports one line and returns a status; the caller owns
what that status means.
"""

import os
import shutil
import time
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from typing import cast

from nucleus.core import jsonio, stream
from nucleus.core.identity import CADDY
from nucleus.core.progress import Progress
from nucleus_svc import console, context, supervisor

"""Public API of this module."""
__all__ = ("NAME", "admin_address", "run")

"""The step name the log line carries, the shared Caddy identity display name."""
NAME = CADDY.name

"""How often the endpoint is asked whether the proxy is back."""
_POLLS = 4

"""The pause between those polls, in seconds."""
_POLL_SECONDS = 0.5

"""The HTTPS proxy job the restart path reloads."""
PROXY_TARGET = "system/org.nixos.httpsProxy"

"""The plist the HTTPS proxy job is loaded from."""
PROXY_PLIST = "/Library/LaunchDaemons/org.nixos.httpsProxy.plist"

"""The admin endpoint a services.json without a caddy block falls back to."""
_FALLBACK = "127.0.0.1:2019"


def run(
    argv: Sequence[str],
    *,
    sudo_prefix: Sequence[str],
    report: stream.Report | None = None,
    stage: str = "post-apply",
    progress: Progress | None = None,
) -> int:
    """Trust the CA for ``user`` or ``sudo``, reporting one line and a status."""
    if len(argv) != 1 or argv[0] in ("-h", "--help") or argv[0] not in ("sudo", "user"):
        console.say(
            f"usage: {NAME} {{sudo|user}}\n"
            "  Trust the Caddy CA certificate for the current user or system-wide."
        )
        return 2 if argv and argv[0] not in ("-h", "--help") else 0
    mode = argv[0]
    if shutil.which("caddy") is None:
        console.notice("caddy not found in PATH, skipping local CA trust", label=NAME)
        return 1
    address = admin_address()
    if not _answering(address):
        if mode == "sudo":
            console.notice("admin endpoint is down, restarting the service", label=NAME)
            if not _restart(sudo_prefix, report=report, stage=stage, progress=progress):
                return _failed(address)
        if not _settle(address):
            return _failed(address)
    if not _attempt(
        mode, address, sudo_prefix, report=report, stage=stage, progress=progress
    ):
        return _failed(address)
    console.say("local CA trusted successfully", label=NAME)
    return 0


def admin_address() -> str:
    """Return the admin ``host:port`` the Caddy service declares."""
    services = context.services_json()
    try:
        parsed = jsonio.read(services)
    except OSError, ValueError:
        return _FALLBACK
    if not isinstance(parsed, Mapping):
        return _FALLBACK
    caddy = cast("Mapping[str, jsonio.JSON]", parsed).get("caddy")
    if not isinstance(caddy, Mapping):
        return _FALLBACK
    network = cast("Mapping[str, jsonio.JSON]", caddy).get("network")
    if not isinstance(network, Mapping):
        return _FALLBACK
    admin = cast("Mapping[str, jsonio.JSON]", network).get("admin")
    if not isinstance(admin, Mapping):
        return _FALLBACK
    host = cast("Mapping[str, jsonio.JSON]", admin).get("host")
    port = cast("Mapping[str, jsonio.JSON]", admin).get("port")
    if not isinstance(host, str) or not isinstance(port, int):
        return _FALLBACK
    return f"{host}:{port}"


def _answering(address: str) -> bool:
    """Return whether the admin endpoint answers its local CA path."""
    try:
        with urllib.request.urlopen(f"http://{address}/pki/ca/local", timeout=2):
            return True
    except urllib.error.URLError, OSError:
        return False


def _settle(address: str) -> bool:
    """Poll the admin endpoint for the restarted proxy to answer again."""
    for _ in range(_POLLS):
        if _answering(address):
            return True
        time.sleep(_POLL_SECONDS)
    return False


def _failed(address: str) -> int:
    """Write the one failure line and return the status the caller reads."""
    console.warn(
        f"local CA trust did not take, run 'sudo caddy trust --address {address}' "
        "to redo it",
        label=NAME,
    )
    return 2


def _attempt(
    mode: str,
    address: str,
    sudo_prefix: Sequence[str],
    *,
    report: stream.Report | None = None,
    stage: str = "post-apply",
    progress: Progress | None = None,
) -> bool:
    """Run one ``caddy trust``, elevating on the ``sudo`` path."""
    argv: tuple[str, ...] = ("caddy", "trust", "--address", address)
    if mode == "sudo":
        # WHY env: the elevated child needs the same PATH, or it cannot find caddy.
        argv = (*sudo_prefix, "env", f"PATH={os.environ['PATH']}", *argv)
    try:
        # WHY PROTOCOL: caddy trust answers with a machine-readable receipt,
        # which is a probe answer rather than progress, so it stays out of the log.
        completed = stream.run(
            argv,
            display=stream.Display.HIDDEN,
            label=NAME,
            reason=stream.HiddenReason.PROTOCOL,
            check=False,
            report=report,
            stage=stage,
            progress=progress,
        )
    except OSError:
        return False
    return completed.ok


def _restart(
    sudo_prefix: Sequence[str],
    *,
    report: stream.Report | None = None,
    stage: str = "post-apply",
    progress: Progress | None = None,
) -> bool:
    """Boot the proxy job out and load it again from its plist.

    Returns whether the job came back and reports nothing: ``run`` owns the one
    line a failed step writes, and launchctl's own text is already archived in
    the hidden child.
    """
    if not supervisor.bootout_wait(
        PROXY_TARGET, sudo_prefix, report=report, stage=stage, progress=progress
    ):
        return False
    loaded, _ = supervisor.bootstrap_plist(
        "system",
        PROXY_PLIST,
        PROXY_TARGET,
        sudo_prefix,
        report=report,
        stage=stage,
        progress=progress,
    )
    return loaded
