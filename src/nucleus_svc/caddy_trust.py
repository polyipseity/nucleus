"""Trust Caddy's locally managed CA root, recovering the proxy service if needed.

``caddy trust`` talks to the admin API, so a proxy that is not running cannot be
trusted. The retry loop covers a proxy that is still starting; the launchd
recovery covers one that sits in the penalty box, which a fresh bootstrap clears.
The step never fails apply: an untrusted local CA is a warning.
"""

import os
import shutil
import time
from collections.abc import Mapping, Sequence
from typing import cast

from nucleus.core import jsonio, stream
from nucleus_svc import console, context, supervisor

"""Public API of this module."""
__all__ = ("ATTEMPTS", "NAME", "admin_address", "run", "trust")

"""The step name the log line carries."""
NAME = "caddy-trust"

"""How many one-second attempts a trust run makes."""
ATTEMPTS = 20

"""The settle time after a successful re-bootstrap, in seconds."""
SETTLE_SECONDS = 2

"""The HTTPS proxy job the recovery path reloads."""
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
) -> int:
    """Trust the CA for ``user`` or ``sudo``, reporting rather than failing."""
    if len(argv) != 1 or argv[0] in ("-h", "--help") or argv[0] not in ("sudo", "user"):
        console.say(
            "usage: caddy-trust {sudo|user}\n"
            "  Trust the Caddy CA certificate for the current user or system-wide."
        )
        return 2 if argv and argv[0] not in ("-h", "--help") else 0
    mode = argv[0]
    if shutil.which("caddy") is None:
        console.notice(f"{NAME}: caddy not found in PATH; skipping local CA trust")
        return 1
    address = admin_address()
    if trust(
        mode,
        address,
        label=NAME,
        sudo_prefix=sudo_prefix,
        report=report,
        stage=stage,
    ):
        console.say("local CA trusted successfully", label=NAME)
        return 0
    if mode != "sudo":
        console.warn(
            f"failed to trust local CA from admin endpoint {address}; "
            "continuing without failing apply",
            label=NAME,
        )
        return 2
    console.warn(
        "attempting launchd service recovery via bootout/bootstrap...", label=NAME
    )
    if _recover(sudo_prefix, report=report, stage=stage):
        console.warn("launchd service re-bootstrapped; retrying trust...", label=NAME)
        time.sleep(SETTLE_SECONDS)
        if trust(
            mode,
            address,
            label=NAME,
            sudo_prefix=sudo_prefix,
            report=report,
            stage=stage,
        ):
            console.say(
                "local CA trusted successfully (after service recovery)", label=NAME
            )
            return 0
    console.warn(
        f"failed to trust local CA from admin endpoint {address}; "
        "continuing without failing apply",
        label=NAME,
    )
    return 2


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


def trust(
    mode: str,
    address: str,
    *,
    label: str,
    sudo_prefix: Sequence[str],
    report: stream.Report | None = None,
    stage: str = "post-apply",
) -> bool:
    """Retry ``caddy trust`` until it succeeds or the budget runs out."""
    for _ in range(ATTEMPTS):
        if _attempt(mode, address, sudo_prefix, report=report, stage=stage):
            return True
        time.sleep(1)
    return False


def _attempt(
    mode: str,
    address: str,
    sudo_prefix: Sequence[str],
    *,
    report: stream.Report | None = None,
    stage: str = "post-apply",
) -> bool:
    """Run one ``caddy trust``, elevating on the ``sudo`` path."""
    argv: tuple[str, ...] = ("caddy", "trust", "--address", address)
    if mode == "sudo":
        # WHY env: the elevated child needs the same PATH, or it cannot find caddy.
        argv = (*sudo_prefix, "env", f"PATH={os.environ['PATH']}", *argv)
    try:
        completed = stream.run(
            argv,
            display=stream.Display.LIVE,
            label=NAME,
            check=False,
            report=report,
            stage=stage,
        )
    except OSError:
        return False
    return completed.ok


def _recover(
    sudo_prefix: Sequence[str],
    *,
    report: stream.Report | None = None,
    stage: str = "post-apply",
) -> bool:
    """Boot out and re-bootstrap the HTTPS proxy job."""
    if not supervisor.bootout_wait(
        PROXY_TARGET, sudo_prefix, report=report, stage=stage
    ):
        console.warn(
            f"HTTPS proxy service could not be reloaded: launchctl bootout did not "
            f"unload {PROXY_TARGET}",
            label=NAME,
        )
        return False
    loaded, output = supervisor.bootstrap_plist(
        "system", PROXY_PLIST, PROXY_TARGET, sudo_prefix, report=report, stage=stage
    )
    if not loaded:
        console.warn(f"HTTPS proxy service could not be reloaded: {output}", label=NAME)
    return loaded
