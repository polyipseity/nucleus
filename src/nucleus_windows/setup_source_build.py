"""Declarative source-built Windows packages, converged from their VCS pins.

``Invoke-SourceBuild`` becomes ``setup_source_build`` here: prune the install
root of every package the registry no longer names, then for each registry
package fetch its pinned revision into the cache, run its build system, and copy
the built binary into ``%USERPROFILE%\\source-builds\\<installDir>``.

Every line carries the original's ``Invoke-SourceBuild`` label, because the
PowerShell passed ``-CommandName`` on all of them. Three of its quirks are kept:
the registry resolves beside the PowerShell module directory rather than where
the registry file lives, the revision marker is compared case-insensitively as
``-eq`` compared it, and the version pattern is .NET's, whose named group
``(?<name>...)`` Python spells ``(?P<name>...)``.

A failed step reports on stderr and moves to the next package, as the original's
non-terminating ``Write-NucleusError`` did. A registry that is missing stops
before anything is pruned.

The registry is read from ``src/hosts/Windows/source-builds.json``, beside the
host configuration it describes. The PowerShell original resolved it beside the
module directory instead, where no registry has ever existed, so it always
reported the file missing and returned.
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

"""Public API of this module."""
__all__ = ("setup_source_build",)

"""The command label every line carries, as the original spelled it."""
_COMMAND = "Invoke-SourceBuild"

"""The package registry, which lives with the host it describes."""
_REGISTRY = Path("src") / "hosts" / "Windows" / "source-builds.json"

"""The consolidated lockfile, relative to the repository root."""
_LOCKFILE = Path("src") / "lockfiles" / "lockfile.json"

"""The lockfile key holding the VCS pins."""
_LOCKFILE_KEY = "source-builds"

"""The registry key holding the package entries."""
_PACKAGES = "packages"

"""The install root's name below the user profile."""
_INSTALL_ROOT = "source-builds"

"""The cache directory's name inside the install root, never pruned as a package."""
_CACHE = ".cache"

"""The marker file inside an install directory holding the installed revision."""
_MARKER = ".sourcebuild-rev"

"""The session variable the install directories join."""
_PATH = "PATH"

"""The path separator the original joined ``PATH`` entries with."""
_SEPARATOR = ";"

"""The one build system the registry declares."""
_ZIG_BUILD = "zig"

"""The interpreter of that build system, spawned from ``PATH`` as ``& zig`` was."""
_ZIG = "zig"

"""The revision control program, spawned from ``PATH`` as ``& git`` was."""
_GIT = "git"

"""The user profile variable the install root hangs off."""
_USERPROFILE = "USERPROFILE"

"""A .NET named group opening, whose Python spelling follows it."""
_DOTNET_GROUP = re.compile(r"\(\?<(?![=!])")


@dataclass(frozen=True, slots=True)
class _Package:
    """One registry package and how it is built and installed."""

    id: str
    """The package identifier, which is also its cache directory name."""
    install_dir: str
    """The directory name below the install root that holds the binary."""
    binary_name: str
    """The built binary's file name, in the build tree and on install."""
    binary_sub_dir: str
    """The directory below the build tree the binary lands in."""
    build_system: str
    """The build system that produces the binary."""
    check_args: tuple[str, ...]
    """The arguments the installed binary takes to print its version."""
    check_pattern: str
    """The pattern a usable version line matches."""
    dependencies: tuple[str, ...]
    """The build-time commands that must already be on ``PATH``."""


def setup_source_build(*, repo_root: Path | None = None) -> None:
    """Converge every declaratively source-built package on this Windows host.

    ``repo_root`` locates the registry and ``src/lockfiles/lockfile.json``; a
    blank one resolves the checkout this module ships in.

    Packages absent from the registry are pruned first, so the install root
    holds only declared packages. A package without a lockfile pin, without one
    of its build dependencies, or that already reports its pinned revision is
    skipped with a line. A package that fails to clone, check out, build, or
    produce a binary is reported and the next package still runs.
    """
    root = _repository_root(repo_root)
    install_root = Path(os.environ.get(_USERPROFILE, "")) / _INSTALL_ROOT
    cache_root = install_root / _CACHE
    registry_path = root / _REGISTRY

    if not registry_path.is_file():
        _emit(_COMMAND, f"registry not found at '{registry_path}'", Level.ERROR)
        return

    packages = _packages(jsonio.read(registry_path))
    pins = _source_build_pins(root / _LOCKFILE)
    _prune(install_root, packages)
    for package in packages:
        _converge(package, pins, install_root=install_root, cache_root=cache_root)

    _extend_session_path(install_root)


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


def _packages(document: JSON) -> tuple[_Package, ...]:
    """Return the registry's package entries, in their declared order.

    A registry that is not an object and one without a package array answer no
    packages, as the original's iteration over ``$registry.packages`` did. An
    entry that is not an object reads as a package with every field blank.
    """
    registry = _object(document)
    if registry is None:
        return ()
    entries = _lookup(registry, _PACKAGES)
    if not isinstance(entries, list):
        return ()
    return tuple(_package(entry) for entry in entries)


def _package(entry: JSON) -> _Package:
    """Return ``entry`` as a package, with a field of another shape read as blank."""
    return _Package(
        id=_field(entry, "id"),
        install_dir=_field(entry, "installDir"),
        binary_name=_field(entry, "binaryName"),
        binary_sub_dir=_field(entry, "binarySubDir"),
        build_system=_field(entry, "buildSystem"),
        check_args=_strings(_value(entry, "checkVersionArgs")),
        check_pattern=_field(entry, "checkVersionPattern"),
        dependencies=_strings(_value(entry, "dependencies")),
    )


def _source_build_pins(lockfile_path: Path) -> dict[str, JSON]:
    """Return the VCS pins under ``source-builds`` in the repository lockfile.

    An absent lockfile answers no pins, as the original's ``Test-Path`` guard
    did, and so does a lockfile whose section is absent or empty. A malformed
    lockfile raises, which is what ``ConvertFrom-Json`` did under the caller's
    error preference.
    """
    if not lockfile_path.is_file():
        return {}
    document = _object(jsonio.read(lockfile_path))
    if document is None:
        return {}
    section = _object(_lookup(document, _LOCKFILE_KEY))
    return section if section is not None else {}


def _prune(install_root: Path, packages: Sequence[_Package]) -> None:
    """Remove every install directory the registry does not name.

    The cache directory stays, and so does a directory matching a package name
    in any case, since the original's hashtable lookup ignored case.
    """
    if not install_root.exists():
        return
    wanted = {package.id.casefold() for package in packages}
    for entry in sorted(install_root.iterdir()):
        if not entry.is_dir() or entry.name.casefold() == _CACHE:
            continue
        if entry.name.casefold() in wanted:
            continue
        _emit(_COMMAND, f"pruning absent package '{entry.name}' at '{entry}'", None)
        shutil.rmtree(entry)


def _converge(
    package: _Package,
    pins: Mapping[str, JSON],
    *,
    install_root: Path,
    cache_root: Path,
) -> None:
    """Build and install ``package`` at the revision ``pins`` holds for it."""
    pin = _lookup(pins, package.id)
    if _falsy(pin):
        _emit(
            _COMMAND,
            f"no lockfile pin for '{package.id}'; skipping build "
            "(add to lockfile.json source-builds)",
            Level.WARNING,
        )
        return

    rev = _field(pin, "rev")
    source_url = _field(pin, "source")
    version = _field(pin, "version") or rev
    install_dir = install_root / package.install_dir
    binary_path = install_dir / package.binary_name

    missing = next((dep for dep in package.dependencies if not _on_path(dep)), None)
    if missing is not None:
        _emit(
            _COMMAND,
            f"missing build dependency '{missing}' for '{package.id}'; skipping. "
            f"Ensure {missing} is installed via Scoop before calling "
            "Invoke-SourceBuild.",
            Level.WARNING,
        )
        return

    if _already_installed(install_dir, binary_path, rev, package):
        _emit(
            _COMMAND,
            f"'{package.id}' v{version} already installed at '{install_dir}'",
            None,
        )
        return

    cache_dir = cache_root / package.id
    if not cache_dir.exists():
        _emit(_COMMAND, f"cloning {package.id} from {source_url}", None)
        cache_dir.mkdir(parents=True, exist_ok=True)
        completed = process.run(
            (_GIT, "clone", source_url, str(cache_dir)), check=False
        )
        if not completed.ok:
            _emit(_COMMAND, f"git clone failed for '{package.id}'", Level.ERROR)
            return

    process.run((_GIT, "fetch", "origin", "+refs/*:refs/*"), cwd=cache_dir, check=False)
    completed = process.run((_GIT, "checkout", rev), cwd=cache_dir, check=False)
    if not completed.ok:
        _emit(_COMMAND, f"git checkout {rev} failed for '{package.id}'", Level.ERROR)
        return

    _emit(
        _COMMAND,
        f"building {package.id} v{version} with {package.build_system}",
        None,
    )
    if package.build_system != _ZIG_BUILD:
        _emit(
            _COMMAND,
            f"unsupported build system '{package.build_system}' for '{package.id}'",
            Level.ERROR,
        )
        return
    completed = process.run((_ZIG, "build"), cwd=cache_dir, check=False)
    if not completed.ok:
        _emit(_COMMAND, f"zig build failed for '{package.id}'", Level.ERROR)
        return

    built = cache_dir / package.binary_sub_dir / package.binary_name
    if not built.exists():
        _emit(
            _COMMAND,
            f"built binary not found at '{built}' for '{package.id}'",
            Level.ERROR,
        )
        return

    install_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy(built, install_dir)
    (install_dir / _MARKER).write_text(f"{rev}\n", encoding="utf-8")
    _emit(_COMMAND, f"installed {package.id} v{version} to '{install_dir}'", None)


def _already_installed(
    install_dir: Path, binary_path: Path, rev: str, package: _Package
) -> bool:
    """Return whether ``install_dir`` holds ``rev`` and a binary that reports it.

    The marker is compared without case, as ``-eq`` compared it. A binary that
    cannot be spawned, or whose output does not match the registry pattern, is
    rebuilt, which is the original's caught failure and ``-match`` test.
    """
    marker = install_dir / _MARKER
    if not marker.exists():
        return False
    try:
        installed_rev = marker.read_text(encoding="utf-8").strip()
    except OSError:
        return False
    if installed_rev.casefold() != rev.casefold():
        return False
    if not binary_path.exists():
        return False
    try:
        completed = process.run((str(binary_path), *package.check_args), check=False)
    except OSError:
        return False
    return (
        _pattern(package.check_pattern).search(completed.stdout + completed.stderr)
        is not None
    )


def _pattern(source: str) -> re.Pattern[str]:
    """Return ``source`` as a case-insensitive pattern, as ``-match`` read it.

    WHY the rewrite: the registry's patterns are .NET's, so its named group
    ``(?<name>...)`` becomes Python's ``(?P<name>...)``; a lookbehind ``(?<=`` or
    ``(?<!`` reads the same in both and is left alone. A pattern neither dialect
    accepts raises, as the original's terminating parse error did.
    """
    return re.compile(_DOTNET_GROUP.sub("(?P<", source), re.IGNORECASE)


def _on_path(name: str) -> bool:
    """Return whether ``name`` resolves as a command, as ``Get-Command`` asked."""
    return shutil.which(process.executable(name)) is not None


def _extend_session_path(install_root: Path) -> None:
    """Append every installed package directory to this session's ``PATH``.

    The cache directory stays out, and a directory already named anywhere in
    ``PATH`` is not added again, as the original's ``-notlike`` test decided.
    """
    # WHY one function: mutating the apply session's PATH is the only Windows-only
    # side effect of this module -- the rest is files below %USERPROFILE% -- so it
    # stays where a non-Windows caller can see it.
    if not install_root.exists():
        return
    current = os.environ.get(_PATH, "")
    for entry in sorted(install_root.iterdir()):
        if not entry.is_dir() or entry.name.casefold() == _CACHE:
            continue
        text = str(entry)
        if text.casefold() in current.casefold():
            continue
        current = f"{current}{_SEPARATOR}{text}"
        os.environ[_PATH] = current


def _falsy(value: JSON) -> bool:
    """Return whether PowerShell's condition test read ``value`` as false.

    ``$null``, ``$false``, an empty string, and an empty collection are the shapes
    the original's ``-not`` rejected.
    """
    if isinstance(value, bool):
        return not value
    if isinstance(value, (str, Sequence, Mapping)):
        return len(value) == 0
    return value is None or value == 0


def _value(entry: JSON, name: str) -> JSON:
    """Return the field ``name`` of a JSON object ``entry``, or ``None``."""
    registered = _object(entry)
    return None if registered is None else _lookup(registered, name)


def _field(entry: JSON, name: str) -> str:
    """Return the string field ``name`` of a JSON object, or an empty string."""
    value = _value(entry, name)
    return value if isinstance(value, str) else ""


def _strings(value: JSON) -> tuple[str, ...]:
    """Return the string items of a JSON array, ignoring the rest."""
    if not isinstance(value, Sequence) or isinstance(value, str):
        return ()
    return tuple(
        item for item in cast("Sequence[JSON]", value) if isinstance(item, str)
    )


def _lookup[T](mapping: Mapping[str, T], key: str) -> T | None:
    """Return the value ``mapping`` holds under ``key``, matched case-insensitively.

    WHY: the original read both the lockfile and the registry with PowerShell's
    member lookup, which ignores case, so a differently cased spelling finds the
    same entry.
    """
    if key in mapping:
        return mapping[key]
    folded = key.casefold()
    for name, value in mapping.items():
        if name.casefold() == folded:
            return value
    return None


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
