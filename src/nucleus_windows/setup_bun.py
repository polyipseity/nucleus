"""The declarative bun global package set, converged on Windows.

``Invoke-BunSetup`` becomes ``setup_bun`` here: remove every installed global
package the declared set does not name, install the declared packages that are
missing, whose binary is absent from ``~\\.bun\\bin``, or that sit at a version
other than their lockfile pin, and confirm each installed binary.

Only packages absent from WinGet, Scoop, and cargo-binstall are declared here,
following the repository preference hierarchy. ``bun`` must be on ``PATH``:
WinGet DSC installs it first, and the ``%USERPROFILE%\\.bun\\bin`` directory joins
the session ``PATH`` so binaries installed during this apply run resolve in later
steps. An install also needs a Python interpreter for node-gyp, but only when an
install is pending, so a converged host never depends on one.

A failed step reports on stderr and returns, leaving the steps behind it unrun.

Three of the original's quirks are kept because the declared data relies on them:
a package the lockfile does not pin is never installed, a package pinned to an
empty version is installed unnamed, and a package that is installed and pinned to
a source and revision is left alone.
"""

import os
import shutil
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, output, platform_registry, process
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level
from nucleus_windows.managed_paths import managed_bin_dir

"""Public API of this module."""
__all__ = ("setup_bun",)

"""The command label every convergence line carries."""
_COMMAND = "bun-setup"

"""The command label the guard lines carry, as the original spelled it."""
_PROBE_COMMAND = "Invoke-BunSetup"

"""The consolidated lockfile, relative to the repository root."""
_LOCKFILE = Path("src") / "lockfiles" / "lockfile.json"

"""The lockfile key holding the package pins."""
_LOCKFILE_KEY = "bun"

"""The desired package registry, relative to the repository root."""
_DESIRED_REGISTRY = Path("src") / "modules" / "packages" / "desired.json"

"""The desired registry key holding the package entries."""
_DESIRED_KEY = "bun"

"""The program name ``bun``, from which the spawnable file is derived."""
_BUN = "bun"

"""The program name ``python``, whose interpreter node-gyp builds native dependencies against."""
_PYTHON = "python"

"""The bun global package registry, relative to the user profile."""
_BUN_GLOBAL_REGISTRY = Path(".bun") / "install" / "global" / "package.json"

"""The suffixes an installed binary may carry; the bare name comes first."""
_BINARY_SUFFIXES = ("", ".exe", ".cmd")

"""The session variable holding the search path bun binaries resolve through."""
_PATH = "PATH"

"""The session variable pointing node-gyp at the interpreter it should build with."""
_NPM_CONFIG_PYTHON = "npm_config_python"

"""The install flag keeping global binaries in the managed bin directory."""
_LINKER = ("--linker", "hoisted")


@dataclass(frozen=True, slots=True)
class _Package:
    """One declared package and the binary installing it produces."""

    name: str
    """The package name ``bun install -g`` takes."""
    binary: str
    """The binary's name, the package's own unless the entry names another."""


def setup_bun(*, repo_root: Path | None = None) -> None:
    """Converge the declared bun global package set declaratively.

    ``repo_root`` locates ``src/lockfiles/lockfile.json`` and
    ``src/modules/packages/desired.json``; a blank one resolves the checkout this
    module ships in. The host key selects the desired list, so a registry without
    a list for this host stops before anything is installed.

    The removals run first, then the session is primed, then the installs. A
    missing registry, a malformed host list, a missing bun, a missing
    interpreter with an install pending, and a failed child each report on
    stderr and return.
    """
    root = _repository_root(repo_root)
    pins = _bun_pins(root)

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
            f"desired package registry has no bun list for host '{host}'",
            Level.ERROR,
        )
        return
    if not isinstance(host_desired, list):
        _emit(
            _PROBE_COMMAND,
            f"malformed desired package registry: bun list for host '{host}' "
            "is not a list",
            Level.ERROR,
        )
        return
    packages = _desired_packages(cast("list[JSON]", host_desired))

    bun_bin_dir = managed_bin_dir(_BUN, os.environ)
    bun = shutil.which(process.executable(_BUN))
    if not bool(bun):
        _emit(
            _PROBE_COMMAND,
            "bun not found on PATH; ensure Oven-sh.Bun was installed by WinGet DSC "
            "before calling this function",
            Level.ERROR,
        )
        return

    installed = _installed_packages()
    to_remove = _packages_to_remove(installed, packages)
    to_install = _packages_to_install(packages, installed, pins, bun_bin_dir)

    _prime_session(bun_bin_dir, installing=False)

    for package in to_remove:
        _emit(_COMMAND, f"removing {package}", None)
        completed = process.run((bun, "remove", "-g", package), check=False)
        if not completed.ok:
            _emit(
                _COMMAND,
                f"'bun remove -g {package}' failed (exit {completed.returncode})",
                Level.ERROR,
            )
            return
        _emit(_COMMAND, f"{package} removed", None)

    if not _prime_session(bun_bin_dir, installing=bool(to_install)):
        return

    for package in to_install:
        if not _install(bun, package, pins, bun_bin_dir):
            return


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


def _bun_pins(repo_root: Path) -> Mapping[str, JSON]:
    """Return the package pins under ``bun`` in the repository lockfile.

    An absent lockfile answers no pins, as the original's ``Test-Path`` guard
    did, and so does a lockfile without the section. A malformed lockfile raises,
    which is what ``ConvertFrom-Json`` did under the caller's error preference.
    """
    lockfile_path = repo_root / _LOCKFILE
    if not lockfile_path.is_file():
        return dict[str, JSON]()
    document = _object(jsonio.read(lockfile_path))
    if document is None:
        return dict[str, JSON]()
    section = _object(_lookup(document, _LOCKFILE_KEY))
    return section if section is not None else dict[str, JSON]()


def _host_desired(document: JSON, host: str) -> JSON:
    """Return the declared package entries for ``host``, or ``None`` when there are none.

    A registry that is not an object, one without the ``bun`` section, and one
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


def _desired_packages(entries: Sequence[JSON]) -> tuple[_Package, ...]:
    """Return the declared packages, each with the binary its entry names.

    The caller has already validated that ``entries`` is the host's JSON array.
    A ``binary`` field is what a scoped package installing its binary under
    another name needs: ``@anthropic-ai/sandbox-runtime`` installs ``srt``.
    Without one the binary is the last path component of the package name, so
    ``@scope/name`` becomes ``name``.
    """
    packages: list[_Package] = []
    for raw in entries:
        entry = _object(raw)
        if entry is None:
            continue
        name = _field(entry, "name")
        packages.append(
            _Package(name=name, binary=_field(entry, "binary") or _binary_name(name))
        )
    return tuple(packages)


def _binary_name(package: str) -> str:
    """Return the last path component of ``package``, its binary unless an entry names one."""
    return package.rsplit("/", maxsplit=1)[-1]


def _installed_packages() -> tuple[tuple[str, JSON], ...]:
    """Return every package bun's global registry reports, with its recorded version.

    An absent registry answers nothing, as the original's ``Test-Path`` guard
    did. A registry that cannot be parsed is reported as a warning and answers
    nothing too, which is safe: every declared package is then reinstalled.
    """
    registry_path = Path(_profile(os.environ)) / _BUN_GLOBAL_REGISTRY
    if not registry_path.is_file():
        return ()
    try:
        document = _object(jsonio.read(registry_path))
    except ValueError:
        _emit(
            _PROBE_COMMAND,
            f"could not parse '{registry_path}'; treating as empty installed set",
            Level.WARNING,
        )
        return ()
    dependencies = (
        None if document is None else _object(_lookup(document, "dependencies"))
    )
    if dependencies is None:
        return ()
    return tuple(dependencies.items())


def _profile(environ: Mapping[str, str]) -> str:
    """Return the invoking user's profile directory, which ``$HOME`` named.

    ``USERPROFILE`` names the same profile when a non-PowerShell process leaves
    ``HOME`` unset, as ``managed_bin_dir`` also reads it. The managed bun bin
    directory is resolved before this, so a profile the environment does not
    define has already failed by the time this is read.
    """
    return environ.get("HOME") or environ.get("USERPROFILE") or ""


def _packages_to_remove(
    installed: Sequence[tuple[str, JSON]], packages: Sequence[_Package]
) -> tuple[str, ...]:
    """Return the installed packages the declared set does not name, however they arrived."""
    declared = {package.name.casefold() for package in packages}
    return tuple(
        name for name, _version in installed if name.casefold() not in declared
    )


def _packages_to_install(
    packages: Sequence[_Package],
    installed: Sequence[tuple[str, JSON]],
    pins: Mapping[str, JSON],
    bun_bin_dir: str,
) -> tuple[_Package, ...]:
    """Return the declared packages that are missing, off their pin, or without a binary.

    A package already installed at its pin is left alone, and so is one pinned to
    a source and revision or to nothing at all: the original's ``$entry -is
    [string]`` test answered the same, so an unpinned package is never installed.
    """
    installs: list[_Package] = []
    for package in packages:
        version = _installed_version(installed, package.name)
        if version is None or not _binary_present(bun_bin_dir, package.binary):
            installs.append(package)
            continue
        pin = _lookup(pins, package.name)
        if not isinstance(pin, str) or not pin:
            continue
        # WHY casefolded: the version comparison was PowerShell's ``-ne``, which
        # ignores case, so a differently cased spelling is the same version.
        if not isinstance(version, str) or version.casefold() != pin.casefold():
            installs.append(package)
    return tuple(installs)


def _installed_version(installed: Sequence[tuple[str, JSON]], package: str) -> JSON:
    """Return the version last recorded for ``package``, matched case-insensitively.

    ``None`` answers both "absent" and "recorded as null", as the original's
    hashtable index did. WHY the last match: a hashtable's keys ignore case, so a
    repeated name overwrote the version seen before it.
    """
    folded = package.casefold()
    versions = [version for name, version in installed if name.casefold() == folded]
    return versions[-1] if versions else None


def _binary_present(bun_bin_dir: str, binary: str) -> bool:
    """Return whether ``binary`` exists in ``bun_bin_dir`` under any suffix bun uses."""
    return any(
        (Path(bun_bin_dir) / f"{binary}{suffix}").exists()
        for suffix in _BINARY_SUFFIXES
    )


def _prime_session(bun_bin_dir: str, *, installing: bool) -> bool:
    """Prime this session for the installs, returning whether they may run.

    The managed bun bin directory joins ``PATH`` once, unless it is already
    there, so binaries installed during this apply run resolve in later steps
    without a new terminal; the presence test is the case-insensitive substring
    the original's ``-notlike`` was. With an install pending, node-gyp is pointed
    at the Python interpreter on ``PATH``, which the elevated apply session may
    not see even though DSC installed it, and a missing interpreter is reported
    instead, since a native dependency could not then be rebuilt.

    WHY one function: this module's only Windows-only side effects are on the
    calling session's environment -- no file is written here -- so both
    mutations stay together, where a non-Windows caller can see them. It is
    called twice, once before the removals with no install pending to extend
    ``PATH``, and once after them to provision the interpreter.
    """
    current = os.environ.get(_PATH, "")
    if bun_bin_dir.casefold() not in current.casefold():
        os.environ[_PATH] = f"{current}{os.pathsep}{bun_bin_dir}"
    if not installing or bool(os.environ.get(_NPM_CONFIG_PYTHON)):
        return True
    python = shutil.which(process.executable(_PYTHON))
    if not bool(python):
        _emit(
            _COMMAND,
            "python.exe not found on PATH; node-gyp cannot rebuild native "
            "dependencies of the managed bun packages (install Python.Python.3.13 "
            "via DSC, then re-apply)",
            Level.ERROR,
        )
        return False
    os.environ[_NPM_CONFIG_PYTHON] = python
    _emit(_COMMAND, f"node-gyp Python: {python}", None)
    return True


def _install(
    bun: str, package: _Package, pins: Mapping[str, JSON], bun_bin_dir: str
) -> bool:
    """Install ``package`` the way its pin asks, returning whether it converged.

    A version pin installs from the npm registry, named with the version when the
    pin carries one. A source and revision pin installs straight from VCS as
    ``git+<source>#<rev>``. Either install names ``--linker hoisted``: the same
    ``~/.bunfig.toml`` is deployed on Windows by ``nucleus service sync user-configs`` and sets
    ``install.linker = "isolated"``, under which bun links a global package's
    binaries only into the global ``node_modules/.bin`` and leaves
    ``%USERPROFILE%\\.bun\\bin`` empty (oven-sh/bun#30450).

    The installed binary is confirmed afterwards, because an install that
    produced nothing under the expected name leaves later steps without it.
    """
    pin = _lookup(pins, package.name)
    if isinstance(pin, str):
        spec = f"{package.name}@{pin}" if pin else package.name
        _emit(_COMMAND, f"installing {spec}", None)
    else:
        # WHY the empty defaults: the original read ``.source`` and ``.rev`` off
        # whatever the entry held, and an entry of another shape read two
        # ``$null``s, which interpolate as empty parts of this spec.
        source = _field(pin, "source")
        rev = _field(pin, "rev")
        spec = f"git+{source}#{rev}"
        _emit(_COMMAND, f"installing {package.name} from {spec}", None)
    completed = process.run((bun, "install", "-g", *_LINKER, spec), check=False)
    if not completed.ok:
        _emit(
            _COMMAND,
            f"'bun install -g --linker hoisted {spec}' failed "
            f"(exit {completed.returncode})",
            Level.ERROR,
        )
        return False
    if not _binary_present(bun_bin_dir, package.binary):
        _emit(
            _COMMAND,
            f"{package.name} installed but binary '{package.binary}' not found in "
            f"'{bun_bin_dir}'",
            Level.ERROR,
        )
        return False
    _emit(_COMMAND, f"{package.name} installed successfully", None)
    return True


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
