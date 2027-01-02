"""The endpoint liveness probe behind the listing's ``liveness`` column.

The column reports service health from the declared ``network.default``
endpoint, and an unreadable probe reads as unknown rather than as a confident
false negative.
"""

import socket
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path

from nucleus.core import jsonio, stream
from nucleus.core.identity import SVC
from nucleus_svc import context

"""Public API of this module."""
__all__ = ("column", "probe")

"""The timeout a probe falls back to when no health block names a valid one."""
_DEFAULT_TIMEOUT = 5

"""The curl exit that means the probe timed out rather than that the endpoint is down."""
_CURL_TIMEOUT = 28

"""The curl exit that means the connection failed."""
_CURL_CONNECT_FAILED = 7


def column(document: Mapping[str, jsonio.JSON], key: str, row_class: str) -> str:
    """Return the ``liveness`` cell for one row, without ever raising."""
    if row_class != "live":
        return "n/a"
    service = context.object_of(document.get(key))
    if service is None:
        return "-"
    network = context.object_of(service.get("network"))
    if network is None:
        return "-"
    endpoint = context.object_of(network.get("default"))
    if endpoint is None or not _is_endpoint(endpoint):
        return "-"
    answer = probe(endpoint)
    if answer is True:
        return "live"
    if answer is False:
        return "dead"
    return "unknown"


def probe(endpoint: Mapping[str, jsonio.JSON]) -> bool | None:
    """Return whether ``endpoint`` answers: ``True`` live, ``False`` dead, ``None`` unknown."""
    protocol = endpoint.get("protocol")
    host = endpoint.get("host")
    port = endpoint.get("port")
    if not isinstance(protocol, str) or not protocol:
        return None
    if not isinstance(host, str) or not host:
        return None
    if port is None or port == "":
        return None
    probe_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    timeout = _timeout(endpoint)
    lowered = protocol.lower()
    if lowered == "tcp":
        return _tcp(probe_host, str(port), timeout)
    if lowered not in ("http", "https"):
        return None
    health = context.object_of(endpoint.get("health"))
    if health is None:
        return _tcp(probe_host, str(port), timeout)
    path = health.get("path")
    if not isinstance(path, str) or not path:
        return None
    url = f"{lowered}://{probe_host}:{port}{path}"
    return _http(url, timeout, health)


def _is_endpoint(endpoint: Mapping[str, jsonio.JSON]) -> bool:
    """Return whether ``endpoint`` carries the three fields a probe requires."""
    return all(endpoint.get(field) for field in ("host", "port", "protocol"))


def _timeout(endpoint: Mapping[str, jsonio.JSON]) -> int:
    """Return the declared timeout, or the default for anything unusable."""
    health = context.object_of(endpoint.get("health"))
    if health is None:
        return _DEFAULT_TIMEOUT
    value = health.get("timeoutSeconds")
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        return _DEFAULT_TIMEOUT
    return value


def _tcp(host: str, port: str, timeout: int) -> bool | None:
    """Return whether a TCP connection to ``host:port`` is accepted."""
    try:
        port_number = int(port)
    except ValueError:
        return False
    try:
        with socket.create_connection((host, port_number), timeout=timeout):
            return True
    except OSError:
        return False


def _http(url: str, timeout: int, health: Mapping[str, jsonio.JSON]) -> bool | None:
    """Probe an HTTP endpoint, honouring the declared status and body expectations."""
    expect = context.object_of(health.get("expect"))
    subset = (
        context.object_of(expect.get("bodyJsonSubset")) if expect is not None else None
    )
    wants_subset = subset is not None
    body: Path | None = None
    try:
        if wants_subset:
            with tempfile.NamedTemporaryFile(
                prefix="svc-liveness-body.", delete=False
            ) as handle:
                body = Path(handle.name)
        target = str(body) if body is not None else "/dev/null"
        completed = stream.run(
            (
                "curl",
                "-sS",
                "--max-time",
                str(timeout),
                "--connect-timeout",
                str(timeout),
                "-o",
                target,
                "-w",
                "%{http_code}",
                url,
            ),
            display=stream.Display.LIVE,
            label=SVC.name,
            out=sys.stderr,
            err=sys.stderr,
            check=False,
        )
        if not completed.ok:
            if completed.returncode == _CURL_TIMEOUT:
                return None
            if completed.returncode == _CURL_CONNECT_FAILED:
                return False
            return None
        code = completed.stdout.strip()
        if not (len(code) == 3 and code.isdigit()):
            return None
        if not _status_matches(code, expect):
            return False
        if subset is not None and body is not None:
            return _subset_matches(body, subset)
        return True
    finally:
        if body is not None:
            body.unlink(missing_ok=True)


def _status_matches(code: str, expect: Mapping[str, jsonio.JSON] | None) -> bool:
    """Return whether ``code`` satisfies the declared expectation, defaulting to 2xx."""
    if expect is not None:
        status = expect.get("status")
        if isinstance(status, str) and status:
            return code == status
        status_class = expect.get("statusClass")
        if isinstance(status_class, str):
            return status_class == f"{code[0]}xx"
    return code.startswith("2")


def _subset_matches(body: Path, subset: Mapping[str, jsonio.JSON]) -> bool | None:
    """Return whether the response body carries the declared JSON subset."""
    try:
        response = jsonio.read(body)
    except OSError, ValueError:
        return False
    return _is_subset(subset, response)


def _is_subset(subset: jsonio.JSON, response: jsonio.JSON) -> bool:
    """Return whether ``response`` carries every value ``subset`` names, recursively."""
    expected = context.object_of(subset)
    actual = context.object_of(response)
    if expected is None or actual is None:
        return subset == response
    for key, value in expected.items():
        if key not in actual or not _is_subset(value, actual[key]):
            return False
    return True
