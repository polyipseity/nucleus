"""Log directory helpers, sanitization, and time-based expiry for Windows services.

Paths come from ``services.json`` ``$logging``, with the host key and platform
read through :mod:`nucleus.core.platform_registry` and the template and its
expansion owned by :mod:`nucleus.core.services`. Rotation belongs to
``nucleus logs``, so this module holds none of it.

An override that is merely blank still wins, because an override counts by
truthiness; both log templates expand a leading ``~`` and their ``%NAME%`` forms;
and a duration the grammar does not accept expires seven days.
"""

import os
import re
import sys
import time
from collections.abc import Mapping
from pathlib import Path

from nucleus.core import platform_registry, process, services, stream
from nucleus.core.identity import SVC

"""Public API of this module."""
__all__ = (
    "LogManagementError",
    "convert_to_sanitized_text",
    "expiry_days",
    "log_dir",
    "remove_expired",
    "repo_root",
    "services_json_path",
    "system_log_dir",
    "writable",
)

"""The environment variable that overrides the USER log directory."""
_LOG_DIR_ENV = "NUCLEUS_LOG_DIR"

"""The environment variable that overrides the SYSTEM log directory."""
_SYSTEM_LOG_DIR_ENV = "NUCLEUS_SYSTEM_LOG_DIR"

"""The environment variable that names the checkout, and wins when it is set."""
_REPO_ROOT_ENV = "NUCLEUS_REPO_ROOT"

"""The marker file that makes a directory a nucleus checkout."""
_CHECKOUT_MARKER = Path("src") / "flake.nix"

"""The registry field naming a host's USER log directory template."""
_LOG_DIR_FIELD = "logDir"

"""The registry field naming a host's SYSTEM log directory template."""
_SYSTEM_LOG_DIR_FIELD = "systemLogDir"

"""The retention an unreadable duration answers."""
_DEFAULT_DAYS = 7

"""The seconds one day holds."""
_SECONDS_PER_DAY = 86400

"""ANSI escape sequences, which never belong in a log file."""
_ANSI = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")

"""Operating System Command sequences, terminated by BEL rather than by a letter."""
_OSC = re.compile(r"\x1b\][^\x07\x1b]*\x07")

"""DCS, SOS, PM, and APC sequences, which end at a String Terminator."""
_DEVICE = re.compile(r"\x1b[PX^_].*\x1b\\")

"""Everything but tab, newline, printable ASCII, and the Latin-1 range."""
_CONTROL = re.compile(r"[^\x09\x0A\x20-\x7E\x80-\xFF]")

"""A whole-day duration, read as days verbatim."""
_DAYS = re.compile(r"^(\d+)d$")

"""A whole-hour duration, rounded up to whole days."""
_HOURS = re.compile(r"^(\d+)h$")

"""The names rotation writes an archive as.

WHY this pattern: ``nucleus logs`` rotation writes ``name.N.log`` and
``name.N.log.gz``, plus a bare compressed ``name.log.gz``.
"""
_EXPIRY = re.compile(r"(\.\d+\.log(\.gz)?$|\.log\.gz$)")

"""The PowerShell that reports whether this user holds an allow-write ACE on a path."""
_ACL_SCRIPT = """
$acl = [System.IO.DirectoryInfo]::new(__PATH__).GetAccessControl()
$rules = $acl.GetAccessRules($true, $true, [System.Security.Principal.SecurityIdentifier])
$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
$allowed = $false
foreach ($rule in $rules) {
  $mine = $identity.User -eq $rule.IdentityReference -or $identity.Groups -contains $rule.IdentityReference
  $write = $rule.FileSystemRights -band [System.Security.AccessControl.FileSystemRights]::Write
  $allow = $rule.AccessControlType -eq [System.Security.AccessControl.AccessControlType]::Allow
  if ($mine -and $write -and $allow) { $allowed = $true }
}
if ($allowed) { 'true' } else { 'false' }
"""


class LogManagementError(Exception):
    """A log path the module cannot resolve from the environment or the registry."""


def repo_root() -> Path:
    """Return the nucleus checkout, walking up from this module's own file.

    ``NUCLEUS_REPO_ROOT`` wins when it is set. A walk that finds no
    ``src/flake.nix`` is an error rather than a default, because every path here
    would otherwise be read from the wrong tree.
    """
    override = os.environ.get(_REPO_ROOT_ENV, "")
    if override.strip():
        return Path(override)
    candidate = Path(__file__).resolve().parent
    while True:
        if (candidate / _CHECKOUT_MARKER).is_file():
            return candidate
        if candidate.parent == candidate:
            break
        candidate = candidate.parent
    raise LogManagementError(
        "cannot resolve nucleus repository root from NUCLEUS_REPO_ROOT or the log "
        "module location"
    )


def services_json_path(root: Path) -> Path:
    """Return the service registry path under ``root``."""
    return services.registry_path(root)


def log_dir(
    root: Path, *, environ: Mapping[str, str] | None = None, create: bool = False
) -> Path:
    """Return the USER log directory, reading ``NUCLEUS_LOG_DIR`` first.

    A non-empty override wins. The template's leading ``~`` expands to this
    user's profile, and its ``%NAME%`` forms expand from ``environ``.
    """
    effective = os.environ if environ is None else environ
    override = effective.get(_LOG_DIR_ENV, "")
    if override:
        path = Path(override)
    else:
        path = _rendered_log_dir(root, effective, _LOG_DIR_FIELD)
    if create:
        _make_directory(path)
    return path


def system_log_dir(
    root: Path, *, environ: Mapping[str, str] | None = None, create: bool = False
) -> Path:
    """Return the SYSTEM log directory, reading ``NUCLEUS_SYSTEM_LOG_DIR`` first.

    A non-empty override wins. The template's leading ``~`` and ``%NAME%`` forms
    expand like the USER template's.
    """
    effective = os.environ if environ is None else environ
    override = effective.get(_SYSTEM_LOG_DIR_ENV, "")
    if override:
        path = Path(override)
    else:
        path = _rendered_log_dir(root, effective, _SYSTEM_LOG_DIR_FIELD)
    if create:
        _make_directory(path)
    return path


def writable(path: Path) -> bool:
    """Return whether the invoking user may write to the log directory ``path``.

    The caller uses this to choose between inline rotation and escalation to the
    SYSTEM-level scheduled task, so a path that is no directory, a host without
    a security descriptor, and a probe that fails all answer ``False``.
    """
    if not path.is_dir():
        return False
    return _acl_allows_write(path)


def convert_to_sanitized_text(text: str | None) -> str:
    """Return ``text`` with ANSI escapes and control characters stripped.

    ``None`` and an empty string answer ``''``; tabs, newlines, printable ASCII,
    and the Latin-1 range survive.
    """
    if not bool(text):
        return ""
    sanitized = _ANSI.sub("", text)
    sanitized = _OSC.sub("", sanitized)
    sanitized = _DEVICE.sub("", sanitized)
    sanitized = sanitized.replace("\r", "")
    return _CONTROL.sub("", sanitized)


def expiry_days(expiry: str = "7d") -> int:
    """Return ``expiry`` in whole days, rounding hours up and defaulting to seven.

    A duration in neither form expires seven days instead of raising.
    """
    matched = _DAYS.match(expiry)
    if matched is not None:
        return int(matched.group(1))
    matched = _HOURS.match(expiry)
    if matched is not None:
        return (int(matched.group(1)) + 23) // 24
    return _DEFAULT_DAYS


def remove_expired(
    path: Path, *, expiry: str = "7d", now: float | None = None
) -> tuple[Path, ...]:
    """Delete archived logs under ``path`` older than ``expiry``, answering those removed.

    ``now`` overrides the current time in seconds, so a test's clock is the one
    the cutoff uses. A path that is no directory, and a retention of zero days
    or fewer, expire nothing.
    """
    if not path.is_dir():
        return ()
    days = expiry_days(expiry)
    if days <= 0:
        return ()
    moment = time.time() if now is None else now
    cutoff = moment - days * _SECONDS_PER_DAY
    removed: list[Path] = []
    for candidate in sorted(path.rglob("*")):
        if not candidate.is_file() or _EXPIRY.search(candidate.name) is None:
            continue
        try:
            stale = candidate.stat().st_mtime < cutoff
        except OSError:
            # WHY: a file that vanished between the walk and the check expired
            # nothing.
            continue
        if not stale:
            continue
        candidate.unlink()
        removed.append(candidate)
    return tuple(removed)


def _rendered_log_dir(root: Path, environ: Mapping[str, str], field: str) -> Path:
    """Return ``field`` for this host from ``root`` with its template forms expanded."""
    path = services_json_path(root)
    host = platform_registry.host_key(environ)
    try:
        document = services.read_registry(path)
        template = services.log_template(document, path, host, field)
    except services.ServicesError as error:
        raise LogManagementError(str(error)) from error
    return services.expand_template(template, environ=environ)


def _make_directory(path: Path) -> None:
    """Create the log directory, tolerating one that already exists.

    WHY a side effect of its own: it creates missing parents and leaves an
    existing directory alone, so a caller that asked for creation gets it once
    and only here.
    """
    path.mkdir(parents=True, exist_ok=True)


def _acl_allows_write(path: Path) -> bool:
    """Return whether the directory's security descriptor grants this user write.

    WHY: ``GetAccessControl`` is a Windows API with no portable spelling, so the
    descriptor is read through one child and a run without that machinery
    answers ``False`` instead of claiming a permission it never checked.
    """
    if sys.platform != "win32":
        return False
    completed = stream.run(
        (
            process.executable("pwsh"),
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            _ACL_SCRIPT.replace("__PATH__", str(path)),
        ),
        display=stream.Display.LIVE,
        label=SVC.name,
        out=sys.stderr,
        err=sys.stderr,
        check=False,
    )
    return completed.ok and completed.stdout.strip().casefold() == "true"
