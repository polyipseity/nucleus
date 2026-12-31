"""The Windows apply entry: the privilege contract, then the ordered convergence.

This module enforces the privilege contract with Windows API calls: the
elevation probe and the UAC re-launch of this same entry. After that contract
passes, the elevated convergence writes the Machine-scope environment value and
broadcasts the change to running processes before it runs the ordered
convergence in :mod:`nucleus_windows.apply`.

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
from nucleus.core import cli as core_cli
from nucleus.core import jsonio, output, stream, sudo
from nucleus.core.cli import Parsed, UsageError
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level
from nucleus_apply import run_status
from nucleus_svc import log_management
from nucleus_windows import apply as windows_apply
from nucleus_windows import privilege

"""Public API of this module."""
__all__ = ("COMMAND_SPEC", "main")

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

"""The declarative grammar shared with the Windows apply."""
COMMAND_SPEC = windows_apply.COMMAND_SPEC

"""The verbose stages an apply run selects between."""
_STAGES = ("preflight", "rebuild", "post-apply")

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
    "User cancelled the UAC elevation prompt. nucleus apply requires elevation "
    "for system configuration."
)

"""The message the refused already-elevated session reports."""
_REFUSED = (
    "This command must not be run as Administrator. Run as a regular user. "
    "Elevation is managed internally when needed."
)

"""The message the internal parameter document reports outside an Administrator session."""
_PARAMS_REQUIRES_ADMIN = "The elevated apply parameters require elevation, run from an Administrator session."

"""The message a noninteractive or consoleless UAC relaunch reports."""
_ELEVATION_UNAVAILABLE = (
    "Cannot request elevation: an interactive console is required in "
    "noninteractive mode or when no console window is attached."
)


class _EntryError(RuntimeError):
    """The entry cannot run the request, so it stops and reports it."""


@dataclass(frozen=True, slots=True)
class _Values:
    """The values the elevated session converges with."""

    users: tuple[str, ...] = ()
    """The users to configure; empty means the session user alone."""

    config_files: tuple[str, ...] = ()
    """The DSC files to apply; empty means the host set."""

    switches: frozenset[str] = frozenset()
    """The no-value flags the caller selected."""

    min_free_bytes: str = ""
    """The optional nonnegative free-byte threshold override."""

    verbose: tuple[str, ...] = ()
    """The stages ``--verbose`` selected."""


@dataclass(frozen=True, slots=True)
class _Options:
    """Everything the entry's command line selects."""

    users: tuple[str, ...] = ()
    """The users to configure, as the caller named them."""

    config_files: tuple[str, ...] = ()
    """The DSC files the caller named."""

    switches: frozenset[str] = frozenset()
    """The no-value flags the caller selected."""

    min_free_bytes: str = ""
    """The optional nonnegative free-byte threshold override."""

    verbose: tuple[str, ...] = ()
    """The stages ``--verbose`` selected."""

    params_json: Path | None = None
    """The document a re-launched elevated session reads its values from."""

    help: bool = False
    """Whether the caller asked for the usage text instead of a run."""


# ref: mingw-w64 `winnt.h` -- HANDLE is `typedef void *HANDLE` (PVOID), so
# ctypes represents the opaque process HANDLE as `c_void_p` in this structure
# and in the kernel32 prototypes below.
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
    try:
        try:
            parsed = core_cli.parse_invocation(
                COMMAND_SPEC, invocation, allow_hidden=True
            )
        except UsageError as error:
            return core_cli.fail_usage(COMMAND_SPEC, error)
        if parsed.help:
            return core_cli.write_help(COMMAND_SPEC, parsed.command)
        if parsed.command == ("status",):
            # WHY the handover: status is the Python command's, and it exits with
            # the status that command returned.
            return run_status(parsed)
        options = _options_from_parsed(parsed)
        return _run(options)
    except _EntryError as error:
        _emit(str(error), Level.ERROR)
        return 1
    except UsageError as error:
        return core_cli.fail_usage(COMMAND_SPEC, error)


def _run(options: _Options) -> int:
    """Run the action ``options`` selects."""
    return _apply(options)


def _parse(arguments: Sequence[str]) -> _Options | None:
    """Parse the command line with the shared grammar, or answer ``None``."""
    try:
        parsed = core_cli.parse(COMMAND_SPEC, arguments, allow_hidden=True)
        if parsed.help:
            return _Options(help=True)
        return _options_from_parsed(parsed)
    except UsageError:
        return None


def _options_from_parsed(parsed: Parsed) -> _Options:
    """Return the entry options ``parsed`` carries."""
    users = core_cli.values(parsed, "user")
    config_files = core_cli.values(parsed, "config_file")
    if any(not user for user in users):
        raise UsageError(
            "--user requires a non-empty value",
            core_cli.render_usage(COMMAND_SPEC, command=parsed.command),
        )
    if any(not path for path in config_files):
        raise UsageError(
            "--config-file requires a non-empty value",
            core_cli.render_usage(COMMAND_SPEC, command=parsed.command),
        )
    switches = frozenset(
        flag
        for flag in _SWITCHES
        if core_cli.flag(parsed, flag.removeprefix("--").replace("-", "_"))
    )
    params_raw = parsed.values.get("params_json")
    params_json = None
    if params_raw is not None:
        params_json = Path(core_cli.value(parsed, "params_json"))
    min_free_bytes = ""
    if "min_free_bytes" in parsed.values:
        value = core_cli.value(parsed, "min_free_bytes")
        if not value or not value.isascii() or not value.isdigit():
            raise UsageError(
                "--min-free-bytes requires a nonnegative integer value in bytes",
                core_cli.render_usage(COMMAND_SPEC, command=parsed.command),
            )
        min_free_bytes = value.lstrip("0") or "0"
    verbose = _verbose_stages(parsed)
    try:
        stream.Report.for_command(_STAGES, verbose, None)
    except ValueError as error:
        raise UsageError(
            f"invalid --verbose value: {error}, valid stages: {', '.join(_STAGES)}",
            core_cli.render_usage(COMMAND_SPEC, command=parsed.command),
        ) from error
    return _Options(
        users=users,
        config_files=config_files,
        switches=switches,
        min_free_bytes=min_free_bytes,
        verbose=verbose,
        params_json=params_json,
    )


def _verbose_stages(parsed: Parsed) -> tuple[str, ...]:
    """Return the selected verbose stages from the parsed option value."""
    raw = parsed.values.get("verbose")
    if raw is None:
        return ()
    if raw is True:
        return _STAGES
    if isinstance(raw, str):
        return tuple(raw.split(","))
    if isinstance(raw, tuple):
        tokens: list[str] = []
        for item in raw:
            tokens.extend(item.split(","))
        return tuple(tokens)
    raise TypeError("verbose is not a repeatable string option")


def _apply(options: _Options) -> int:
    """Refuse an already-elevated session, re-launch unelevated, or converge elevated."""
    if options.params_json is not None:
        if not privilege.is_administrator():
            raise _EntryError(_PARAMS_REQUIRES_ADMIN)
        return _converge(_read_params(options.params_json))
    if privilege.is_administrator():
        _emit(_REFUSED, Level.ERROR)
        return 1
    if not privilege.is_interactive():
        raise _EntryError(_ELEVATION_UNAVAILABLE)
    return _relaunch(
        _Values(
            users=options.users,
            config_files=options.config_files,
            switches=options.switches,
            min_free_bytes=options.min_free_bytes,
            verbose=options.verbose,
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
    """Write the twelve values to a fresh temporary document and answer its path."""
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
    """Return the command line the UAC re-launch runs: this entry and nothing else.

    ``subprocess.list2cmdline`` quotes arguments into one Windows command line
    using the Microsoft C runtime rules its stdlib docstring cites (MSDN
    "Parsing C++ Command-Line Arguments"): spaces and tabs, double quotes,
    backslashes before quotes, and doubled backslash pairs. The elevated entry
    re-parses that command line, so this standard quoting contract is required
    rather than a hand-written join.
    """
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
        "min_free_bytes": values.min_free_bytes,
        "verbose": list(values.verbose),
    }
    for flag in _SWITCHES:
        document[flag.removeprefix("--").replace("-", "_")] = flag in values.switches
    return document


def _values(document: JSON) -> _Values:
    """Return the values a parameters document carries, refusing a malformed one."""
    if not isinstance(document, Mapping):
        raise TypeError("the apply parameters are not a JSON object")
    body = cast("Mapping[str, JSON]", document)
    min_free = body.get("min_free_bytes")
    if min_free is not None and not isinstance(min_free, str):
        raise TypeError(
            "the apply parameters carry a min_free_bytes value that is no string"
        )
    return _Values(
        users=_names(body.get("users"), "users"),
        config_files=_names(body.get("config_files"), "config_files"),
        switches=frozenset(
            flag
            for flag in _SWITCHES
            if body.get(flag.removeprefix("--").replace("-", "_")) is True
        ),
        min_free_bytes="" if min_free is None else min_free,
        verbose=_names(body.get("verbose"), "verbose"),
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
    os.environ[sudo.NONINTERACTIVE_ENV] = "1"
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
    if values.min_free_bytes != "":
        arguments += ["--min-free-bytes", values.min_free_bytes]
    for stage in values.verbose:
        arguments.append(f"--verbose={stage}")
    return tuple(arguments)


def _require_windows() -> None:
    """Refuse a Windows-only call anywhere else, so no branch half-runs off Windows."""
    if sys.platform != "win32":
        raise _EntryError("the Windows apply's privilege contract only runs on Windows")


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
    _emit(f"set {_REPO_ROOT}={value}, Machine scope", None)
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
