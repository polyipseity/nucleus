"""The declarative pi extension set, converged on Windows.

``Invoke-PiSetup`` becomes ``setup_pi`` here: derive the installed extension set
from pi's own records -- the ``packages`` array of ``~\\.pi\\agent\\settings.json``
unioned with the dependencies of ``~\\.pi\\agent\\npm\\package.json`` -- then remove
every extension the declared set does not name and install the declared ones
that are missing or off their lockfile pin.

Versions come from the ``pi`` section of ``src/lockfiles/lockfile.json`` and the
desired list from ``src/modules/packages/desired.json`` under ``pi -> <host>``,
the same file ``install-pi-packages.sh`` consumes. An install spec is spelled
``npm:<name>@<version>`` because pi's source parser rejects a bare
``name@version``.

WHY the union: a directory listing is not a valid record of what pi manages,
since the npm tree also holds ``node_modules``.

Every failure is a hard error -- an unreadable registry or lockfile, an
unresolvable pi executable, and any failed install or removal report on stderr
and raise rather than pretending the machine converged.
"""

import os
import re
import shutil
import sys
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import NoReturn, cast

from nucleus.core import jsonio, output, platform_registry, process
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level
from nucleus_windows.managed_paths import managed_bin_dir

if sys.platform == "win32":
    import winreg

"""Public API of this module."""
__all__ = ("PiSetupError", "installed_bun_executable", "setup_pi")

"""The command label every convergence line carries, as the original spelled it."""
_COMMAND = "pi"

"""The command label the guard lines carry."""
_SETUP_COMMAND = "pi-setup"

"""The prefix every raised message carries, as the original's terminating error did."""
_ERROR_PREFIX = "Invoke-PiSetup"

"""The consolidated lockfile, relative to the repository root."""
_LOCKFILE = Path("src") / "lockfiles" / "lockfile.json"

"""The lockfile key holding the extension pins."""
_LOCKFILE_KEY = "pi"

"""The desired package registry, relative to the repository root."""
_DESIRED_REGISTRY = Path("src") / "modules" / "packages" / "desired.json"

"""The desired registry key holding the extension entries."""
_DESIRED_KEY = "pi"

"""The program name ``pi``, from which the spawnable file is derived."""
_PI = "pi"

"""The program name ``bun``, whose directory must reach the children's ``PATH``."""
_BUN = "bun"

"""The managed bin directory component the bun installs land in."""
_BUN_BIN_COMPONENT = "bun"

"""The files a resolved bun directory may hold, in the original's probe order."""
_BUN_FILES = ("bun.exe", "bun.cmd", "bun")

"""The per-agent state directory below the user profile."""
_AGENT_DIR = Path(".pi") / "agent"

"""pi's own record of its extension set, below the agent directory."""
_SETTINGS = "settings.json"

"""the npm install record, below the agent directory."""
_INSTALL_RECORD = Path("npm") / "package.json"

"""The spec prefix pi writes and strips, leaving the package name."""
_NPM_PREFIX = re.compile(r"^npm:")

"""A trailing version marker: an ``@`` not preceded by a path separator, to the end."""
_VERSION_SUFFIX = re.compile(r"@[^/@]*$")

"""A ``%VARIABLE%`` reference a persisted ``PATH`` entry may carry."""
_ENVIRONMENT_REFERENCE = re.compile(r"%([^%]+)%")

"""The registry subkey holding the persisted ``PATH`` values."""
_PERSISTED_PATH_KEY = "Environment"

"""The registry value name holding one persisted ``PATH``."""
_PATH_VALUE = "Path"

"""The session variable holding the search path the children resolve through."""
_PATH = "PATH"

"""The install flag keeping pi from prompting for approval of an extension."""
_NO_APPROVE = "--no-approve"


class PiSetupError(Exception):
    """A pi extension convergence step that cannot be completed."""


def setup_pi(*, repo_root: Path | None = None) -> None:
    """Converge the declared pi extension set declaratively.

    ``repo_root`` locates ``src/lockfiles/lockfile.json`` and
    ``src/modules/packages/desired.json``; a blank one resolves the checkout this
    module ships in, and ``NUCLEUS_REPO_ROOT`` wins over it, because an elevated
    apply stages a copy of this module while the registry stays in the live
    checkout. The host key selects the desired list, so a registry without a list
    for this host stops before anything is installed.

    The removals run first, then the installs, and a converged host is reported
    last. An unreadable record, an unresolvable bun or pi, a malformed host
    list, and a failed child each report on stderr and raise.
    """
    root = _repository_root(repo_root)
    lockfile_path = root / _LOCKFILE
    desired_path = root / _DESIRED_REGISTRY
    if not lockfile_path.is_file():
        _fail(
            _SETUP_COMMAND,
            f"lockfile not found at '{lockfile_path}'; "
            "cannot resolve pi extension versions",
        )
    if not desired_path.is_file():
        _fail(
            _SETUP_COMMAND,
            f"desired package registry not found at '{desired_path}'",
        )
    try:
        lockfile = jsonio.read(lockfile_path)
        registry = jsonio.read(desired_path)
    except (OSError, ValueError) as error:
        _fail(
            _SETUP_COMMAND,
            f"could not parse the lockfile or the desired-package registry: {error}",
        )

    pins = _pi_pins(lockfile)
    host = platform_registry.host_key(os.environ)
    host_desired = _host_desired(registry, host)
    if host_desired is None:
        _fail(
            _SETUP_COMMAND,
            f"desired package registry has no pi list for host '{host}'",
        )
    if not isinstance(host_desired, list):
        _fail(
            _SETUP_COMMAND,
            f"malformed desired package registry: pi list for host '{host}' "
            "is not a list",
        )
    packages = _desired_packages(cast("list[JSON]", host_desired))

    agent_dir = _profile() / _AGENT_DIR
    installed, versions = _installed_state(
        agent_dir / _SETTINGS, agent_dir / _INSTALL_RECORD
    )

    _require_bun()
    pi = shutil.which(process.executable(_PI))
    if not bool(pi):
        _fail(
            _SETUP_COMMAND,
            "pi not found on PATH; ensure Invoke-BunSetup installed "
            "@earendil-works/pi-coding-agent before this step",
        )

    to_remove = _packages_to_remove(installed, packages)
    to_install = _packages_to_install(packages, installed, versions, pins)

    for package in to_remove:
        _emit(_COMMAND, f"removing {package}", None)
        completed = process.run((pi, "remove", f"npm:{package}"), check=False)
        if not completed.ok:
            _fail(
                _COMMAND,
                f"'pi remove npm:{package}' failed (exit {completed.returncode})",
            )
        _emit(_COMMAND, f"{package} removed", None)

    for package in to_install:
        spec = _install_spec(package, pins)
        _emit(_COMMAND, f"installing {spec}", None)
        completed = process.run((pi, "install", spec, _NO_APPROVE), check=False)
        if not completed.ok:
            _fail(
                _COMMAND,
                f"'pi install {spec}' failed (exit {completed.returncode})",
            )
        _emit(_COMMAND, f"{package} installed successfully", None)

    if not to_remove and not to_install:
        _emit(_COMMAND, "all managed extensions already converged, skipping", None)


def _repository_root(repo_root: Path | None) -> Path:
    """Return the absolute repository root ``repo_root`` names, or the checkout's own.

    ``NUCLEUS_REPO_ROOT`` wins over ``repo_root`` and over this module's own
    location, as the original's environment root did. The original resolved
    ``$PSScriptRoot\\..\\..\\..\\..\\..``, five directories above
    ``src/platforms/Windows/modules/setup``; the same directory is two above
    ``src/nucleus_windows`` here. ``Resolve-Path`` normalized the result without
    following a symlink, which ``abspath`` reproduces.
    """
    from_environment = os.environ.get("NUCLEUS_REPO_ROOT", "")
    if from_environment.strip():
        return Path(os.path.abspath(from_environment))
    if repo_root is not None:
        return Path(os.path.abspath(repo_root))
    return Path(__file__).resolve().parents[2]


def _pi_pins(lockfile: JSON) -> Mapping[str, JSON]:
    """Return the extension pins under ``pi`` in the parsed repository lockfile."""
    document = _object(lockfile)
    if document is None:
        return dict[str, JSON]()
    section = _object(_lookup(document, _LOCKFILE_KEY))
    return section if section is not None else dict[str, JSON]()


def _host_desired(document: JSON, host: str) -> JSON:
    """Return the declared extension entries for ``host``, or ``None`` when there are none.

    A registry that is not an object, one without the ``pi`` section, and one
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


def _desired_packages(entries: Sequence[JSON]) -> tuple[str, ...]:
    """Return the declared extension names, in registry order.

    The caller has already validated that ``entries`` is the host's JSON array.
    """
    packages: list[str] = []
    for entry in entries:
        registered = _object(entry)
        if registered is None:
            continue
        packages.append(_field(registered, "name"))
    return tuple(packages)


def _installed_state(
    settings_path: Path, install_record_path: Path
) -> tuple[tuple[str, ...], Mapping[str, JSON]]:
    """Return the installed extension names and the versions npm recorded for them.

    A record that is absent contributes nothing, as the original's ``Test-Path``
    guards did, and a record that cannot be parsed is a hard error. Duplicates
    are collapsed so a package is neither installed nor removed twice, and a
    blank spec names no package at all.
    """
    names: list[str] = []
    versions: dict[str, JSON] = {}
    if settings_path.is_file():
        try:
            settings = jsonio.read(settings_path)
        except (OSError, ValueError) as error:
            _fail(
                _SETUP_COMMAND,
                f"could not parse the pi package registry '{settings_path}': {error}",
            )
        for spec in _specs(settings):
            if not isinstance(spec, str) or not spec.strip():
                continue
            names.append(_strip_version(spec))
    if install_record_path.is_file():
        try:
            record = jsonio.read(install_record_path)
        except (OSError, ValueError) as error:
            _fail(
                _SETUP_COMMAND,
                f"could not parse the pi install record '{install_record_path}': "
                f"{error}",
            )
        dependencies = _object(_lookup(_object(record) or {}, "dependencies"))
        if dependencies is not None:
            for name, version in dependencies.items():
                names.append(name)
                versions[name] = version
    return _unique(names), versions


def _specs(settings: JSON) -> tuple[JSON, ...]:
    """Return the ``packages`` entries of pi's settings document as a list."""
    value = _lookup(_object(settings) or {}, "packages")
    if isinstance(value, (list, tuple)):
        return tuple(cast("Iterable[JSON]", value))
    return () if value is None else (cast("JSON", value),)


def _strip_version(spec: str) -> str:
    """Return the package name a ``packages`` spec names.

    The leading ``npm:`` goes, then a trailing version marker: the second rule
    strips an ``@`` not preceded by a path separator, so a scoped name keeps its
    leading ``@`` while ``@scope/name@1.2.3`` becomes ``@scope/name``. A blank
    spec never reaches this, and a spec that is only a version marker answers
    empty, as the original's two substitutions did.
    """
    return _VERSION_SUFFIX.sub("", _NPM_PREFIX.sub("", spec))


def _unique(names: Iterable[str]) -> tuple[str, ...]:
    """Return ``names`` deduplicated and sorted the way ``Sort-Object -Unique`` did.

    WHY casefolded: PowerShell's sort and its duplicate collapse both ignore
    case, so two spellings of one name collapse into the first seen.
    """
    seen: dict[str, str] = {}
    for name in names:
        seen.setdefault(name.casefold(), name)
    return tuple(sorted(seen.values(), key=str.casefold))


def _packages_to_remove(
    installed: Iterable[str], packages: Iterable[str]
) -> tuple[str, ...]:
    """Return the installed extensions the declared set does not name."""
    declared = {package.casefold() for package in packages}
    return tuple(name for name in installed if name.casefold() not in declared)


def _packages_to_install(
    packages: Iterable[str],
    installed: Iterable[str],
    versions: Mapping[str, JSON],
    pins: Mapping[str, JSON],
) -> tuple[str, ...]:
    """Return the declared extensions that are missing or off their pin.

    A declared extension that is installed but unpinned is left alone, since the
    original tested its pin's truthiness before comparing versions, so a package
    the lockfile does not pin is never reinstalled.
    """
    present = {name.casefold() for name in installed}
    installs: list[str] = []
    for package in packages:
        if package.casefold() not in present:
            installs.append(package)
            continue
        pin = _lookup(pins, package)
        if not isinstance(pin, str) or not pin:
            continue
        version = _lookup(versions, package)
        # WHY casefolded: the version comparison was PowerShell's ``-ne``, which
        # ignores case, so a differently cased spelling is the same version.
        if not isinstance(version, str) or version.casefold() != pin.casefold():
            installs.append(package)
    return tuple(installs)


def _install_spec(package: str, pins: Mapping[str, JSON]) -> str:
    """Return the spec installing ``package`` at its pin, or unnamed without one."""
    pin = _lookup(pins, package)
    if isinstance(pin, str) and pin:
        return f"npm:{package}@{pin}"
    return f"npm:{package}"


def _require_bun() -> None:
    """Ensure bun resolves, then put its directory and the managed bin on ``PATH``.

    WHY: pi spawns the bare command ``bun`` for every ``npm:`` install
    (``npmCommand`` in ``src/users/default/pi/settings.json``), so bun's own
    directory must reach the children's ``PATH``; the managed bin directory only
    holds bun-installed binaries.
    """
    bun = shutil.which(process.executable(_BUN))
    if not bool(bun):
        # WHY the second probe: WinGet updates the persisted PATH after this
        # process started, so a freshly installed bun can be missing from the
        # process PATH while the executable is already on disk.
        installed = installed_bun_executable()
        if installed:
            _extend_path(str(Path(installed).parent))
            bun = shutil.which(process.executable(_BUN))
    if not bool(bun):
        _fail(
            _SETUP_COMMAND,
            "bun not found on PATH; ensure Oven-sh.Bun was installed before this step",
        )
    _extend_path(str(Path(bun).parent))
    _extend_path(managed_bin_dir(_BUN_BIN_COMPONENT, os.environ))


def _extend_path(directory: str) -> None:
    """Append ``directory`` to this session's ``PATH``, unless it is already there.

    The presence test is the case-insensitive substring test the original's
    ``-notlike`` performed.
    """
    current = os.environ.get(_PATH, "")
    if directory.casefold() not in current.casefold():
        os.environ[_PATH] = f"{current}{os.pathsep}{directory}"


def installed_bun_executable() -> str:
    """Return the bun executable the persisted ``PATH`` names, or an empty string.

    WHY one function with the registry read inside it: this is the module's only
    Windows-only side effect. The machine and user ``PATH`` values live in the
    registry, which a POSIX host has no equivalent of, so every non-Windows
    caller reads the process ``PATH`` alone and never touches a registry.
    """
    directories: list[str] = []
    if sys.platform == "win32":
        directories.extend(_persisted_path_entries())
        separator = ";"
    else:
        separator = os.pathsep
    directories.extend(os.environ.get(_PATH, "").split(separator))
    for directory in directories:
        if not directory.strip():
            continue
        expanded = _expand_environment_variables(directory)
        for name in _BUN_FILES:
            candidate = Path(expanded) / name
            if candidate.is_file():
                return str(candidate)
    return ""


def _persisted_path_entries() -> tuple[str, ...]:
    """Return the machine and user ``PATH`` entries Windows persisted, split apart."""
    entries: list[str] = []
    for hive in (
        winreg.HKEY_LOCAL_MACHINE,  # ty: ignore[possibly-missing-attribute]
        winreg.HKEY_CURRENT_USER,  # ty: ignore[possibly-missing-attribute]
    ):
        try:
            with winreg.OpenKey(hive, _PERSISTED_PATH_KEY) as key:  # ty: ignore[possibly-missing-attribute]
                value = winreg.QueryValueEx(key, _PATH_VALUE)[0]  # ty: ignore[possibly-missing-attribute]
        except OSError:
            continue
        if isinstance(value, str):
            entries.extend(value.split(";"))
    return tuple(entries)


def _expand_environment_variables(entry: str) -> str:
    """Return ``entry`` with every ``%VARIABLE%`` reference expanded.

    A persisted ``PATH`` entry may carry such a reference, which a literal path
    probe would read as a directory name. A variable the environment does not
    define stays as written, as ``ExpandEnvironmentVariables`` left it.
    """

    def replace(matched: re.Match[str]) -> str:
        """Return the variable's value, or the reference unchanged."""
        return os.environ.get(matched.group(1), matched.group(0))

    return _ENVIRONMENT_REFERENCE.sub(replace, entry)


def _profile() -> Path:
    """Return the invoking user's profile directory, which ``$HOME`` named.

    WHY: the original read ``$HOME``, which a non-PowerShell Windows process
    leaves unset, so ``USERPROFILE`` names the same profile there.
    """
    if sys.platform == "win32" and not bool(os.environ.get("HOME")):
        return Path(os.environ.get("USERPROFILE", ""))
    return Path(os.environ.get("HOME") or os.environ.get("USERPROFILE", ""))


def _lookup[T](mapping: Mapping[str, T], key: str) -> T | None:
    """Return the value ``mapping`` holds under ``key``, matched case-insensitively.

    WHY: the original read the lockfile, its settings, and its own hashtables with
    PowerShell's member lookup and index, both of which ignore case, so a
    differently cased spelling finds the same entry.
    """
    if key in mapping:
        return mapping[key]
    folded = key.casefold()
    for name, value in mapping.items():
        if name.casefold() == folded:
            return value
    return None


def _field(entry: Mapping[str, JSON], name: str) -> str:
    """Return the string field ``name`` of a JSON object, or an empty string."""
    value = _lookup(entry, name)
    return value if isinstance(value, str) else ""


def _object(value: JSON) -> dict[str, JSON] | None:
    """Return ``value`` as a JSON object, or ``None`` when it is another JSON shape."""
    return cast("dict[str, JSON]", value) if isinstance(value, dict) else None


def _fail(command: str, message: str) -> NoReturn:
    """Report ``message`` on stderr under ``command`` and raise the original's error."""
    _emit(command, message, Level.ERROR)
    raise PiSetupError(f"{_ERROR_PREFIX}: {message}")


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
