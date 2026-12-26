"""The declarative cargo-binstall package set, converged on Windows.

``setup_cargo_binstall`` uninstalls
every installed crate the declared set does not name, installs the declared
crates that are missing or sit at a version other than their pin, and confirms
each installed binary.

Only packages absent from both WinGet and Scoop are declared here, following the
repository preference hierarchy. ``cargo-binstall`` and ``cargo`` must be on
``PATH``: Scoop's main bucket and rustup provide them. A failed step reports on
stderr and returns, leaving the steps behind it unrun.

The declared data relies on two behaviors: an installed crate the lockfile does
not pin is left alone, and a crate pinned to an empty version is skipped however
it is installed.
"""

import os
import re
import shutil
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, output, platform_registry, process, stream
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level
from nucleus_windows.managed_paths import managed_bin_dir

"""Public API of this module."""
__all__ = ("setup_cargo_binstall",)

"""The command label every convergence line carries."""
_COMMAND = "cargo-binstall-setup"

"""The command label the guard lines carry."""
_PROBE_COMMAND = "Invoke-CargoBinstallSetup"

"""The consolidated lockfile, relative to the repository root."""
_LOCKFILE = Path("src") / "lockfiles" / "lockfile.json"

"""The lockfile key holding the crate pins."""
_LOCKFILE_KEY = "cargo-binstall"

"""The desired package registry, relative to the repository root."""
_DESIRED_REGISTRY = Path("src") / "nucleus_packages" / "desired.json"

"""The desired registry key holding the crate entries."""
_DESIRED_KEY = "cargo-binstall"

"""The program name ``cargo``, from which the spawnable file and the managed bin directory derive."""
_CARGO = "cargo"

"""The program name ``cargo-binstall``, from which the spawnable file is derived."""
_CARGO_BINSTALL = "cargo-binstall"

"""The program name ``sccache``, probed for the ``RUSTC_WRAPPER`` redirect."""
_SCCACHE = "sccache"

"""The suffix every installed Windows binary carries."""
_BINARY_SUFFIX = ".exe"

"""The session variable holding the search path cargo binaries resolve through."""
_PATH = "PATH"

"""The session variable pointing cargo at the compiler cache wrapper."""
_RUSTC_WRAPPER = "RUSTC_WRAPPER"

"""The argument that keeps ``cargo-binstall`` from prompting on a fresh crate."""
_NO_CONFIRM = "--no-confirm"

"""The version field of a ``cargo install --list`` line, with the trailing colon removed."""
_INSTALLED_CRATE = re.compile(r"^([a-zA-Z0-9_-]+) v(\S+)")


@dataclass(frozen=True, slots=True)
class _Package:
    """One declared crate and the binary installing it produces."""

    crate: str
    """The crate name, which ``cargo`` and ``cargo-binstall`` both take."""
    binary: str
    """The binary's name, the crate's own unless the entry names another."""


def setup_cargo_binstall(
    *,
    repo_root: Path | None = None,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Converge the declared cargo-binstall package set declaratively.

    ``repo_root`` locates ``src/lockfiles/lockfile.json`` and
    ``src/nucleus_packages/desired.json``; a blank one resolves the checkout this
    module ships in. The host key selects the desired list, so a registry without
    a list for this host stops before anything is installed.

    A missing registry, a malformed host list, a missing ``cargo-binstall``,
    and a failed child each report on stderr and return.
    """
    root = _repository_root(repo_root)
    pins = _cargo_binstall_pins(root)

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
            f"desired package registry has no cargo-binstall list for host '{host}'",
            Level.ERROR,
        )
        return
    if not isinstance(host_desired, list):
        _emit(
            _PROBE_COMMAND,
            f"malformed desired package registry: cargo-binstall list for host "
            f"'{host}' is not a list",
            Level.ERROR,
        )
        return
    packages = _desired_packages(cast("list[JSON]", host_desired))

    cargo_bin_dir = managed_bin_dir(_CARGO, os.environ)
    saved_wrapper = _prime_session(cargo_bin_dir)
    # WHY try/finally: the four failure paths below return early, and a run
    # that fails must not leave the caller's RUSTC_WRAPPER pointed at a wrapper
    # this process chose, since every early return would otherwise skip the
    # restore and leak the mutation into the session.
    try:
        if not bool(shutil.which(process.executable(_CARGO_BINSTALL))):
            _emit(
                _PROBE_COMMAND,
                "cargo-binstall not found on PATH; ensure Invoke-ScoopSetup has run "
                "and installed cargo-binstall from the Scoop main bucket",
                Level.ERROR,
            )
            return

        installed = _installed_crates(report=report, stage=stage)
        to_remove = _crates_to_remove(installed, packages)
        to_install = _packages_to_install(packages, installed, pins)

        for crate in to_remove:
            _emit(_COMMAND, f"uninstalling {crate}", None)
            completed = stream.run(
                (_CARGO, "uninstall", crate),
                display=stream.Display.LIVE,
                label=_COMMAND,
                check=False,
                report=report,
                stage=stage,
            )
            if not completed.ok:
                _emit(
                    _COMMAND,
                    f"'cargo uninstall {crate}' failed (exit {completed.returncode})",
                    Level.ERROR,
                )
                return
            _emit(_COMMAND, f"{crate} uninstalled", None)

        for package in to_install:
            if not _install(package, pins, report=report, stage=stage):
                return
            binary_path = Path(cargo_bin_dir) / f"{package.binary}{_BINARY_SUFFIX}"
            if not binary_path.exists():
                _emit(
                    _COMMAND,
                    f"{package.crate} installed but {package.binary}{_BINARY_SUFFIX} "
                    f"not found at '{binary_path}'",
                    Level.ERROR,
                )
                return
            _emit(_COMMAND, f"{package.crate} installed successfully", None)

        if not to_remove and not to_install:
            _emit(_COMMAND, "all managed packages already converged — skipping", None)

    finally:
        if saved_wrapper is None:
            os.environ.pop(_RUSTC_WRAPPER, None)
        else:
            os.environ[_RUSTC_WRAPPER] = saved_wrapper


def _repository_root(repo_root: Path | None) -> Path:
    """Return the absolute repository root ``repo_root`` names, or the checkout's own.

    The checkout root sits two directories above ``src/nucleus_windows``.
    ``abspath`` normalizes ``repo_root`` without following a symlink.
    """
    if repo_root is not None:
        return Path(os.path.abspath(repo_root))
    return Path(__file__).resolve().parents[2]


def _cargo_binstall_pins(repo_root: Path) -> dict[str, JSON]:
    """Return the crate pins under ``cargo-binstall`` in the repository lockfile.

    An absent lockfile answers no pins, and so does a lockfile without the
    section. A malformed lockfile raises.
    """
    lockfile_path = repo_root / _LOCKFILE
    if not lockfile_path.is_file():
        return {}
    document = _object(jsonio.read(lockfile_path))
    if document is None:
        return {}
    section = _object(_lookup(document, _LOCKFILE_KEY))
    return section if section is not None else {}


def _host_desired(document: JSON, host: str) -> JSON:
    """Return the declared crate entries for ``host``, or ``None`` when there are none.

    A registry that is not an object, one without the ``cargo-binstall`` section,
    and one whose section omits ``host`` all answer ``None``.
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
    A ``binary`` field is what a crate installing its binary under another name
    needs: ``nickel-lang-lsp`` installs ``nls.exe``. Without one the binary is
    named after the crate.
    """
    packages: list[_Package] = []
    for raw in entries:
        entry = _object(raw)
        if entry is None:
            continue
        crate = _field(entry, "name")
        packages.append(_Package(crate=crate, binary=_field(entry, "binary") or crate))
    return tuple(packages)


def _installed_crates(
    *, report: stream.Report | None = None, stage: str = "rebuild"
) -> tuple[tuple[str, str], ...]:
    """Return every crate ``cargo install --list`` reports, with its version.

    Both streams contribute and the exit status is ignored. A
    ``cargo install --list`` line reads ``name vX.Y.Z:``, so the trailing colon is
    stripped from the version.
    """
    completed = stream.run(
        (_CARGO, "install", "--list"),
        display=stream.Display.LIVE,
        label=_COMMAND,
        out=sys.stderr,
        err=sys.stderr,
        check=False,
        report=report,
        stage=stage,
    )
    installed: list[tuple[str, str]] = []
    for line in (completed.stdout + completed.stderr).splitlines():
        matched = _INSTALLED_CRATE.match(line)
        if matched is None:
            continue
        crate, version = matched.groups()
        installed.append((crate, version.replace(":", "")))
    return tuple(installed)


def _crates_to_remove(
    installed: Sequence[tuple[str, str]], packages: Sequence[_Package]
) -> tuple[str, ...]:
    """Return the installed crates the declared set does not name, however they arrived."""
    declared = {package.crate.casefold() for package in packages}
    return tuple(
        crate for crate, _version in installed if crate.casefold() not in declared
    )


def _packages_to_install(
    packages: Sequence[_Package],
    installed: Sequence[tuple[str, str]],
    pins: Mapping[str, JSON],
) -> tuple[_Package, ...]:
    """Return the declared packages that are missing or off their pin.

    A package that is installed and pinned to a version string is reinstalled
    only when the reported version differs. A package that is installed and
    pinned to a source and revision, or pinned to nothing at all, is left alone.
    """
    reported = {crate.casefold() for crate, _version in installed}
    installs: list[_Package] = []
    for package in packages:
        if package.crate.casefold() not in reported:
            installs.append(package)
            continue
        pin = _pin(pins, package.crate)
        if not isinstance(pin, str) or not pin:
            continue
        # WHY casefolded: the version comparison ignores case, so a differently
        # cased spelling is the same version.
        if _installed_version(installed, package.crate) != pin.casefold():
            installs.append(package)
    return tuple(installs)


def _installed_version(installed: Sequence[tuple[str, str]], crate: str) -> str | None:
    """Return the version last reported for ``crate``, matched case-insensitively.

    WHY case-insensitive: Windows crate names compare case-insensitively, so a
    repeated entry overwrites the version seen before it.
    """
    folded = crate.casefold()
    versions = [version for name, version in installed if name.casefold() == folded]
    return versions[-1].casefold() if versions else None


def _install(
    package: _Package,
    pins: Mapping[str, JSON],
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> bool:
    """Install ``package`` the way its pin asks, returning whether the child succeeded.

    A version pin installs through ``cargo-binstall``, named with the version
    when the pin carries one. A source and revision pin has no published release
    to fetch, so it builds with ``cargo install --git``.
    """
    pin = _pin(pins, package.crate)
    if isinstance(pin, str):
        spec = f"{package.crate}@{pin}" if pin else package.crate
        _emit(_COMMAND, f"installing {spec}", None)
        completed = stream.run(
            (_CARGO_BINSTALL, _NO_CONFIRM, spec),
            display=stream.Display.LIVE,
            label=_COMMAND,
            check=False,
            report=report,
            stage=stage,
        )
        if not completed.ok:
            _emit(
                _COMMAND,
                f"'{_CARGO_BINSTALL} {spec}' failed (exit {completed.returncode})",
                Level.ERROR,
            )
            return False
        return True
    source = _field(pin, "source")
    rev = _field(pin, "rev")
    _emit(_COMMAND, f"installing {package.crate} from {source} @ {rev}", None)
    completed = stream.run(
        (_CARGO, "install", "--git", source, "--rev", rev, package.crate),
        display=stream.Display.LIVE,
        label=_COMMAND,
        check=False,
        report=report,
        stage=stage,
    )
    if not completed.ok:
        _emit(
            _COMMAND,
            f"'cargo install --git {source} --rev {rev} {package.crate}' failed "
            f"(exit {completed.returncode})",
            Level.ERROR,
        )
        return False
    return True


def _prime_session(cargo_bin_dir: str) -> str | None:
    """Add the managed cargo bin directory to ``PATH`` and point ``RUSTC_WRAPPER`` at sccache.

    Returns the ``RUSTC_WRAPPER`` the session carried, so the caller can put it
    back. ``cargo uninstall`` resolves through the appended directory even when
    the calling session predates rustup's ``PATH`` initialization, and the
    compiler cache wrapper lets the ``cargo install`` fallback find sccache even
    when the session ``PATH`` is restricted.

    WHY: this module's only Windows-only side effect is on the calling session's
    environment -- no file is written here -- so both mutations stay in one
    function, where a non-Windows caller can see them together.
    """
    current = os.environ.get(_PATH, "")
    if cargo_bin_dir.casefold() not in current.casefold():
        os.environ[_PATH] = f"{current}{os.pathsep}{cargo_bin_dir}"
    saved = os.environ.get(_RUSTC_WRAPPER)
    sccache = shutil.which(process.executable(_SCCACHE))
    if bool(sccache):
        os.environ[_RUSTC_WRAPPER] = sccache
    return saved


def _pin(pins: Mapping[str, JSON], crate: str) -> JSON:
    """Return the pin ``pins`` holds for ``crate``, or ``None`` when it holds none.

    A crate the lockfile does not name answers ``None``, which the install test
    reads as "already handled".
    """
    return _lookup(pins, crate)


def _lookup(mapping: Mapping[str, JSON], key: str) -> JSON:
    """Return the value ``mapping`` holds under ``key``, matched case-insensitively.

    WHY case-insensitive: the lockfile and desired registry keys match
    case-insensitively, so ``Nickel-Lang-LSP`` finds the ``nickel-lang-lsp``
    entry.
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
