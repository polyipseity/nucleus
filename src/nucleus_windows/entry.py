"""The Windows apply entry: the privilege contract, then the ordered convergence.

The PowerShell apply owned this contract. The duties
that only PowerShell could do on this host are now Windows API calls: the
elevation probe, the UAC re-launch of this same entry, and the Machine-scope
environment write with the broadcast that tells running processes about it. The
ordered convergence stays in :mod:`nucleus_windows.apply`, so this module
decides only who runs it.

The privilege probe and the re-launch run before any state change, so an
unelevated apply cannot write anything first.
"""

import ctypes
import importlib
import os
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from nucleus import Invocation
from nucleus.core import jsonio, output
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level
from nucleus_apply import main as nucleus_apply_main
from nucleus_windows import apply as windows_apply
from nucleus_windows import log_management

"""Public API of this module."""
__all__ = ("main",)

"""The label every line this command writes carries."""
_COMMAND = "apply"

"""The host name the apply records and passes to the host-keyed steps."""
_HOST = "Windows"

"""The exit code for a caller mistake, which retrying correctly can fix."""
_USAGE_EXIT = 2

"""The environment variable that names the live checkout."""
_REPO_ROOT = "NUCLEUS_REPO_ROOT"

"""The registry key the Machine-scope environment lives under."""
_MACHINE_ENVIRONMENT = r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"

"""The broadcast handle every top-level window receives."""
_HWND_BROADCAST = 0xFFFF

"""The message that says a setting changed."""
_WM_SETTINGCHANGE = 0x001A

"""Do not wait for a hung window while broadcasting."""
_SMTO_ABORTIFHUNG = 0x0002

"""How long the broadcast waits for each window, in milliseconds."""
_BROADCAST_TIMEOUT = 5000

"""Return the process handle, so the re-launch can be waited on."""
_SEE_MASK_NOCLOSEPROCESS = 0x00000040

"""Run the re-launch on this thread, so the caller can wait for it."""
_SEE_MASK_NOASYNC = 0x00000100

"""Show the elevated session's console window."""
_SW_SHOWNORMAL = 1

"""Wait until the re-launched process ends."""
_INFINITE = 0xFFFFFFFF

"""The usage text ``-h`` and ``--help`` print."""
_USAGE = """Usage: nucleus apply [options]

Options:
  --user <name>              configure this user; repeatable, defaults to the session user
  --config-file <file>       apply this DSC file; repeatable, defaults to the host set
  --no-optional-parity       skip the secrets, user-state, and system parity groups
  --no-secrets-parity        skip the per-user secret materialization
  --no-user-state-parity     skip the per-user home convergence
  --no-system-parity         skip the machine-level remote-access and power steps
  --no-ai-sync               skip the post-apply model sync
  --replica-sync             run the post-apply replica sync now
  --no-vm-sync               skip the post-apply VM config refresh
  --vm-setup                 provision the VMs fully in the post-apply
  --action status            show the apply history instead of applying
  --action health-check      report the health surface (not implemented on Windows)
  --action audit-store       report the store surface (not implemented on Windows)
  -h, --help                 show this help
"""

"""The flags that take no value, in the order the usage text lists them."""
_SWITCHES = (
    "--no-optional-parity",
    "--no-secrets-parity",
    "--no-user-state-parity",
    "--no-system-parity",
    "--no-ai-sync",
    "--replica-sync",
    "--no-vm-sync",
    "--vm-setup",
)

"""The actions the entry runs besides applying."""
_ACTIONS = ("apply", "status", "health-check", "audit-store")

"""The driver that imports this module from the checkout and calls its ``main``.

WHY the module call rather than ``nucleus apply``: the POSIX apply is a
different command, and asking it to converge a Windows host would fail on the
first root it resolves.
"""
_DRIVER = (
    "import sys; sys.path.insert(0, sys.argv[1]); "
    "from nucleus import Invocation; "
    "from nucleus_windows.entry import main; "
    'raise SystemExit(main(Invocation("apply", tuple(sys.argv[2:]), '
    "frozenset(), {})))"
)

"""The message a cancelled or failed elevation prompt reports."""
_CANCELLED = (
    "User cancelled the elevation prompt (UAC). nucleus apply requires elevation "
    "for system configuration."
)

"""The message the refused already-elevated session reports."""
_REFUSED = (
    "This command must not be run as Administrator. Run as a regular user "
    "(elevation is managed internally when needed)."
)


class _EntryError(RuntimeError):
    """The entry cannot run the request, so it stops and reports it."""


@dataclass(frozen=True, slots=True)
class _Values:
    """The ten values the elevated session converges with."""

    users: tuple[str, ...] = ()
    """The users to configure; empty means the session user alone."""

    config_files: tuple[str, ...] = ()
    """The DSC files to apply; empty means the host set."""

    switches: frozenset[str] = frozenset()
    """The no-value flags the caller selected."""


@dataclass(frozen=True, slots=True)
class _Options:
    """Everything the entry's command line selects."""

    action: str = "apply"
    """The action to run, one of :data:`_ACTIONS`."""

    users: tuple[str, ...] = ()
    """The users to configure, as the caller named them."""

    config_files: tuple[str, ...] = ()
    """The DSC files the caller named."""

    switches: frozenset[str] = frozenset()
    """The no-value flags the caller selected."""

    params_json: Path | None = None
    """The document a re-launched elevated session reads its values from."""

    remaining: tuple[str, ...] = ()
    """The arguments after a non-apply action, forwarded to ``nucleus apply``."""

    help: bool = False
    """Whether the caller asked for the usage text instead of a run."""


class _ShellExecuteInfo(ctypes.Structure):
    """``SHELLEXECUTEINFOW``, the one shell elevation call that answers a process."""

    _fields_ = (
        ("cbSize", ctypes.c_ulong),
        ("fMask", ctypes.c_ulong),
        ("hwnd", ctypes.c_void_p),
        ("lpVerb", ctypes.c_wchar_p),
        ("lpFile", ctypes.c_wchar_p),
        ("lpParameters", ctypes.c_wchar_p),
        ("lpDirectory", ctypes.c_wchar_p),
        ("nShow", ctypes.c_int),
        ("hInstApp", ctypes.c_void_p),
        ("lpIDList", ctypes.c_void_p),
        ("lpClass", ctypes.c_wchar_p),
        ("hkeyClass", ctypes.c_void_p),
        ("dwHotKey", ctypes.c_ulong),
        ("hIcon", ctypes.c_void_p),
        ("hProcess", ctypes.c_void_p),
    )


def main(invocation: Invocation) -> int:
    """Run the Windows apply entry and return its exit code."""
    options = _parse(invocation.args)
    if options is None:
        return _USAGE_EXIT
    if options.help:
        sys.stdout.write(_USAGE)
        return 0
    try:
        return _run(options)
    except _EntryError as error:
        _emit(str(error), Level.ERROR)
        return 1


def _run(options: _Options) -> int:
    """Run the action ``options`` selects."""
    match options.action:
        case "status":
            # WHY the handover: status is the Python command's, and it exits with
            # the status that command returned.
            return nucleus_apply_main(
                Invocation("status", ("status", *options.remaining), frozenset(), {})
            )
        case "health-check":
            # WHY no command call: health-check reads df, curl, sops, and the Nix
            # store, none of which this host provides, so claiming a result would
            # be a lie.
            _emit("health-check is not yet implemented for Windows; exiting 0", None)
            return 0
        case "audit-store":
            # WHY no command call: the store audit reports on the Nix store, which
            # this host does not have.
            _emit("audit-store is not yet implemented for Windows; exiting 0", None)
            return 0
        case _:
            return _apply(options)


def _parse(arguments: Sequence[str]) -> _Options | None:
    """Parse the command line, or answer ``None`` after reporting the mistake."""
    users: list[str] = []
    config_files: list[str] = []
    switches: set[str] = set()
    action = "apply"
    params_json: Path | None = None
    index = 0
    while index < len(arguments):
        token = arguments[index]
        match token:
            case "-h" | "--help":
                return _Options(help=True)
            case "--user" | "--config-file" | "--action" | "--params-json":
                if index + 1 >= len(arguments):
                    _emit(f"{token} requires a value", Level.ERROR)
                    return None
                index += 1
                value = arguments[index]
                match token:
                    case "--user":
                        users.append(value)
                    case "--config-file":
                        config_files.append(value)
                    case "--action":
                        action = value
                    case _:
                        params_json = Path(value)
                if token == "--action" and action != "apply":
                    if action not in _ACTIONS:
                        _emit(
                            f"Unknown action '{action}'. Valid actions: apply, status, health-check, audit-store.",
                            Level.ERROR,
                        )
                        return None
                    return _Options(
                        action=action, remaining=tuple(arguments[index + 1 :])
                    )
            case _ if token in _SWITCHES:
                switches.add(token)
            case _:
                _emit(f"unsupported argument '{token}'", Level.ERROR)
                return None
        index += 1
    return _Options(
        action=action,
        users=tuple(users),
        config_files=tuple(config_files),
        switches=frozenset(switches),
        params_json=params_json,
    )


def _apply(options: _Options) -> int:
    """Refuse an already-elevated session, re-launch unelevated, or converge elevated."""
    if options.params_json is not None:
        return _converge(_read_params(options.params_json))
    if _is_administrator():
        _emit(_REFUSED, Level.ERROR)
        return 1
    return _relaunch(
        _Values(
            users=options.users,
            config_files=options.config_files,
            switches=options.switches,
        )
    )


def _relaunch(values: _Values) -> int:
    """Re-launch this entry elevated and return the status the elevated session reported.

    The document is removed on both paths: the cancelled prompt and the session
    that ran, so no parameters are left in the temporary directory.
    """
    path = _write_params(values)
    try:
        status = _elevate(_relaunch_parameters(path))
    finally:
        path.unlink(missing_ok=True)
    if status is None:
        _emit(_CANCELLED, Level.ERROR)
        return 1
    return status


def _write_params(values: _Values) -> Path:
    """Write the ten values to a fresh temporary document and answer its path."""
    handle, name = tempfile.mkstemp(prefix="nucleus-apply-", suffix=".json")
    path = Path(name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(jsonio.dumps(_document(values)))
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path


def _relaunch_parameters(path: Path) -> str:
    """Return the command line the UAC re-launch runs: this entry and nothing else."""
    source = Path(__file__).resolve().parent.parent
    return subprocess.list2cmdline((_DRIVER, str(source), "--params-json", str(path)))


def _read_params(path: Path) -> _Values:
    """Read the document the re-launched session was handed."""
    try:
        return _values(jsonio.read(path))
    except (OSError, TypeError, ValueError) as error:
        raise _EntryError(f"cannot read the apply parameters: {error}") from error


def _document(values: _Values) -> dict[str, JSON]:
    """Return the JSON document that carries ``values``."""
    document: dict[str, JSON] = {
        "users": list(values.users),
        "config_files": list(values.config_files),
    }
    for flag in _SWITCHES:
        document[flag.removeprefix("--").replace("-", "_")] = flag in values.switches
    return document


def _values(document: JSON) -> _Values:
    """Return the values a parameters document carries, refusing a malformed one."""
    if not isinstance(document, Mapping):
        raise TypeError("the apply parameters are not a JSON object")
    body = cast("Mapping[str, JSON]", document)
    return _Values(
        users=_names(body.get("users"), "users"),
        config_files=_names(body.get("config_files"), "config_files"),
        switches=frozenset(
            flag
            for flag in _SWITCHES
            if body.get(flag.removeprefix("--").replace("-", "_")) is True
        ),
    )


def _names(value: JSON, key: str) -> tuple[str, ...]:
    """Return ``value`` as a tuple of names, or the empty tuple when it is absent."""
    if value is None:
        return ()
    if not isinstance(value, list):
        raise TypeError(f"the apply parameters carry no {key} list")
    names: list[str] = []
    for entry in cast("list[JSON]", value):
        if not isinstance(entry, str):
            raise TypeError(
                f"the apply parameters carry a {key} entry that is no string"
            )
        names.append(entry)
    return tuple(names)


def _converge(values: _Values) -> int:
    """Record the environment, then run the ordered convergence in this session."""
    root = log_management.repo_root()
    os.environ[_REPO_ROOT] = str(root)
    os.environ["NUCLEUS_HOST"] = _HOST
    _record_machine_repo_root(root)
    return windows_apply.main(
        Invocation(
            "apply",
            _apply_arguments(values),
            frozenset(),
            {},
        )
    )


def _apply_arguments(values: _Values) -> tuple[str, ...]:
    """Return the convergence's arguments, each value as its own argument.

    Every value is a separate argument so a username with a space cannot split
    into two.
    """
    arguments: list[str] = []
    for user in values.users:
        arguments += ["--user", user]
    for config_file in values.config_files:
        arguments += ["--config-file", config_file]
    arguments += [flag for flag in _SWITCHES if flag in values.switches]
    return tuple(arguments)


def _require_windows() -> None:
    """Refuse a Windows-only call anywhere else, so no branch half-runs off Windows."""
    if sys.platform != "win32":
        raise _EntryError("the Windows apply's privilege contract only runs on Windows")


def _is_administrator() -> bool:
    """Report whether this process already runs elevated."""
    _require_windows()
    windll = ctypes.windll  # ty: ignore[possibly-missing-attribute] - Windows-only ctypes attribute
    return bool(windll.shell32.IsUserAnAdmin())


def _elevate(parameters: str) -> int | None:
    """Start this entry elevated, wait for it, and answer its exit code.

    ``None`` answers a re-launch that never started, which is what a cancelled
    UAC prompt and a refused launch both look like.

    WHY ``ShellExecuteExW`` rather than ``ShellExecuteW``: only the ``Ex`` form
    answers a process handle, and without one the caller cannot wait for the
    elevated session or read the status it exited with.
    """
    _require_windows()
    windll = ctypes.windll  # ty: ignore[possibly-missing-attribute] - Windows-only ctypes attribute
    shell32 = windll.shell32
    shell32.ShellExecuteExW.argtypes = (ctypes.POINTER(_ShellExecuteInfo),)
    shell32.ShellExecuteExW.restype = ctypes.c_int
    info = _ShellExecuteInfo()
    info.cbSize = ctypes.sizeof(_ShellExecuteInfo)
    info.fMask = _SEE_MASK_NOCLOSEPROCESS | _SEE_MASK_NOASYNC
    info.lpVerb = "runas"
    info.lpFile = sys.executable
    info.lpParameters = parameters
    info.nShow = _SW_SHOWNORMAL
    if not shell32.ShellExecuteExW(ctypes.byref(info)) or not info.hProcess:
        return None
    kernel32 = windll.kernel32
    kernel32.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_ulong)
    kernel32.WaitForSingleObject.restype = ctypes.c_ulong
    kernel32.GetExitCodeProcess.argtypes = (
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_ulong),
    )
    kernel32.GetExitCodeProcess.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
    kernel32.CloseHandle.restype = ctypes.c_int
    status = ctypes.c_ulong()
    try:
        kernel32.WaitForSingleObject(info.hProcess, _INFINITE)
        if not kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(status)):
            raise _EntryError("cannot read the elevated session's exit status")
    finally:
        kernel32.CloseHandle(info.hProcess)
    return int(status.value)


def _record_machine_repo_root(root: Path) -> None:
    """Record the checkout at Machine scope when it differs from the recorded one.

    WHY Machine scope: services, scheduled tasks, and new shells resolve the
    checkout without inheriting this process's environment. A stale User-scope
    copy is cleared at the same time, because a per-user value would shadow the
    machine one for that user.
    """
    value = str(root)
    if _machine_repo_root() == value:
        return
    _write_machine_repo_root(value)
    _emit(f"set {_REPO_ROOT}={value} (Machine scope)", None)
    _clear_user_repo_root()
    _broadcast_environment_change()


def _registry() -> Any:
    """Return the ``winreg`` module, which only Windows provides.

    WHY the module is resolved at call time: importing it at module level fails on
    a host without a registry, and this module is imported everywhere. WHY ``Any``:
    a module object carries no static member list, so its members are read the way
    :func:`nucleus_windows.user_state._import_windows` reads them.
    """
    _require_windows()
    return cast("Any", importlib.import_module("winreg"))


def _machine_repo_root() -> str:
    """Return the Machine-scope ``NUCLEUS_REPO_ROOT``, or the empty string when unset."""
    winreg = _registry()
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _MACHINE_ENVIRONMENT) as key:
        try:
            value, _kind = winreg.QueryValueEx(key, _REPO_ROOT)
        except FileNotFoundError:
            return ""
    return value if isinstance(value, str) else ""


def _write_machine_repo_root(value: str) -> None:
    """Store ``value`` as the Machine-scope ``NUCLEUS_REPO_ROOT``."""
    winreg = _registry()
    with winreg.CreateKeyEx(
        winreg.HKEY_LOCAL_MACHINE,
        _MACHINE_ENVIRONMENT,
        0,
        winreg.KEY_SET_VALUE,
    ) as key:
        winreg.SetValueEx(key, _REPO_ROOT, 0, winreg.REG_SZ, value)


def _clear_user_repo_root() -> None:
    """Remove a User-scope ``NUCLEUS_REPO_ROOT``, which would shadow the machine one."""
    winreg = _registry()
    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER,
        "Environment",
        0,
        winreg.KEY_SET_VALUE,
    ) as key:
        try:
            winreg.DeleteValue(key, _REPO_ROOT)
        except FileNotFoundError:
            return


def _broadcast_environment_change() -> None:
    """Tell running processes that the Machine-scope environment changed.

    The return value is not inspected: zero also means no window answered within
    the timeout, which is what a desktop with no shell looks like.
    """
    _require_windows()
    windll = ctypes.windll  # ty: ignore[possibly-missing-attribute] - Windows-only ctypes attribute
    windll.user32.SendMessageTimeoutW(
        _HWND_BROADCAST,
        _WM_SETTINGCHANGE,
        0,
        "Environment",
        _SMTO_ABORTIFHUNG,
        _BROADCAST_TIMEOUT,
        None,
    )


def _emit(message: str, level: Level | None) -> None:
    """Write one console line under this command's label."""
    output.emit(
        _COMMAND,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
