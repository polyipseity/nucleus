"""Four Windows posture steps: a CA, a firewall, a Wi-Fi setting, a power policy.

``trust_caddy_local_ca`` retries until the admin endpoint answers,
``openssh_server`` rewrites the managed sshd keys and the service state,
``wifi_mac_randomization`` sets one registry value per adapter, and
``power_policy`` converges the active scheme and Wake-on-LAN.

Each is tolerant: a missing binary warns, a lock timeout is a warning rather than
a rollback, and a disabled feature reverses what it applied.
"""

import re
import shutil
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, output, stream
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = (
    "managed_sshd_keys",
    "openssh_server",
    "power_policy",
    "trust_caddy_local_ca",
    "wifi_mac_randomization",
)

"""The sshd_config keys this module owns, and rewrites on every apply."""
_SSHD_KEYS = (
    "AuthorizedKeysFile",
    "KbdInteractiveAuthentication",
    "PasswordAuthentication",
)

"""The managed sshd_config lines, in the order they are appended."""
_SSHD_MANAGED = (
    "AuthorizedKeysFile .ssh/authorized_keys .ssh/ssh_personal_%u.pub",
    "KbdInteractiveAuthentication no",
    "PasswordAuthentication no",
)

"""The admin endpoint Caddy's local CA is trusted through."""
_DEFAULT_ADMIN = "127.0.0.1:2019"

"""The WlanSvc key whose children are the wireless interfaces."""
_WLAN_INTERFACES = "HKLM:\\SOFTWARE\\Microsoft\\WlanSvc\\Interfaces"

"""The value that turns per-adapter randomisation on or off."""
_RANDOMIZATION = "RandomizationEnabled"

"""The command name these steps report under."""
_COMMAND = "windows-system"


def trust_caddy_local_ca(
    repo_root: Path,
    *,
    enabled: bool,
    attempts: int = 20,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> bool:
    """Trust Caddy's local CA, answering whether trust converged.

    The operation is best-effort on purpose: failing trust must not roll back an
    otherwise good apply, so exhausting the retries is a warning.
    """
    if not repo_root.is_dir():
        raise FileNotFoundError(f"RepoRoot does not exist: {repo_root}")
    if not enabled:
        return False
    binary = shutil.which("caddy.exe") or shutil.which("caddy")
    if binary is None:
        _emit(
            "caddy binary not found in PATH; skipping local CA trust convergence.",
            Level.WARNING,
        )
        return False
    address = _admin_address(repo_root / "src" / "nucleus_svc" / "services.json")
    for attempt in range(1, attempts + 1):
        if stream.run(
            (binary, "trust", "--address", address),
            display=stream.Display.LIVE,
            label=_COMMAND,
            check=False,
            report=report,
            stage=stage,
        ).ok:
            _emit("local CA trusted successfully.")
            return True
        if attempt < attempts:
            time.sleep(1)
    _emit(
        f"failed to trust local CA from {address} after {attempts} attempts",
        Level.WARNING,
    )
    return False


def managed_sshd_keys(lines: Sequence[str], *, enabled: bool) -> tuple[str, ...]:
    """Return ``lines`` without the managed keys, plus them when enabled.

    A commented ``# AuthorizedKeysFile`` is managed too, so a user's leftover
    comment does not survive an apply.
    """
    kept = tuple(line for line in lines if not _manages(line))
    return kept + (_SSHD_MANAGED if enabled else ())


def openssh_server(
    program_data: Path,
    *,
    enabled: bool = True,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> bool:
    """Converge OpenSSH Server's config, service state, and firewall rule."""
    config = program_data / "ssh" / "sshd_config"
    if not config.is_file():
        _emit(
            f"OpenSSH server config not found at '{config}'; skipping OpenSSH parity.",
            Level.WARNING,
        )
        return False
    config.write_text(
        "".join(
            f"{line}\n"
            for line in managed_sshd_keys(
                config.read_text().splitlines(), enabled=enabled
            )
        )
    )
    if not _service_known("sshd", report=report, stage=stage):
        _emit(
            "OpenSSH service not installed; skipping service and firewall convergence.",
            Level.WARNING,
        )
        return False
    if enabled:
        _service("sshd", "config", "start=auto", report=report, stage=stage)
        _service("sshd", "start", report=report, stage=stage)
        return True
    if _service_running("sshd", report=report, stage=stage):
        _service("sshd", "stop", report=report, stage=stage)
    _service("sshd", "config", "start=demand", report=report, stage=stage)
    _firewall("OpenSSH-Server-In-TCP", enabled=False, report=report, stage=stage)
    return False


def wifi_mac_randomization(
    *, enabled: bool, report: stream.Report | None = None, stage: str = "rebuild"
) -> tuple[str, ...]:
    """Set the randomisation value on every Wi-Fi adapter, returning their names.

    Bluetooth and virtual adapters are skipped, because the setting is wireless
    hardware's and writing it elsewhere does nothing.
    """
    interfaces = _registry_children(_WLAN_INTERFACES, report=report, stage=stage)
    if not interfaces:
        _emit(
            "WlanSvc registry path not found; skipping Wi-Fi MAC randomization."
            if not _registry_exists(_WLAN_INTERFACES, report=report, stage=stage)
            else "No WlanSvc interfaces found; skipping Wi-Fi MAC randomization.",
            Level.WARNING,
        )
        return ()
    action = "enabling" if enabled else "disabling"
    target = 1 if enabled else 0
    touched: list[str] = []
    for guid in interfaces:
        path = f"{_WLAN_INTERFACES}\\{guid}"
        name = _registry_value(path, "InterfaceName", report=report, stage=stage)
        description = _registry_value(
            path, "InterfaceDescription", report=report, stage=stage
        )
        labelled = name if isinstance(name, str) else ""
        if not _is_wireless(name, description):
            continue
        parameters = f"{path}\\Parameters"
        _registry_make(parameters, report=report, stage=stage)
        if _registry_value(
            parameters, _RANDOMIZATION, report=report, stage=stage
        ) != target and not _registry_set(
            parameters, _RANDOMIZATION, target, report=report, stage=stage
        ):
            _emit(
                f"failed to set RandomizationEnabled on interface {guid} ({labelled})",
                Level.WARNING,
            )
            continue
        _emit(f"randomization on '{labelled}' ({guid}) {action}d.")
        touched.append(labelled)
    if not touched:
        _emit(
            "No Wi-Fi adapters found in WlanSvc registry; skipping Wi-Fi MAC "
            "randomization.",
            Level.WARNING,
        )
    return tuple(touched)


def power_policy(
    system_root: Path,
    *,
    enabled: bool,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> tuple[tuple[str, ...], ...]:
    """Converge the active power scheme, returning the commands it ran.

    The active scheme is resolved once, so convergence and cleanup both target
    the live scheme rather than a guessed vendor default.
    """
    binary = system_root / "System32" / "powercfg.exe"
    if not binary.exists():
        raise FileNotFoundError(f"powercfg executable not found at '{binary}'.")
    completed = stream.run(
        (str(binary), "/getactivescheme"),
        display=stream.Display.LIVE,
        label=_COMMAND,
        out=sys.stderr,
        err=sys.stderr,
        check=False,
        report=report,
        stage=stage,
    )
    if not completed.ok:
        raise RuntimeError(
            f"Failed to resolve the active Windows power scheme. Exit code: "
            f"{completed.returncode}"
        )
    scheme = _scheme_of(completed.stdout)
    ran: list[tuple[str, ...]] = []
    for change in _power_changes(scheme, enabled):
        completed = stream.run(
            (str(binary), *change.arguments),
            display=stream.Display.LIVE,
            label=_COMMAND,
            check=False,
            report=report,
            stage=stage,
        )
        if not completed.ok:
            raise RuntimeError(f"{change.failure} Exit code: {completed.returncode}")
        ran.append(change.arguments)
    return tuple(ran)


def _admin_address(services_json: Path) -> str:
    """Return the Caddy admin endpoint ``services_json`` declares."""
    if not services_json.is_file():
        return _DEFAULT_ADMIN
    caddy = _object(_object(jsonio.read(services_json)).get("caddy"))
    admin = _object(_object(caddy.get("network")).get("admin"))
    host, port = admin.get("host"), admin.get("port")
    if isinstance(host, str) and port is not None:
        return f"{host}:{port}"
    return _DEFAULT_ADMIN


def _object(value: JSON) -> Mapping[str, JSON]:
    """Return ``value`` as an object, or an empty one when it is not."""
    if not isinstance(value, dict):
        return dict[str, JSON]()
    # WHY: narrowing a ``Mapping`` drops its key and value arguments, which
    # ``JSON`` itself declares.
    return cast("Mapping[str, JSON]", value)


def _manages(line: str) -> bool:
    """Return whether ``line`` is one this module owns."""
    stripped = line.strip()
    return any(
        re.match(rf"^(#\s*)?{key}\b", stripped) is not None for key in _SSHD_KEYS
    )


@dataclass(frozen=True, slots=True)
class _Change:
    """One powercfg invocation and the message that names its failure."""

    arguments: tuple[str, ...]
    """The arguments after the executable."""

    failure: str
    """The message a non-zero status reports."""


def _power_changes(scheme: str, enabled: bool) -> tuple[_Change, ...]:
    """Return the powercfg invocations ``enabled`` selects, in order."""
    if enabled:
        return (
            _Change(
                ("/change", "monitor-timeout-ac", "1"),
                "Failed to set AC display timeout.",
            ),
            _Change(
                ("/change", "monitor-timeout-dc", "1"),
                "Failed to set battery display timeout.",
            ),
            _Change(
                ("/setacvalueindex", scheme, "SUB_BUTTONS", "LIDACTION", "0"),
                "Failed to set AC lid close action to Do Nothing.",
            ),
            _Change(
                ("/setdcvalueindex", scheme, "SUB_BUTTONS", "LIDACTION", "0"),
                "Failed to set battery lid close action to Do Nothing.",
            ),
            _Change(
                ("/change", "standby-timeout-ac", "0"),
                "Failed to disable AC system sleep.",
            ),
            _Change(
                ("/change", "standby-timeout-dc", "0"),
                "Failed to disable battery system sleep.",
            ),
            _Change(
                ("/change", "disk-timeout-ac", "0"),
                "Failed to disable AC disk timeout.",
            ),
            _Change(
                ("/change", "disk-timeout-dc", "0"),
                "Failed to disable battery disk timeout.",
            ),
            _Change(
                ("/setactive", scheme),
                "Failed to reactivate the current power scheme after lid-action changes.",
            ),
        )
    return (
        _Change(
            ("/change", "monitor-timeout-ac", "10"),
            "Failed to restore AC display timeout.",
        ),
        _Change(
            ("/change", "monitor-timeout-dc", "5"),
            "Failed to restore battery display timeout.",
        ),
        _Change(
            ("/setacvalueindex", scheme, "SUB_BUTTONS", "LIDACTION", "1"),
            "Failed to restore AC lid close action to Sleep.",
        ),
        _Change(
            ("/setdcvalueindex", scheme, "SUB_BUTTONS", "LIDACTION", "1"),
            "Failed to restore battery lid close action to Sleep.",
        ),
        _Change(
            ("/change", "standby-timeout-ac", "25"),
            "Failed to restore AC system sleep timeout.",
        ),
        _Change(
            ("/change", "standby-timeout-dc", "25"),
            "Failed to restore battery system sleep timeout.",
        ),
        _Change(
            ("/change", "disk-timeout-ac", "20"), "Failed to restore AC disk timeout."
        ),
        _Change(
            ("/change", "disk-timeout-dc", "10"),
            "Failed to restore battery disk timeout.",
        ),
        _Change(
            ("/setactive", scheme),
            "Failed to reactivate the current power scheme after restoring defaults.",
        ),
    )


def _scheme_of(stdout: str) -> str:
    """Return the scheme GUID ``powercfg`` reported."""
    match = re.search(
        r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})",
        stdout,
    )
    if match is None:
        raise RuntimeError(
            f"Failed to parse active power scheme GUID from output: {stdout.strip()}"
        )
    return cast("str", match.group(1))


def _is_wireless(name: str | int | None, description: str | int | None) -> bool:
    """Return whether one WlanSvc entry is a wireless adapter."""
    by_name = isinstance(name, str) and name.startswith("Wi-Fi")
    by_description = (
        isinstance(description, str)
        and "Wireless" in description
        and "Bluetooth" not in description
    )
    return by_name or by_description


"""The PowerShell command each registry helper runs."""


def _registry_exists(
    path: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> bool:
    """Return whether the registry key ``path`` exists."""
    return (
        _powershell(f"Test-Path -Path '{path}'", report=report, stage=stage) == "True"
    )


def _registry_children(
    path: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> tuple[str, ...]:
    """Return the child key names below ``path``."""
    printed = _powershell(
        f"Get-ChildItem -Path '{path}' | Select-Object -ExpandProperty PSChildName",
        report=report,
        stage=stage,
    )
    return tuple(line for line in printed.splitlines() if line)


def _registry_value(
    path: str, name: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> str | int | None:
    """Return one registry value, or ``None`` when it is absent."""
    printed = _powershell(
        f"(Get-ItemProperty -Path '{path}' -Name '{name}').{name}",
        report=report,
        stage=stage,
    )
    if not printed:
        return None
    try:
        return int(printed)
    except ValueError:
        return printed


def _registry_make(
    path: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> None:
    """Create the registry key ``path``."""
    _powershell(f"$null = New-Item -Path '{path}' -Force", report=report, stage=stage)


def _registry_set(
    path: str,
    name: str,
    value: int,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> bool:
    """Set one ``DWORD`` registry value, answering whether it took."""
    printed = _powershell(
        f"Set-ItemProperty -Path '{path}' -Name '{name}' -Value {value} -Type DWord; $?",
        report=report,
        stage=stage,
    )
    return printed == "True"


def _powershell(
    script: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> str:
    """Run one PowerShell expression and return its trimmed output.

    The registry has no Python binding, so the host's own shell is the callable
    form of it.
    """
    # WHY: Windows registry access is a Windows API surface; ``pwsh`` is the
    # callable form and no other host has the keys this writes.
    completed = stream.run(
        ("pwsh", "-NoProfile", "-NonInteractive", "-Command", script),
        display=stream.Display.LIVE,
        label=_COMMAND,
        out=sys.stderr,
        err=sys.stderr,
        check=False,
        report=report,
        stage=stage,
    )
    return completed.stdout.strip()


def _service_known(
    name: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> bool:
    """Return whether ``name`` resolves as a service."""
    return stream.run(
        ("sc.exe", "query", name),
        display=stream.Display.LIVE,
        label=_COMMAND,
        out=sys.stderr,
        err=sys.stderr,
        check=False,
        report=report,
        stage=stage,
    ).ok


def _service_running(
    name: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> bool:
    """Return whether ``name`` is running."""
    completed = stream.run(
        ("sc.exe", "query", name),
        display=stream.Display.LIVE,
        label=_COMMAND,
        out=sys.stderr,
        err=sys.stderr,
        check=False,
        report=report,
        stage=stage,
    )
    return completed.ok and "RUNNING" in completed.stdout


def _service(
    name: str,
    action: str,
    *arguments: str,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Start, stop, or reconfigure ``name``."""
    stream.run(
        ("sc.exe", action, name, *arguments),
        display=stream.Display.LIVE,
        label=_COMMAND,
        check=False,
        report=report,
        stage=stage,
    )


def _firewall(
    name: str,
    *,
    enabled: bool,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Enable or disable the built-in firewall rule ``name``."""
    verb = "enable" if enabled else "disable"
    stream.run(
        (
            "netsh",
            "advfirewall",
            "firewall",
            "set",
            "rule",
            f"name={name}",
            "new",
            verb,
        ),
        display=stream.Display.LIVE,
        label=_COMMAND,
        check=False,
        report=report,
        stage=stage,
    )


def _emit(message: str, level: Level | None = None) -> None:
    """Write one console line for ``message`` at ``level``."""
    output.emit(
        _COMMAND,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
