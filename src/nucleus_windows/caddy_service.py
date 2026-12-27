"""Converge the local HTTPS ingress that fronts every service with TLS.

Virtual hosts come from ``services.json``: every service that declares both an
HTTPS endpoint and a plain one gets a site block binding loopback only, so the
proxy adds encrypted local access without exposing a new remote listener. An
upstream service is never touched, and disabling removes only this service.
"""

import shutil
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, output, stream
from nucleus.core.output import Level
from nucleus_windows import misc

"""Public API of this module."""
__all__ = ("sync_caddy_service",)

"""The service name the SCM registry holds."""
_SERVICE = "nucleus-caddy"

"""The admin endpoint Caddy listens on when services.json names none."""
_DEFAULT_ADMIN = ("127.0.0.1", 2019)

"""The command name this step reports under."""
_COMMAND = "caddy-service"


@dataclass(frozen=True, slots=True)
class _Endpoint:
    """One network endpoint a service declares."""

    protocol: str
    """The scheme the endpoint speaks."""

    host: str
    """The address the endpoint binds."""

    port: int
    """The port the endpoint listens on."""


def sync_caddy_service(
    repo_root: Path,
    program_data: Path,
    *,
    enabled: bool,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> bool:
    """Converge the TLS ingress, answering whether it should exist.

    The binary is looked up before anything else, so a host that has not had
    Caddy installed keeps every upstream untouched and gets a warning.
    """
    if not repo_root.is_dir():
        raise FileNotFoundError(f"RepoRoot does not exist: {repo_root}")
    binary = shutil.which("caddy.exe") or shutil.which("caddy")
    if binary is None:
        _report(
            "caddy binary not found in PATH; skipping Caddy service convergence.",
            Level.WARNING,
        )
        return False
    if not enabled:
        misc.remove_nucleus_service(_SERVICE, report=report, stage=stage)
        return False
    root = program_data / "nucleus" / "caddy"
    for subdirectory in (root / "log", root / "config", root / "data"):
        subdirectory.mkdir(parents=True, exist_ok=True)
    declaration = _services(repo_root / "src" / "nucleus_svc" / "services.json")
    if declaration is None:
        _report(
            "failed to read services.json; skipping Caddy service convergence.",
            Level.WARNING,
        )
        return False
    blocks = _blocks(declaration)
    if not blocks:
        _report(
            "no HTTPS virtual hosts discovered; Caddy service would have no sites.",
            Level.WARNING,
        )
    admin = _address(_section(_section(declaration, "caddy"), "network"), "admin")
    host, port = admin if admin is not None else _DEFAULT_ADMIN
    (root / "Caddyfile").write_text(
        "{\n"
        f"  admin {host}:{port}\n"
        "  auto_https disable_redirects\n"
        "}\n"
        "\n" + "".join(f"{block}\n" for block in blocks)
    )
    misc.set_nucleus_service(
        _SERVICE,
        f'"{binary}" run --config "{root / "Caddyfile"}" --adapter caddyfile',
        "nucleus Caddy HTTPS proxy",
        "Managed local Caddy TLS ingress for all configured service HTTPS endpoints",
        report=report,
        stage=stage,
    )
    _report("ensured HTTPS proxy service (nucleus-caddy).")
    return True


def _blocks(declaration: Mapping[str, object]) -> tuple[str, ...]:
    """Return one Caddy site block per service that declares both schemes."""
    blocks: list[str] = []
    for name, value in declaration.items():
        network = _section(value, "network")
        if network is None:
            continue
        endpoints = tuple(
            endpoint
            for endpoint in (_endpoint(network, key) for key in network)
            if endpoint is not None
        )
        secure = [item for item in endpoints if item.protocol == "https"]
        if not secure:
            continue
        plain = next((item for item in endpoints if item.protocol != "https"), None)
        if plain is None:
            _report(
                f"service '{name}' has HTTPS endpoint but no non-HTTPS endpoint; "
                "skipping.",
                Level.WARNING,
            )
            continue
        host = secure[-1]
        blocks.append(
            f"https://{host.host}:{host.port} {{\n"
            "  bind 127.0.0.1 ::1\n"
            "  tls internal\n"
            f"  reverse_proxy {plain.host}:{plain.port}\n"
            "}"
        )
    return tuple(blocks)


def _endpoint(network: Mapping[str, object] | None, key: str) -> _Endpoint | None:
    """Return one declared network endpoint, or ``None`` when it is unreadable."""
    if network is None:
        return None
    declared = network.get(key)
    if not isinstance(declared, dict):
        return None
    # WHY: a decoded JSON object keeps its key and value types, which narrowing
    # a ``Mapping`` would drop.
    fields = _object(declared)
    protocol, host, port = (
        fields.get("protocol"),
        fields.get("host"),
        fields.get("port"),
    )
    if not isinstance(protocol, str) or not isinstance(host, str):
        return None
    if not isinstance(port, int):
        return None
    return _Endpoint(protocol, host, port)


def _address(network: Mapping[str, object] | None, key: str) -> tuple[str, int] | None:
    """Return one declared host and port, which carries no protocol."""
    if network is None:
        return None
    declared = network.get(key)
    if not isinstance(declared, dict):
        return None
    fields = _object(declared)
    host, port = fields.get("host"), fields.get("port")
    if not isinstance(host, str) or not isinstance(port, int):
        return None
    return host, port


def _section(value: object, key: str) -> Mapping[str, object] | None:
    """Return ``value[key]`` as an object, or ``None`` when it is not one."""
    if not isinstance(value, dict):
        return None
    declared = _object(value).get(key)
    if not isinstance(declared, dict):
        return None
    return _object(declared)


def _services(path: Path) -> Mapping[str, object] | None:
    """Return the service declarations, or ``None`` when the file is unusable."""
    if not path.is_file():
        return None
    try:
        declaration = jsonio.read(path)
    except ValueError:
        return None
    if not isinstance(declaration, dict):
        return None
    return _object(declaration)


def _object(value: object) -> Mapping[str, object]:
    """Return ``value`` as an object, or an empty one when it is not."""
    if not isinstance(value, dict):
        return {}
    # WHY: narrowing a ``Mapping`` drops its key and value arguments, which the
    # decoded JSON already carries.
    return cast("Mapping[str, object]", value)


def _report(message: str, level: Level | None = None) -> None:
    """Write one console line for ``message`` at ``level``."""
    output.emit(
        _COMMAND,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
