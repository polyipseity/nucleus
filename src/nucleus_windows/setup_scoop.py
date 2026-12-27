"""The declarative Scoop package set, converged on Windows.

``setup_scoop`` registers the ``extras``,
``main``, and ``fonts`` buckets, stages the repository's custom manifests as the
``nucleus`` bucket, then reconciles ``%USERPROFILE%\\scoop\\apps`` against the
declared list, removing what is not declared and installing what is missing or
off its lockfile pin. Every managed package is held at its locked version last.

Runs after the ``ScoopInstall`` DSC bootstrap, because DSC runs in a child
process and its ``PATH`` additions never reach this session; the shims directory
is appended here so the ``scoop`` calls resolve. Only packages absent from
WinGet are declared here, following the repository preference hierarchy.

A failed step reports on stderr and returns, leaving the steps behind it unrun.
The declared data relies on two behaviors: a package the
lockfile does not pin is never reinstalled, and an installed package whose
version ``scoop list`` does not report counts as off its pin.
"""

import os
import re
import shutil
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, output, platform_registry, stream
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level
from nucleus_windows import managed_paths, scoop_shim

"""Public API of this module."""
__all__ = ("setup_scoop",)

"""The command label every convergence line carries."""
_COMMAND = "scoop"

"""The command label the guard lines carry."""
_PROBE_COMMAND = "Invoke-ScoopSetup"

"""The consolidated lockfile, relative to the repository root."""
_LOCKFILE = Path("src") / "lockfiles" / "lockfile.json"

"""The lockfile key holding the package pins."""
_LOCKFILE_KEY = "scoop"

"""The desired package registry, relative to the repository root."""
_DESIRED_REGISTRY = Path("src") / "nucleus_packages" / "desired.json"

"""The desired registry key holding the package entries."""
_DESIRED_KEY = "scoop"

"""The repository's custom bucket manifests, relative to the repository root."""
_MANIFESTS = Path("src") / "nucleus_packages" / "scoop-manifests"

"""The program name ``scoop``, whose shim the guard probes."""
_SCOOP = "scoop"

"""The shim file name ``scoop`` resolves through, inside the shims directory."""
_SCOOP_CMD = "scoop.cmd"

"""The installed-app directory name below the Scoop directory."""
_APPS_DIR = "apps"

"""The bucket directory name below the Scoop directory."""
_BUCKETS_DIR = "buckets"

"""The custom bucket name the repository manifests are staged as."""
_NUCLEUS_BUCKET = "nucleus"

"""The buckets registered without a URL, in registration order."""
_BASE_BUCKETS = ("extras", "main")

"""The bucket hosting the declared fonts, outside Scoop's known bucket list."""
_FONTS_BUCKET = "fonts"

"""The fonts bucket's git URL, which Scoop cannot infer from its name."""
_FONTS_BUCKET_URL = "https://github.com/KnotUntied/scoop-fonts.git"

"""The session variable the shims directory joins."""
_PATH = "PATH"

"""A ``scoop list`` line: the package name in quotes, then its version in parentheses."""
_INSTALLED_APP = re.compile(r"^'(.+)' \((\S+)\)")


@dataclass(frozen=True, slots=True)
class _Package:
    """One declared Scoop package and how it is installed."""

    name: str
    """The app name, which is also its directory name below ``apps``."""
    bucket: str
    """The bucket the manifest comes from, empty for the default bucket."""
    no_shim: bool
    """Whether the manifest produces no command, such as a per-user font."""


def setup_scoop(
    *,
    repo_root: Path | None = None,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Converge the declared Scoop package set declaratively.

    ``repo_root`` locates ``src/lockfiles/lockfile.json``,
    ``src/nucleus_packages/desired.json``, and ``src/nucleus_packages/scoop-manifests``; a
    blank one resolves the checkout this module ships in. The host key selects
    the desired list, so a registry without a list for this host stops before
    anything is installed.

    A missing registry, a missing ``scoop`` shim, and a failed child each report
    on stderr and return.
    """
    root = _repository_root(repo_root)
    pins = _scoop_pins(root)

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
            f"desired package registry has no scoop list for host '{host}'",
            Level.ERROR,
        )
        return
    packages = _desired_packages(host_desired)

    shims = managed_paths.scoop_shims_dir(os.environ)
    if not (Path(shims) / _SCOOP_CMD).exists():
        _emit(
            _PROBE_COMMAND,
            f"scoop not found at '{shims}\\{_SCOOP_CMD}'; ensure the ScoopInstall "
            "DSC bootstrap ran before calling this function",
            Level.ERROR,
        )
        return

    provisioned = _provision_user_scoop(Path(shims), root / _MANIFESTS)

    for bucket in _BASE_BUCKETS:
        if not _add_bucket(bucket, report=report, stage=stage):
            return
    if not _add_bucket(_FONTS_BUCKET, _FONTS_BUCKET_URL, report=report, stage=stage):
        return
    if provisioned is not None:
        _emit(_COMMAND, provisioned, None)

    installed = _installed_apps(Path(shims))
    versions = _installed_versions(report=report, stage=stage)
    to_remove = _apps_to_remove(installed, packages)
    to_install = _packages_to_install(packages, installed, versions, pins)

    for name in to_remove:
        _emit(_COMMAND, f"uninstalling removed package '{name}'", None)
        completed = stream.run(
            (_SCOOP, "uninstall", name),
            display=stream.Display.LIVE,
            label=_COMMAND,
            check=False,
            report=report,
            stage=stage,
        )
        if not completed.ok:
            _emit(
                _COMMAND,
                f"'scoop uninstall {name}' failed (exit {completed.returncode})",
                Level.ERROR,
            )
            return
        _emit(_COMMAND, f"'{name}' uninstalled", None)

    for package in to_install:
        spec = _install_spec(package, _pin(pins, package.name))
        _emit(_COMMAND, f"installing '{spec}'", None)
        completed = stream.run(
            (_SCOOP, "install", spec),
            display=stream.Display.LIVE,
            label=_COMMAND,
            check=False,
            report=report,
            stage=stage,
        )
        if not completed.ok:
            _emit(
                _COMMAND,
                f"'scoop install {spec}' failed (exit {completed.returncode})",
                Level.ERROR,
            )
            return
        if not package.no_shim and not scoop_shim.has_shim(Path(shims), package.name):
            _emit(
                _COMMAND,
                f"'{package.name}' installed but no shim found under '{shims}'",
                Level.ERROR,
            )
            return
        _emit(_COMMAND, f"'{package.name}' installed successfully", None)

    for package in packages:
        stream.run(
            (_SCOOP, "hold", package.name),
            display=stream.Display.LIVE,
            label=_COMMAND,
            check=False,
            report=report,
            stage=stage,
        )

    if not to_remove and not to_install:
        _emit(_COMMAND, "all managed packages already converged — skipping", None)


def _repository_root(repo_root: Path | None) -> Path:
    """Return the absolute repository root ``repo_root`` names, or the checkout's own.

    The checkout root sits two directories above ``src/nucleus_windows``.
    ``abspath`` normalizes ``repo_root`` without following a symlink.
    """
    if repo_root is not None:
        return Path(os.path.abspath(repo_root))
    return Path(__file__).resolve().parents[2]


def _scoop_pins(repo_root: Path) -> dict[str, JSON]:
    """Return the package pins under ``scoop`` in the repository lockfile.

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
    """Return the declared package entries for ``host``, or ``None`` when there are none.

    A registry that is not an object, one without the ``scoop`` section, and one
    whose section omits ``host`` all answer ``None``.
    """
    registry = _object(document)
    if registry is None:
        return None
    section = _object(_lookup(registry, _DESIRED_KEY))
    if section is None:
        return None
    return _lookup(section, host)


def _desired_packages(host_desired: JSON) -> tuple[_Package, ...]:
    """Return the declared packages, each with its bucket and shim expectation."""
    if not isinstance(host_desired, Sequence):
        return ()
    packages: list[_Package] = []
    for raw in cast("Sequence[JSON]", host_desired):
        entry = _object(raw)
        if entry is None:
            continue
        packages.append(
            _Package(
                name=_field(entry, "name"),
                bucket=_field(entry, "bucket"),
                no_shim=bool(_lookup(entry, "noShim")),
            )
        )
    return tuple(packages)


def _provision_user_scoop(shims: Path, manifests_source: Path) -> str | None:
    """Add the shims directory to ``PATH`` and stage the repository manifests.

    Returns the convergence line for the staged manifests, or ``None`` when the
    repository carries none; the caller emits it after the buckets are
    registered.

    WHY one function: these are this module's only Windows-only side effects.
    ``PATH`` gains the shims directory so every ``scoop`` child resolves, and the
    repository's custom manifests are copied into the user's own Scoop profile,
    because ``scoop install nucleus/<package>`` only resolves a bucket that
    exists below ``%USERPROFILE%``. Nothing else here writes to the host.
    """
    shims_text = str(shims)
    current = os.environ.get(_PATH, "")
    if shims_text.casefold() not in current.casefold():
        os.environ[_PATH] = f"{current}{os.pathsep}{shims_text}"

    manifests = _manifest_files(manifests_source)
    if not manifests:
        return None
    bucket_dir = shims.parent / _BUCKETS_DIR / _NUCLEUS_BUCKET
    bucket_dir.mkdir(parents=True, exist_ok=True)
    for manifest in manifests:
        shutil.copyfile(manifest, bucket_dir / manifest.name)
    return f"provisioned nucleus custom bucket with {len(manifests)} manifest(s)"


def _manifest_files(source: Path) -> tuple[Path, ...]:
    """Return the repository bucket manifests in ``source``, sorted by name.

    An absent manifest directory answers nothing.
    """
    if not source.is_dir():
        return ()
    return tuple(sorted(path for path in source.glob("*.json") if path.is_file()))


def _add_bucket(
    bucket: str,
    url: str | None = None,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> bool:
    """Register ``bucket`` unless it is listed already, returning whether it is.

    ``scoop bucket list`` exits non-zero while nothing is registered, so its
    status is ignored and the listing itself is the check. WHY the positive
    match: a negative test against a listing would pass on almost any output.
    """
    if re.search(
        rf"(?im)^{re.escape(bucket)}\b", _bucket_listing(report=report, stage=stage)
    ):
        return True
    _emit(_COMMAND, f"adding bucket '{bucket}'", None)
    argv = (
        (_SCOOP, "bucket", "add", bucket)
        if url is None
        else (_SCOOP, "bucket", "add", bucket, url)
    )
    completed = stream.run(
        argv,
        display=stream.Display.LIVE,
        label=_COMMAND,
        check=False,
        report=report,
        stage=stage,
    )
    if not completed.ok:
        _emit(
            _COMMAND,
            f"failed to add bucket '{bucket}' (exit {completed.returncode})",
            Level.ERROR,
        )
        return False
    return True


def _bucket_listing(
    *, report: stream.Report | None = None, stage: str = "rebuild"
) -> str:
    """Return ``scoop bucket list`` output, with both streams contributing."""
    completed = stream.run(
        (_SCOOP, "bucket", "list"),
        display=stream.Display.LIVE,
        label=_COMMAND,
        out=sys.stderr,
        err=sys.stderr,
        check=False,
        report=report,
        stage=stage,
    )
    return completed.stdout + completed.stderr


def _installed_apps(shims: Path) -> tuple[str, ...]:
    """Return the app directories beside ``shims``, sorted.

    The directory names below ``~\\scoop\\apps`` are the authoritative installed
    set, which is why an app Scoop lost track of is still pruned.
    """
    apps_dir = shims.parent / _APPS_DIR
    if not apps_dir.is_dir():
        return ()
    return tuple(sorted(path.name for path in apps_dir.iterdir() if path.is_dir()))


def _installed_versions(
    *, report: stream.Report | None = None, stage: str = "rebuild"
) -> dict[str, str]:
    """Return the version ``scoop list`` reports for each app, keyed casefolded.

    WHY casefolded keys: Windows names compare case-insensitively, so a
    differently cased repeat of a name overwrites the version before it.
    """
    completed = stream.run(
        (_SCOOP, "list"),
        display=stream.Display.LIVE,
        label=_COMMAND,
        out=sys.stderr,
        err=sys.stderr,
        check=False,
        report=report,
        stage=stage,
    )
    versions: dict[str, str] = {}
    for line in (completed.stdout + completed.stderr).splitlines():
        matched = _INSTALLED_APP.match(line)
        if matched is None:
            continue
        name, version = matched.groups()
        versions[name.casefold()] = version
    return versions


def _apps_to_remove(
    installed: Sequence[str], packages: Sequence[_Package]
) -> tuple[str, ...]:
    """Return the installed apps the declared set does not name, however they arrived."""
    declared = {package.name.casefold() for package in packages}
    return tuple(name for name in installed if name.casefold() not in declared)


def _packages_to_install(
    packages: Sequence[_Package],
    installed: Sequence[str],
    versions: Mapping[str, str],
    pins: Mapping[str, JSON],
) -> tuple[_Package, ...]:
    """Return the declared packages that are missing or off their pin.

    A package that is installed and pinned to a version string is reinstalled
    only when the reported version differs, compared case-insensitively. A
    package that is installed and unpinned is left alone, and one whose version
    ``scoop list`` does not report differs from any pin.
    """
    reported = {name.casefold() for name in installed}
    installs: list[_Package] = []
    for package in packages:
        if package.name.casefold() not in reported:
            installs.append(package)
            continue
        pin = _pin(pins, package.name)
        if not isinstance(pin, str) or not pin:
            continue
        reported_version = versions.get(package.name.casefold())
        if reported_version is None or reported_version.casefold() != pin.casefold():
            installs.append(package)
    return tuple(installs)


def _install_spec(package: _Package, pin: JSON) -> str:
    """Return the install target, naming the bucket and the pinned version when known."""
    version = pin if isinstance(pin, str) else ""
    named = f"{package.bucket}/{package.name}" if package.bucket else package.name
    return f"{named}@{version}" if version else named


def _pin(pins: Mapping[str, JSON], name: str) -> JSON:
    """Return the pin ``pins`` holds for ``name``, or ``None`` when it holds none."""
    return _lookup(pins, name)


def _lookup(mapping: Mapping[str, JSON], key: str) -> JSON:
    """Return the value ``mapping`` holds under ``key``, matched case-insensitively.

    WHY case-insensitive: the lockfile and desired registry keys match
    case-insensitively, so a differently cased spelling finds the same entry.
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
