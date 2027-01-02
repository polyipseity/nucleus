"""The service-port helpers a start or restart uses to clear stale listeners.

``launchctl`` and ``systemctl`` can only terminate processes in their tracked
tree, so a stray process on a service port would survive a restart and keep the
new instance from binding.
"""

import shutil
import sys
from collections.abc import Mapping

from nucleus.core import jsonio, stream
from nucleus.core.identity import SVC
from nucleus_svc import console, context, timing

"""Public API of this module."""
__all__ = ("cleanup", "extract", "wait_for_port")

"""The read timeout and poll count used while a port clears."""
_TERM_POLLS = 4

"""The poll cadence, in seconds, shared by the port polls."""
_POLL_SECONDS = 0.5


def extract(entry: Mapping[str, jsonio.JSON]) -> tuple[tuple[str, str], ...]:
    """Return one ``(host, port)`` pair per declared endpoint."""
    network = context.object_of(entry.get("network"))
    if network is None:
        return ()
    pairs: list[tuple[str, str]] = []
    for value in network.values():
        endpoint = context.object_of(value)
        if endpoint is None:
            continue
        host = endpoint.get("host")
        port = endpoint.get("port")
        pairs.append(
            (
                host if isinstance(host, str) and host else "0.0.0.0",
                str(port) if isinstance(port, int | str) else "",
            )
        )
    return tuple(pairs)


def cleanup(entry: Mapping[str, jsonio.JSON]) -> None:
    """Terminate whatever still listens on each declared port, ignoring a failure."""
    for _host, port in extract(entry):
        if port:
            terminate(port)


def terminate(port: str) -> bool:
    """Terminate every process listening on ``port``, escalating once to SIGKILL."""
    require_lsof()
    pids = _listeners(port)
    if not pids:
        return True
    stream.run(
        ("kill", "-TERM", *pids),
        display=stream.Display.LIVE,
        label=SVC.name,
        out=sys.stderr,
        err=sys.stderr,
        check=False,
    )
    for _ in range(_TERM_POLLS):
        pids = _listeners(port)
        if not pids:
            return True
        timing.sleep(_POLL_SECONDS)
    stream.run(
        ("kill", "-KILL", *pids),
        display=stream.Display.LIVE,
        label=SVC.name,
        out=sys.stderr,
        err=sys.stderr,
        check=False,
    )
    timing.sleep(_POLL_SECONDS)
    return not _listeners(port)


def wait_for_port(port: str, timeout: float = 5.0) -> bool:
    """Poll until something listens on ``port``, bounded by ``timeout``."""
    require_lsof()
    attempts = int(timeout * 2)
    for _ in range(attempts):
        completed = stream.run(
            ("lsof", "-i", f":{port}"),
            display=stream.Display.HIDDEN,
            reason=stream.HiddenReason.BACKGROUND,
            label=SVC.name,
            check=False,
        )
        if "LISTEN" in completed.stdout:
            return True
        timing.sleep(_POLL_SECONDS)
    return False


def require_lsof() -> None:
    """Refuse to clear or wait on a port without the listener reader."""
    if shutil.which("lsof") is None:
        raise console.SvcError("lsof is required but was not found in PATH")


def _listeners(port: str) -> tuple[str, ...]:
    """Return the pids listening on ``port``."""
    completed = stream.run(
        ("lsof", "-ti", f":{port}"),
        display=stream.Display.HIDDEN,
        reason=stream.HiddenReason.BACKGROUND,
        label=SVC.name,
        check=False,
    )
    if not completed.ok:
        return ()
    return tuple(line.strip() for line in completed.stdout.splitlines() if line.strip())
