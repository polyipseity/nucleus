"""Service state and control for the three Windows service carriers.

``nucleus_svc`` dispatches macOS to launchd and NixOS to systemd, and uses this
module for Windows services, scheduled tasks, and logon carriers through the
same supervisor surface as the other hosts. The unit tests cover the probe
commands, their argument shapes, and their failure classification.
"""

import re
import sys
from collections.abc import Mapping, Sequence

from nucleus.core import jsonio, stream
from nucleus.core.identity import SVC

"""Public API of this module."""
__all__ = (
    "SERVICE_TYPES",
    "HostServiceError",
    "action",
    "autostart_command",
    "status",
    "warning",
)

"""The host-entry types this module owns, in ``services.json`` spelling."""
SERVICE_TYPES = frozenset(
    {"windows-native", "windows-schtask", "windows-user-autostart"}
)

"""The SCM start types Windows treats as enabled."""
_ENABLED_START_TYPES = frozenset({"Automatic", "AutomaticDelayedStart"})

"""The registry key a per-user service registers its logon carrier under."""
_RUN_KEY = "HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Run"

"""The error text that means the carrier or service is genuinely absent.

WHY whole-output search: a read failure (access denied, a transient SCM error)
must not be reported as a confident not-found, so ``_failure`` searches
``_NOT_FOUND`` across the whole output and only a clear absence is definitive.
"""
_NOT_FOUND = re.compile(
    r"(?i)cannot find|not found|does not exist|NoServiceFoundForGivenName|No MSFT_ScheduledTask"
)

"""The verbs a caller may ask a Windows carrier to perform."""
_ACTIONS = frozenset(
    {"start", "stop", "restart", "enable", "disable", "unblock", "verify"}
)


class HostServiceError(RuntimeError):
    """A Windows carrier reported an action it cannot perform for its type."""


def status(entry: Mapping[str, jsonio.JSON]) -> dict[str, jsonio.JSON]:
    """Return the carrier state of ``entry``, keyed as ``supervisor.status`` keys it."""
    match _type_of(entry):
        case "windows-native":
            return _native_status(entry)
        case "windows-schtask":
            return _schtask_status(entry)
        case "windows-user-autostart":
            return _autostart_status(entry)
        case other:
            raise HostServiceError(f"unsupported service type: {other}")


def autostart_command(name: str) -> str:
    """Return the HKCU Run command ``name`` registers, or the empty string.

    An absent value and an unreadable key both read as no carrier. The key exists
    on every profile, so a read failure here is the same answer as no value: this
    is a probe, not an assertion about the machine.
    """
    completed = stream.run(
        (
            "reg",
            "query",
            _RUN_KEY,
            "/v",
            name,
        ),
        display=stream.Display.LIVE,
        label=SVC.name,
        out=sys.stderr,
        err=sys.stderr,
        check=False,
    )
    if completed.returncode != 0:
        return ""
    return _run_value(completed.stdout)


def warning(
    action: str,
    entry: Mapping[str, jsonio.JSON],
    enabled: bool | None,
) -> str:
    """Return the consequence ``action`` leaves behind, or the empty string.

    Only a scheduled task is re-fired after a stop: its triggers outlive the
    stopped instance and stopping leaves the task enabled. A native service
    starts from its StartType at boot or on request, so nothing revisits a stop.
    """
    match _type_of(entry):
        case "windows-native" | "windows-schtask":
            pass
        case _:
            return ""
    if action == "stop":
        if _type_of(entry) == "windows-schtask":
            return (
                "the scheduled task stays enabled and fires again at its next "
                "trigger, use --disable to stop it for good"
            )
        return ""
    if action == "start" and enabled is False:
        return (
            "the service is not enabled, so it will not start on its own, "
            "use --enable to enable it"
        )
    return ""


def action(entry: Mapping[str, jsonio.JSON], verb: str) -> bool:
    """Perform ``verb`` on ``entry`` and return whether the carrier accepted it."""
    if verb not in _ACTIONS:
        raise HostServiceError(f"unsupported action: {verb}")
    match _type_of(entry):
        case "windows-native":
            return _native_action(entry, verb)
        case "windows-schtask":
            return _schtask_action(entry, verb)
        case "windows-user-autostart":
            return _autostart_action(entry, verb)
        case other:
            raise HostServiceError(f"unsupported service type: {other}")


def _type_of(entry: Mapping[str, jsonio.JSON]) -> str:
    """Return the host entry's ``type``, or the empty string when it is not a string."""
    value = entry.get("type")
    return value if isinstance(value, str) else ""


def _service_name(entry: Mapping[str, jsonio.JSON]) -> str:
    """Return the SCM service name or the HKCU Run value name."""
    value = entry.get("service")
    return value if isinstance(value, str) else ""


def _task_parts(entry: Mapping[str, jsonio.JSON]) -> tuple[str, str]:
    """Return the scheduled task's folder and leaf name.

    ``taskPath`` is the whole path (``\\nucleus\\name``), so the folder is
    everything before the last separator and the name is what follows it.
    """
    value = entry.get("taskPath")
    path = value if isinstance(value, str) else ""
    wiped = path.rstrip("\\")
    if "\\" not in wiped:
        return "", wiped
    folder, _, leaf = wiped.rpartition("\\")
    return folder or "\\", leaf


def _native_status(entry: Mapping[str, jsonio.JSON]) -> dict[str, jsonio.JSON]:
    """Read a native service's SCM state, distinguishing absence from a read failure."""
    service = _service_name(entry)
    completed = stream.run(
        ("sc.exe", "queryex", service),
        display=stream.Display.LIVE,
        label=SVC.name,
        out=sys.stderr,
        err=sys.stderr,
        check=False,
    )
    output = completed.stdout + completed.stderr
    if completed.returncode != 0:
        return _failure(output)
    state = _sc_state(output)
    if not state:
        return _unknown()
    running = state == "RUNNING"
    return {
        "status": "active" if running else "inactive",
        "running": running,
        "enabled": _sc_enabled(service),
        "pid": _sc_pid(output) if running else None,
        "state": state,
        "exitCode": None,
    }


def _schtask_status(entry: Mapping[str, jsonio.JSON]) -> dict[str, jsonio.JSON]:
    """Read a scheduled task's state, distinguishing absence from a read failure."""
    folder, leaf = _task_parts(entry)
    completed = stream.run(
        (
            "schtasks.exe",
            "/query",
            "/tn",
            f"{folder.rstrip(chr(92))}\\{leaf}",
            "/fo",
            "list",
        ),
        display=stream.Display.LIVE,
        label=SVC.name,
        out=sys.stderr,
        err=sys.stderr,
        check=False,
    )
    output = completed.stdout + completed.stderr
    if completed.returncode != 0:
        return _failure(output)
    state = _task_state(output)
    if not state:
        return _unknown()
    enabled = state != "Disabled"
    running = state == "Running"
    return {
        "status": "active" if running else ("inactive" if enabled else "disabled"),
        "running": running,
        "enabled": enabled,
        "pid": None,
        "state": state,
        "exitCode": None,
    }


def _autostart_status(entry: Mapping[str, jsonio.JSON]) -> dict[str, jsonio.JSON]:
    """Read a logon carrier's registered command.

    WHY no process fields: the carrier is an HKCU Run value, not a daemon. Its
    enabled command is the only thing that exists before logon, so a probe of SCM
    or the scheduler would report something that was never meant to exist.
    """
    command = autostart_command(_service_name(entry))
    enabled = bool(command)
    return {
        "status": "user-autostart" if enabled else "not-found",
        "running": False,
        "enabled": enabled,
        "pid": None,
        "state": None,
        "exitCode": None,
    }


def _native_action(entry: Mapping[str, jsonio.JSON], verb: str) -> bool:
    """Run one SCM verb through ``sc.exe``."""
    service = _service_name(entry)
    match verb:
        case "start":
            program: tuple[str, ...] = ("sc.exe", "start", service)
        case "stop":
            program = ("sc.exe", "stop", service)
        case "restart":
            stopped = _sc_accepted(("sc.exe", "stop", service))
            if not stopped:
                return False
            program = ("sc.exe", "start", service)
        case "enable":
            program = ("sc.exe", "config", service, "start=", "auto")
        case "disable":
            program = ("sc.exe", "config", service, "start=", "disabled")
        case "unblock" | "verify":
            return True
        case other:
            raise HostServiceError(f"unsupported action: {other}")
    return _sc_accepted(program)


def _schtask_action(entry: Mapping[str, jsonio.JSON], verb: str) -> bool:
    """Run one scheduler verb through ``schtasks.exe``."""
    folder, leaf = _task_parts(entry)
    target = f"{folder.rstrip(chr(92))}\\{leaf}"
    match verb:
        case "start":
            return _accepted(("schtasks.exe", "/run", "/tn", target))
        case "stop":
            return _accepted(("schtasks.exe", "/end", "/tn", target))
        case "restart":
            _accepted(("schtasks.exe", "/end", "/tn", target))
            return _accepted(("schtasks.exe", "/run", "/tn", target))
        case "enable":
            return _accepted(("schtasks.exe", "/change", "/tn", target, "/enable"))
        case "disable":
            return _accepted(("schtasks.exe", "/change", "/tn", target, "/disable"))
        case "unblock" | "verify":
            return True
        case other:
            raise HostServiceError(f"unsupported action: {other}")


def _autostart_action(entry: Mapping[str, jsonio.JSON], verb: str) -> bool:
    """Reject every verb a logon carrier cannot honour.

    The carrier has no enable gate and no loaded state: logon runs it, nothing
    else starts or stops it. Saying so is better than a silent success.
    """
    name = _service_name(entry)
    if verb in {"unblock", "verify"}:
        return True
    raise HostServiceError(
        f"{name} is a logon carrier, windows-user-autostart, it has no "
        f"'{verb}' action — logon runs it and nothing else starts or stops it"
    )


def _sc_state(output: str) -> str:
    """Return the ``STATE`` line's symbolic state, or the empty string."""
    for line in output.splitlines():
        stripped = line.strip()
        if not stripped.upper().startswith("STATE"):
            continue
        # sc.exe prints "STATE  : 4  RUNNING", so the symbolic name is the last word.
        words = stripped.split()
        return words[-1] if words else ""
    return ""


def _sc_pid(output: str) -> int | None:
    """Return the ``PID`` line's process id, or ``None`` when zero or absent."""
    for line in output.splitlines():
        stripped = line.strip()
        if not stripped.upper().startswith("PID"):
            continue
        _, _, value = stripped.partition(":")
        text = value.strip()
        return int(text) if text.isdigit() and int(text) != 0 else None
    return None


def _sc_enabled(service: str) -> bool | None:
    """Return whether the service's StartType is an enabled one."""
    completed = stream.run(
        ("sc.exe", "qc", service),
        display=stream.Display.LIVE,
        label=SVC.name,
        out=sys.stderr,
        err=sys.stderr,
        check=False,
    )
    output = completed.stdout + completed.stderr
    if completed.returncode != 0:
        return None
    for line in output.splitlines():
        stripped = line.strip()
        if not stripped.upper().startswith("START_TYPE"):
            continue
        # sc.exe prints "START_TYPE : 2   AUTO_START" or "START_TYPE : 4   DISABLED".
        _, _, value = stripped.partition(":")
        answer = value.strip().upper()
        if "DISABLED" in answer:
            return False
        return "AUTO" in answer
    return None


def _sc_accepted(program: Sequence[str]) -> bool:
    """Return whether ``sc.exe`` reported success for ``program``.

    WHY tolerate a non-zero stop: stopping an already-stopped service answers
    with an error that says so, and the caller asked for the stopped state either
    way. Every other verb's failure is a real failure.
    """
    completed = stream.run(
        tuple(program),
        display=stream.Display.LIVE,
        label=SVC.name,
        out=sys.stderr,
        err=sys.stderr,
        check=False,
    )
    return completed.returncode == 0


def _accepted(program: Sequence[str]) -> bool:
    """Return whether ``program`` exited zero."""
    completed = stream.run(
        tuple(program),
        display=stream.Display.LIVE,
        label=SVC.name,
        out=sys.stderr,
        err=sys.stderr,
        check=False,
    )
    return completed.returncode == 0


def _task_state(output: str) -> str:
    """Return the task's ``Status`` value, or the empty string."""
    for line in output.splitlines():
        stripped = line.strip()
        if not stripped.lower().startswith("status"):
            continue
        _, _, value = stripped.partition(":")
        return value.strip()
    return ""


def _run_value(output: str) -> str:
    """Return the command from ``reg query`` output, or the empty string.

    ``reg query`` prints one ``    Name    REG_SZ    command`` line per value; the
    command is everything after the type token, because a path may contain runs
    of spaces that must survive.
    """
    for line in output.splitlines():
        if "REG_SZ" not in line:
            continue
        _, _, value = line.partition("REG_SZ")
        return value.strip()
    return ""


def _failure(output: str) -> dict[str, jsonio.JSON]:
    """Return not-found for a clear absence, unknown for any other read failure."""
    if _NOT_FOUND.search(output):
        return _absent()
    return _unknown()


def _absent() -> dict[str, jsonio.JSON]:
    """Return the state of a carrier the machine does not have."""
    return {
        "status": "not-found",
        "running": False,
        "enabled": False,
        "pid": None,
        "state": None,
        "exitCode": None,
    }


def _unknown() -> dict[str, jsonio.JSON]:
    """Return the state of a carrier whose state could not be read."""
    return {
        "status": "unknown",
        "running": False,
        "enabled": None,
        "pid": None,
        "state": None,
        "exitCode": None,
    }
