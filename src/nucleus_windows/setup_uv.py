"""The declarative uv tool set, converged on Windows.

``Invoke-UvSetup`` becomes ``setup_uv`` here: install the Python versions the
declared tools require, then reconcile ``uv tool list`` against the declared set,
uninstalling what the registry no longer names and installing what is missing,
off its lockfile pin, or off the ``flake.lock`` revision its entry pins.

The desired set and the per-tool rationale live in the shared registry
``src/modules/packages/desired.json`` under ``uv -> <host>``. An entry may pin its
version to a ``flake.lock`` node (``"pin": "flake:<node>"``) when the declarative
POSIX provisioning, not a PyPI release, is the authoritative version.

Requires uv on ``PATH``; WinGet DSC's ``astral-sh.uv`` installs it first. The
``%USERPROFILE%\\.local\\bin`` directory uv installs tool binaries into joins the
session ``PATH``, so later steps of the same apply run resolve them.

A failed step reports on stderr and returns, as the original's non-terminating
``Write-NucleusError`` did, leaving the steps behind it unrun.
"""

import os
import re
import shutil
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, output, process
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level
from nucleus.core.result import Err
from nucleus_windows import flake_pin, platform_registry
from nucleus_windows.managed_paths import managed_bin_dir

"""Public API of this module."""
__all__ = ("setup_uv",)

"""The command label every convergence line carries."""
_COMMAND = "uv"

"""The command label the guard lines carry, as the original spelled it."""
_PROBE_COMMAND = "Invoke-UvSetup"

"""The program name ``uv``, from which the spawnable file is derived."""
_UV = "uv"

"""The managed bin directory component uv installs tool binaries below."""
_UV_BIN_COMPONENT = "local"

"""The consolidated lockfile, relative to the repository root."""
_LOCKFILE = Path("src") / "lockfiles" / "lockfile.json"

"""The lockfile key holding the tool pins."""
_LOCKFILE_KEY = "uv"

"""The flake lock the ``flake:`` pins resolve against, relative to the repository root."""
_FLAKE_LOCK = Path("src") / "flake.lock"

"""The desired package registry, relative to the repository root."""
_DESIRED_REGISTRY = Path("src") / "modules" / "packages" / "desired.json"

"""The desired registry key holding the tool entries."""
_DESIRED_KEY = "uv"

"""The session variable holding the search path uv tools resolve through."""
_PATH = "PATH"

"""A ``uv tool list`` line: a tool name, then its ``v``-prefixed version."""
_LISTED_TOOL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\s+v\d")

"""A pin naming a ``flake.lock`` node, which the original matched case-insensitively."""
_FLAKE_PIN = re.compile(r"^flake:(.+)$", re.IGNORECASE)

"""A tool name safe to hand ``uv tool uninstall``."""
_UNINSTALLABLE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

"""One tool's pin: a PyPI version string, a resolved flake revision, or a raw lockfile value."""
type PinEntry = flake_pin.Pin | JSON


@dataclass(frozen=True, slots=True)
class _Declaration:
    """The declared tool set, with the per-tool tables the install path reads."""

    packages: tuple[str, ...]
    """The declared tool names, in registry order."""
    extras: Mapping[str, str]
    """The bracketed extras suffix per tool, such as ``[proxy]``."""
    pythons: Mapping[str, str]
    """The Python version requirement per tool."""
    pins: Mapping[str, flake_pin.Pin]
    """The resolved flake revision per tool the registry pins to one."""


def setup_uv(*, repo_root: Path | None = None) -> None:
    """Converge the declared uv tool set declaratively, installing and pruning.

    ``repo_root`` locates ``src/modules/packages/desired.json``,
    ``src/lockfiles/lockfile.json``, and ``src/flake.lock``; a blank one resolves
    the checkout this module ships in. The host key selects the desired list, so
    a registry without a list for this host stops before anything is installed.

    The declared Python versions install first, then the uninstalls, then the
    installs, and a converged host is reported last. A missing registry, a
    missing uv, and a failed child each report on stderr and return, as the
    original's non-terminating error did.
    """
    root = _repository_root(repo_root)
    versions = _uv_versions(root / _LOCKFILE)

    desired_path = root / _DESIRED_REGISTRY
    if not desired_path.is_file():
        _emit(
            _PROBE_COMMAND,
            f"desired package registry not found at '{desired_path}'",
            Level.ERROR,
        )
        return
    host = platform_registry.host_key(os.environ)
    host_desired = _host_desired(jsonio.read(desired_path), host)
    if host_desired is None:
        _emit(
            _PROBE_COMMAND,
            f"desired package registry has no uv list for host '{host}'",
            Level.ERROR,
        )
        return
    declaration = _declaration(host_desired, root / _FLAKE_LOCK)
    if declaration is None:
        return

    uv_bin_dir = managed_bin_dir(_UV_BIN_COMPONENT, os.environ)
    uv = shutil.which(process.executable(_UV))
    if not bool(uv):
        _emit(
            _PROBE_COMMAND,
            "uv not found on PATH; ensure astral-sh.uv was installed by WinGet DSC "
            "before calling this function",
            Level.ERROR,
        )
        return

    for version in sorted(set(declaration.pythons.values())):
        process.run((uv, "python", "install", version), check=False)

    _prime_session(uv_bin_dir)

    installed = _installed_tools(uv)
    to_remove = _tools_to_remove(installed, declaration.packages)
    to_install = _tools_to_install(declaration, installed, versions)

    for package in to_remove:
        if _UNINSTALLABLE.match(package) is None:
            _emit(_COMMAND, f"skipping invalid uninstall token '{package}'", None)
            continue
        _emit(_COMMAND, f"uninstalling removed tool '{package}'", None)
        completed = process.run((uv, "tool", "uninstall", package), check=False)
        if not completed.ok:
            _emit(
                _COMMAND,
                f"'uv tool uninstall {package}' failed (exit {completed.returncode})",
                Level.ERROR,
            )
            return
        _emit(_COMMAND, f"'{package}' uninstalled", None)

    for package in to_install:
        entry = _pin(declaration.pins, versions, package)
        if not _install(uv, package, entry, declaration, installed):
            return

    if not to_remove and not to_install:
        _emit(_COMMAND, "all managed tools already converged — skipping", None)


def _repository_root(repo_root: Path | None) -> Path:
    """Return the absolute repository root ``repo_root`` names, or the checkout's own.

    The original resolved ``$PSScriptRoot\\..\\..\\..\\..\\..``, five directories
    above ``src/platforms/Windows/modules/setup``; the same directory is two above
    ``src/nucleus_windows`` here. ``Resolve-Path`` normalized the result without
    following a symlink, which ``abspath`` reproduces.
    """
    if repo_root is not None:
        return Path(os.path.abspath(repo_root))
    return Path(__file__).resolve().parents[2]


def _uv_versions(lockfile_path: Path) -> Mapping[str, JSON]:
    """Return the tool pins under ``uv`` in the repository lockfile.

    An absent lockfile answers no pins, as the original's ``Test-Path`` guard
    did, and so does a lockfile without the section. A malformed lockfile raises,
    which is what ``ConvertFrom-Json`` did under the caller's error preference.
    """
    if not lockfile_path.is_file():
        return dict[str, JSON]()
    document = _object(jsonio.read(lockfile_path))
    if document is None:
        return dict[str, JSON]()
    section = _object(_lookup(document, _LOCKFILE_KEY))
    return section if section is not None else dict[str, JSON]()


def _host_desired(document: JSON, host: str) -> JSON:
    """Return the declared tool entries for ``host``, or ``None`` when there are none.

    A registry that is not an object, one without the ``uv`` section, and one
    whose section omits ``host`` all answer ``None``: the original chained two
    member lookups whose ``$null`` result it then tested.
    """
    registry = _object(document)
    if registry is None:
        return None
    section = _object(_lookup(registry, _DESIRED_KEY))
    if section is None:
        return None
    return _lookup(section, host)


def _declaration(host_desired: JSON, flake_lock_path: Path) -> _Declaration | None:
    """Return the declared tool set, or ``None`` after reporting an unusable pin.

    The extras, Python requirement, and flake pin of one entry go into three
    separate tables keyed by tool name, so one tool's value can never land in
    another tool's slot. A pin that is not ``flake:<node>``, and one the flake
    lock cannot resolve, are each reported and stop the convergence.
    """
    if not isinstance(host_desired, Sequence):
        return _Declaration((), {}, {}, {})
    packages: list[str] = []
    extras: dict[str, str] = {}
    pythons: dict[str, str] = {}
    pins: dict[str, flake_pin.Pin] = {}
    for raw in cast("Sequence[JSON]", host_desired):
        entry = _object(raw)
        if entry is None:
            continue
        name = _field(entry, "name")
        packages.append(name)
        tool_extras = _field(entry, "extras")
        if tool_extras:
            extras[name] = f"[{tool_extras}]"
        python = _field(entry, "python")
        if python:
            pythons[name] = python
        pin = _field(entry, "pin")
        if not pin:
            continue
        matched = _FLAKE_PIN.match(pin)
        if matched is None:
            _emit(
                _PROBE_COMMAND,
                f"unsupported pin '{pin}' for tool '{name}'; expected 'flake:<node>'",
                Level.ERROR,
            )
            return None
        node = matched.group(1)
        resolved = flake_pin.resolve(node, flake_lock_path)
        if isinstance(resolved, Err):
            _emit(
                _PROBE_COMMAND,
                _pin_failure(resolved.error, name, flake_lock_path),
                Level.ERROR,
            )
            return None
        pins[name] = resolved.value
    return _Declaration(tuple(packages), extras, pythons, pins)


def _pin_failure(
    failure: flake_pin.PinFailure, tool: str, flake_lock_path: Path
) -> str:
    """Return the report for a ``flake:`` pin the flake lock cannot resolve.

    The three reasons keep the original's three texts, each naming the node and
    the tool so the registry entry at fault is obvious.
    """
    node = failure.node
    if failure.reason == "missing-lockfile":
        return (
            f"tool '{tool}' is pinned to flake node '{node}' but "
            f"'{flake_lock_path}' is missing"
        )
    if failure.reason == "missing-node":
        return (
            f"flake.lock has no locked rev for node '{node}' (pinned by tool '{tool}')"
        )
    return (
        f"flake node '{node}' is not a github input; cannot derive an install "
        f"source for tool '{tool}'"
    )


def _prime_session(uv_bin_dir: str) -> None:
    """Append ``uv_bin_dir`` to this session's ``PATH`` once, unless it is there.

    WHY: the session ``PATH`` is this module's only Windows-only side effect -- no
    file is written here -- so it stays in one function. Tool binaries installed
    during this apply run then resolve in later steps without a new terminal, and
    the presence test is the case-insensitive substring the original's ``-notlike``
    was. WHY appended: the original's comment says prepend, but its branch
    appends, and the position it chose is kept.
    """
    current = os.environ.get(_PATH, "")
    if uv_bin_dir.casefold() in current.casefold():
        return
    os.environ[_PATH] = f"{current}{os.pathsep}{uv_bin_dir}"


def _installed_tools(uv: str) -> tuple[tuple[str, str], ...]:
    """Return every tool ``uv tool list`` reports, with its version.

    Both streams contribute and the exit status is ignored, as the original's
    ``2>&1`` merge did. Only ``name vX.Y.Z`` lines are parsed, so a header and a
    separator cannot become an uninstall candidate, and the ``v`` the version
    carries is stripped.
    """
    completed = process.run((uv, "tool", "list"), check=False)
    installed: list[tuple[str, str]] = []
    for line in (completed.stdout + completed.stderr).splitlines():
        if _LISTED_TOOL.match(line) is None:
            continue
        parts = line.split()
        installed.append((parts[0], parts[1].removeprefix("v")))
    return tuple(installed)


def _tools_to_remove(
    installed: Sequence[tuple[str, str]], packages: Sequence[str]
) -> tuple[str, ...]:
    """Return the installed tools the declared set does not name, however they arrived."""
    declared = {package.casefold() for package in packages}
    return tuple(
        name for name, _version in installed if name.casefold() not in declared
    )


def _tools_to_install(
    declaration: _Declaration,
    installed: Sequence[tuple[str, str]],
    versions: Mapping[str, JSON],
) -> tuple[str, ...]:
    """Return the declared tools that are missing or off their version pin.

    A tool pinned to a version string is reinstalled only when the reported
    version differs, compared case-insensitively as PowerShell's ``-ne`` did. A
    tool pinned to an empty string, to a source and revision, or to nothing at
    all is left alone once installed, so the original's quirks survive.
    """
    reported = {name.casefold() for name, _version in installed}
    installs: list[str] = []
    for package in declaration.packages:
        if package.casefold() not in reported:
            installs.append(package)
            continue
        entry = _pin(declaration.pins, versions, package)
        if not isinstance(entry, str) or not entry:
            continue
        if _installed_version(installed, package) != entry.casefold():
            installs.append(package)
    return tuple(installs)


def _installed_version(
    installed: Sequence[tuple[str, str]], package: str
) -> str | None:
    """Return the version last reported for ``package``, matched case-insensitively.

    WHY: the original kept installed versions in a hashtable, whose keys ignore
    case, so a differently cased repeat of a name overwrote the version before it.
    """
    folded = package.casefold()
    versions = [version for name, version in installed if name.casefold() == folded]
    return versions[-1].casefold() if versions else None


def _install(
    uv: str,
    package: str,
    entry: PinEntry,
    declaration: _Declaration,
    installed: Sequence[tuple[str, str]],
) -> bool:
    """Install ``package`` the way its pin asks, returning whether the child succeeded.

    A version pin names the version and, when the entry declares one, the extras
    suffix. A flake pin installs from ``git+<source>@<rev>``, where the extras
    suffix is not applied, exactly as the original's second branch omitted it.
    ``--reinstall`` is added for a tool that is already installed.
    """
    python = _lookup(declaration.pythons, package)
    if isinstance(entry, str):
        named = f"{package}=={entry}" if entry else package
        extras = _lookup(declaration.extras, package)
        spec = f"{named}{extras}" if bool(extras) else named
    else:
        # WHY the empty default: the original read ``.source`` and ``.rev`` off
        # whatever the entry held, and a tool with no pin of either kind read
        # two ``$null``s, which interpolate as empty halves of this spec.
        pin = entry if isinstance(entry, flake_pin.Pin) else flake_pin.Pin("", "")
        spec = f"{package} @ git+{pin.source}@{pin.rev}"
    argv = [uv, "tool", "install"]
    if bool(python):
        argv.extend(("--python", python))
    if any(name.casefold() == package.casefold() for name, _v in installed):
        argv.append("--reinstall")
    argv.append(spec)
    if bool(python):
        _emit(_COMMAND, f"installing tool '{spec}' with Python {python}", None)
    else:
        _emit(_COMMAND, f"installing tool '{spec}'", None)
    completed = process.run(tuple(argv), check=False)
    if not completed.ok:
        _emit(
            _COMMAND,
            f"'uv tool install {spec}' failed (exit {completed.returncode})",
            Level.ERROR,
        )
        return False
    _emit(_COMMAND, f"'{spec}' installed successfully", None)
    return True


def _pin(
    pins: Mapping[str, flake_pin.Pin], versions: Mapping[str, JSON], package: str
) -> PinEntry:
    """Return the pin ``package`` carries, preferring its flake revision.

    A tool with no pin of either kind answers ``None``, which the install test
    reads as "already handled", exactly as the original's ``$null`` entry did.
    """
    entry = _lookup(pins, package)
    if entry is not None:
        return entry
    return _lookup(versions, package)


def _lookup[T](mapping: Mapping[str, T], key: str) -> T | None:
    """Return the value ``mapping`` holds under ``key``, matched case-insensitively.

    WHY: the original read the lockfile and its own tables with PowerShell's
    member lookup and hashtable index, both of which ignore case, so a
    differently cased spelling finds the same entry.
    """
    if key in mapping:
        return mapping[key]
    folded = key.casefold()
    for name, value in mapping.items():
        if name.casefold() == folded:
            return value
    return None


def _field(entry: JSON, name: str) -> str:
    """Return the string field ``name`` of a JSON object, or an empty string."""
    registered = _object(entry)
    if registered is None:
        return ""
    value = _lookup(registered, name)
    return value if isinstance(value, str) else ""


def _object(value: JSON) -> dict[str, JSON] | None:
    """Return ``value`` as a JSON object, or ``None`` when it is another JSON shape."""
    return cast("dict[str, JSON]", value) if isinstance(value, dict) else None


def _emit(command: str, message: str, level: Level | None) -> None:
    """Write one console line for ``command`` at ``level``."""
    output.emit(
        command,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
