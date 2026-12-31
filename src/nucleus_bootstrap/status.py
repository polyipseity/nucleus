"""Dependency probes, minimum-version decisions, and bootstrap status lines.

A bootstrap dependency is probed for its executable and reported version, then
compared against its minimum pin: equal or greater is ready (a strictly newer
version adds one ``; newer than required <pin>`` note on the same line), a
missing or older version is installed once between its before and after lines,
and a post-install version below the pin is a hard error. Probe failures are
collected so a run reports every problem before its summary error.
"""

import re
import shutil
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import cast

from nucleus.core import process, stream
from nucleus_bootstrap import console, versions
from nucleus_bootstrap.console import BootstrapError
from nucleus_bootstrap.runner import Runner

"""Public API of this module."""
__all__ = (
    "MODULE_LISTING_COMMAND",
    "NIX_REBOOT_MESSAGE",
    "PROBE_TABLE",
    "Broken",
    "Dependency",
    "Emitter",
    "Found",
    "Missing",
    "ModuleInstall",
    "ProbeResult",
    "ProbeSpec",
    "Problems",
    "Verifier",
    "Which",
    "compare_versions",
    "converge",
    "dependency",
    "installed_line",
    "is_newer",
    "meets_minimum",
    "missing_line",
    "module_dependency",
    "older_line",
    "parse_module_listing",
    "parse_version",
    "probe",
    "probe_dependencies",
    "probe_lockfile_modules",
    "probe_module",
    "probe_modules",
    "probe_spec",
    "ready_line",
    "verify_installed",
)

"""The label every bootstrap probe line carries."""
_LABEL = "bootstrap"

"""A lookup that resolves a binary name to a path, or ``None`` when absent."""
type Which = Callable[[str], str | None]

"""A status-line consumer such as ``console.say`` or a test recorder."""
type Emitter = Callable[[str], None]

"""The PowerShell that lists every available module as ``name|version|location``."""
MODULE_LISTING_COMMAND = (
    "Get-Module -ListAvailable | ForEach-Object { "
    '"$($_.Name)|$($_.Version)|$($_.ModuleBase)" }'
)

"""The after line for a Nix installation that needs a macOS reboot before ``/nix`` exists.

WHY the existing wording: the macOS manual is where the operator resumes, and
the installer cannot report a usable path until the reboot materializes ``/nix``.
"""
NIX_REBOOT_MESSAGE = (
    "Reboot once to materialize /nix, then re-run bootstrap.sh. "
    "See src/nucleus_macos/host/MANUAL.md."
)

"""The first numeric dotted version in tool output, allowing one leading ``v``."""
_VERSION_PATTERN = re.compile(r"(?<![A-Za-z0-9.])v?([0-9]+(?:\.[0-9]+)+)")

"""A version string that is a run of dotted non-negative integers."""
_DOTTED_VERSION = re.compile(r"^[0-9]+(?:\.[0-9]+)+$")


@dataclass(frozen=True, slots=True)
class Dependency:
    """One bootstrap dependency and how to probe it on a host."""

    name: str
    binaries: tuple[str, ...]
    minimum: str | None
    scope: str | None = None
    version_argv: tuple[str, ...] = ("--version",)
    location: Path | None = None


@dataclass(frozen=True, slots=True)
class ProbeSpec:
    """How one tool is found on a host and which arguments print its version."""

    binaries: tuple[str, ...]
    version_argv: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Missing:
    """A dependency whose executable or module was not found."""

    dependency: Dependency


@dataclass(frozen=True, slots=True)
class Found:
    """A dependency found at ``path`` whose version command reported a version."""

    dependency: Dependency
    path: Path
    version: str


@dataclass(frozen=True, slots=True)
class Broken:
    """A found executable whose version command failed or reported no version."""

    dependency: Dependency
    path: Path | None
    output: str
    exit_status: int | None

    @property
    def message(self) -> str:
        """Return the hard-error line naming the tool and its version output."""
        output = _display_output(self.output)
        if self.exit_status is not None:
            return (
                f"{self.dependency.name} version command exited with status "
                f"{self.exit_status}: {output}"
            )
        return f"{self.dependency.name} version command reported no version: {output}"


@dataclass(frozen=True, slots=True)
class ModuleInstall:
    """One PowerShell module copy reported by a module listing."""

    name: str
    version: str
    location: Path


"""The result of probing one dependency."""
type ProbeResult = Missing | Found | Broken

"""A post-install probe that verifies one dependency at its installed path."""
type Verifier = Callable[[Dependency, Path], ProbeResult]


def _probe_binaries(tool: str, platform: str) -> tuple[str, ...]:
    """Return the binary names to resolve for ``tool`` on ``platform``.

    WHY 7-Zip differs: the POSIX Nixpkgs package installs ``7zz``, while the
    WinGet package installs ``7z.exe``. GnuPG's binary is ``gpg`` on both hosts.
    """
    if tool == "7zip":
        return ("7zz",) if platform == "posix" else ("7z",)
    if tool == "gnupg":
        return ("gpg",)
    return (tool,)


def _probe_version_argv(tool: str) -> tuple[str, ...]:
    """Return the arguments that print ``tool``'s version.

    WHY 7-Zip uses ``i``: the 7-Zip console rejects ``--version`` as an unknown
    switch, while its ``i`` command prints the version banner and exits zero.
    """
    if tool == "7zip":
        return ("i",)
    if tool == "packer":
        return ("version",)
    return ("--version",)


"""The probe table mapping each tool to its host binaries and version argv."""
PROBE_TABLE: Mapping[str, Mapping[str, ProbeSpec]] = MappingProxyType(
    {
        tool: MappingProxyType(
            {
                platform: ProbeSpec(
                    binaries=_probe_binaries(tool, platform),
                    version_argv=_probe_version_argv(tool),
                )
                for platform in ("posix", "windows")
            }
        )
        for tool in (
            "nix",
            "7zip",
            "gnupg",
            "sops",
            "ssh-to-age",
            "dsc",
            "bun",
            "packer",
            "treefmt",
            "pwsh",
            "actionlint",
            "check-jsonschema",
            "pinact",
            "shfmt",
            "taplo",
            "yamllint",
            "yq",
            "zizmor",
        )
    }
)


def _platform_key(platform: str | None) -> str:
    """Return the probe-table platform key for ``platform`` or the running host."""
    if platform is None:
        return "windows" if sys.platform == "win32" else "posix"
    if platform not in ("posix", "windows"):
        raise BootstrapError(f"unknown bootstrap platform '{platform}'")
    return platform


def probe_spec(tool: str, platform: str | None = None) -> ProbeSpec:
    """Return the probe specification for ``tool`` on ``platform``."""
    host = _platform_key(platform)
    try:
        platforms = PROBE_TABLE[tool]
    except KeyError as error:
        raise BootstrapError(f"no bootstrap probe entry for tool '{tool}'") from error
    return platforms[host]


def dependency(
    tool: str,
    minimum: str | None,
    *,
    platform: str | None = None,
    scope: str | None = None,
    location: Path | None = None,
) -> Dependency:
    """Return the dependency record for ``tool`` from the probe table."""
    spec = probe_spec(tool, platform)
    return Dependency(
        name=tool,
        binaries=spec.binaries,
        minimum=minimum,
        scope=scope,
        version_argv=spec.version_argv,
        location=location,
    )


def module_dependency(
    name: str, minimum: str, *, location: Path | None = None
) -> Dependency:
    """Return the dependency record for one PowerShell module pin."""
    return Dependency(
        name=name,
        binaries=(),
        minimum=minimum,
        scope=None,
        version_argv=(),
        location=location,
    )


def parse_version(output: str) -> str | None:
    """Return the first numeric dotted version in ``output``, without a leading ``v``."""
    match = _VERSION_PATTERN.search(output)
    if match is None:
        return None
    # WHY cast: re.Match.group is typed ``str | Any`` for a group index, while
    # the pattern has exactly one capturing group over a ``str`` input.
    return cast("str", match.group(1))


def _version_parts(version: str) -> tuple[int, ...]:
    """Return the integer parts of a dotted numeric version."""
    if _DOTTED_VERSION.fullmatch(version) is None:
        raise BootstrapError(f"cannot compare version '{version}'")
    return tuple(int(part) for part in version.split("."))


def compare_versions(installed: str, minimum: str) -> int:
    """Compare dotted versions numerically, padding missing trailing segments."""
    left = _version_parts(installed)
    right = _version_parts(minimum)
    width = max(len(left), len(right))
    padded_left = left + (0,) * (width - len(left))
    padded_right = right + (0,) * (width - len(right))
    if padded_left < padded_right:
        return -1
    if padded_left > padded_right:
        return 1
    return 0


def _required_minimum(dependency: Dependency) -> str | None:
    """Return the numeric minimum pin, or ``None`` for a latest/any pin."""
    minimum = dependency.minimum
    if minimum is None or minimum == "latest":
        return None
    return minimum


def _pin_label(dependency: Dependency) -> str:
    """Return the pin text a status line shows, ``latest`` for any-version pins."""
    minimum = _required_minimum(dependency)
    return "latest" if minimum is None else minimum


def meets_minimum(result: Found) -> bool:
    """Return whether ``result``'s version satisfies its dependency's minimum pin."""
    minimum = _required_minimum(result.dependency)
    if minimum is None:
        return True
    return compare_versions(result.version, minimum) >= 0


def is_newer(result: Found) -> bool:
    """Return whether ``result``'s version is strictly above a numeric minimum pin."""
    minimum = _required_minimum(result.dependency)
    if minimum is None:
        return False
    return compare_versions(result.version, minimum) > 0


def _newer_suffix(result: Found) -> str:
    """Return the same-line newer annotation, empty when not strictly newer."""
    minimum = _required_minimum(result.dependency)
    if minimum is None or compare_versions(result.version, minimum) <= 0:
        return ""
    return f"; newer than required {minimum}"


def ready_line(result: Found) -> str:
    """Return the one-line ready status for a present dependency."""
    return (
        f"{result.dependency.name} {result.version} ready at "
        f"{result.path}{_newer_suffix(result)}"
    )


def installed_line(result: Found) -> str:
    """Return the one-line installed status for a freshly installed dependency."""
    return (
        f"{result.dependency.name} {result.version} installed at "
        f"{result.path}{_newer_suffix(result)}"
    )


def missing_line(result: Missing) -> str:
    """Return the before line for a dependency that is not present."""
    return (
        f"{result.dependency.name} {_pin_label(result.dependency)} missing; installing"
    )


def older_line(result: Found) -> str:
    """Return the before line for a present dependency below its minimum pin."""
    return (
        f"{result.dependency.name} {result.version} at {result.path}; "
        f"older than required {_pin_label(result.dependency)}, installing"
    )


def _resolve(dependency: Dependency, which: Which) -> Path | None:
    """Return the explicit location when it exists, else the first PATH match."""
    location = dependency.location
    if location is not None and location.is_file():
        return location
    for binary in dependency.binaries:
        resolved = which(binary)
        if resolved is not None:
            return Path(resolved)
    return None


def _output_text(completed: process.Completed) -> str:
    """Return both captured streams joined in order, without blank parts."""
    parts = [
        part.strip() for part in (completed.stdout, completed.stderr) if part.strip()
    ]
    return "\n".join(parts)


def _display_output(output: str) -> str:
    """Return ``output`` collapsed to one readable line, or ``no output``."""
    collapsed = " ".join(output.split())
    return collapsed or "no output"


def _probe_executable(dependency: Dependency, path: Path, run: Runner) -> ProbeResult:
    """Run the version command at ``path`` through the bootstrap runner."""
    argv = (str(path), *dependency.version_argv)
    completed = run(
        argv,
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
        out=sys.stderr,
        err=sys.stderr,
    )
    if not completed.ok:
        return Broken(
            dependency=dependency,
            path=path,
            output=_output_text(completed),
            exit_status=completed.returncode,
        )
    version = parse_version(completed.stdout)
    if version is None:
        version = parse_version(completed.stderr)
    if version is None:
        return Broken(
            dependency=dependency,
            path=path,
            output=_output_text(completed),
            exit_status=None,
        )
    return Found(dependency=dependency, path=path, version=version)


def probe(
    dependency: Dependency,
    *,
    run: Runner,
    which: Which | None = None,
) -> ProbeResult:
    """Resolve ``dependency`` and read its reported version without raising.

    WHY ``which`` defaults here: a default bound at import time captures the
    real lookup, so a test that replaces the module's lookup would be ignored.
    """
    path = _resolve(dependency, shutil.which if which is None else which)
    if path is None:
        return Missing(dependency)
    return _probe_executable(dependency, path, run)


def probe_dependencies(
    dependencies: Sequence[Dependency],
    *,
    run: Runner,
    which: Which | None = None,
) -> tuple[ProbeResult, ...]:
    """Probe every dependency in order, returning all results including failures."""
    return tuple(probe(dependency, which=which, run=run) for dependency in dependencies)


def verify_installed(dependency: Dependency, path: Path, *, run: Runner) -> ProbeResult:
    """Verify the installed executable at ``path`` reports a version."""
    if not path.is_file():
        return Missing(dependency)
    return _probe_executable(dependency, path, run)


def _say(message: str) -> None:
    """Write one status line through the bootstrap console."""
    console.say(message)


def _write_error(message: str) -> None:
    """Write one error line through the bootstrap console without raising."""
    console.write_error(message)


def _console_error(message: str) -> None:
    """Write one error line through the bootstrap console and raise."""
    console.error(message)


def _verifier(run: Runner) -> Verifier:
    """Return a verifier that probes an installed path through ``run``."""

    def verify(dependency: Dependency, path: Path) -> ProbeResult:
        """Verify the installed executable at ``path`` through ``run``."""
        return verify_installed(dependency, path, run=run)

    return verify


def converge(
    dependency: Dependency,
    result: ProbeResult,
    install: Callable[[], Path],
    *,
    run: Runner,
    verify: Verifier | None = None,
    emit: Emitter = _say,
) -> None:
    """Converge one dependency, emitting its status lines around the installer.

    Present at or above the minimum emits one ready line and never calls
    ``install``. Missing or older emits one before line, calls ``install`` once,
    verifies the returned executable path, and emits one after line. Failures
    raise without a false after line; an installer's :class:`BootstrapError`
    keeps its child exit status.
    """
    verifier = _verifier(run) if verify is None else verify
    match result:
        case Broken():
            console.error(result.message)
        case Missing():
            emit(missing_line(result))
            _install_and_verify(dependency, install, verifier, emit)
        case Found():
            if meets_minimum(result):
                emit(ready_line(result))
                return
            emit(older_line(result))
            _install_and_verify(dependency, install, verifier, emit)


def _install_and_verify(
    dependency: Dependency,
    install: Callable[[], Path],
    verify: Verifier,
    emit: Emitter,
) -> None:
    """Install once, then emit the installed line only after verification passes."""
    path = install()
    after = verify(dependency, path)
    match after:
        case Missing():
            console.error(f"{dependency.name} missing at {path} after installation")
        case Broken():
            console.error(after.message)
        case Found():
            if not meets_minimum(after):
                console.error(
                    f"{dependency.name} {after.version} installed at "
                    f"{after.path}, older than required {_pin_label(dependency)}"
                )
            emit(installed_line(after))


def parse_module_listing(output: str) -> tuple[ModuleInstall, ...]:
    """Parse ``name|version|location`` rows into module installs.

    Raises:
        BootstrapError: When a row lacks a name, version, or location, or its
            version is not dotted numeric, so an unresolved probe fails hard.
    """
    installs: list[ModuleInstall] = []
    for number, raw in enumerate(output.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        name, first, rest = line.partition("|")
        version, second, location = rest.partition("|")
        name = name.strip()
        version = version.strip()
        location = location.strip()
        if not first or not second or not name or not version or not location:
            raise BootstrapError(
                f"could not parse PowerShell module listing line {number}: {line}"
            )
        if _DOTTED_VERSION.fullmatch(version) is None:
            raise BootstrapError(
                f"could not parse PowerShell module version for {name}: {line}"
            )
        installs.append(
            ModuleInstall(name=name, version=version, location=Path(location))
        )
    return tuple(installs)


def _module_result(
    name: str, minimum: str, installs: Sequence[ModuleInstall]
) -> ProbeResult:
    """Return the probe result for one pinned module from parsed listing rows."""
    matches = tuple(row for row in installs if row.name.casefold() == name.casefold())
    if not matches:
        return Missing(module_dependency(name, minimum))
    best = matches[0]
    for row in matches[1:]:
        if compare_versions(row.version, best.version) > 0:
            best = row
    dependency = module_dependency(name, minimum)
    return Found(dependency=dependency, path=best.location, version=best.version)


def probe_module(name: str, minimum: str, listing: str) -> ProbeResult:
    """Probe one PowerShell module pin against a module listing."""
    return _module_result(name, minimum, parse_module_listing(listing))


def probe_modules(
    pins: Sequence[tuple[str, str]], listing: str
) -> tuple[ProbeResult, ...]:
    """Probe every ``(module, minimum)`` pin against one module listing."""
    installs = parse_module_listing(listing)
    return tuple(_module_result(name, minimum, installs) for name, minimum in pins)


def probe_lockfile_modules(lockfile: Path, listing: str) -> tuple[ProbeResult, ...]:
    """Probe every lockfile-pinned PowerShell module against a module listing."""
    return probe_modules(versions.psgallery_minimums(lockfile), listing)


@dataclass(frozen=True, slots=True)
class Problems:
    """Collected preflight problems, emitted one error each plus one summary."""

    messages: tuple[str, ...] = ()

    def with_message(self, message: str) -> Problems:
        """Return a new record with ``message`` appended."""
        return Problems((*self.messages, message))

    def with_probe(self, result: Broken) -> Problems:
        """Return a new record with the broken probe's error appended."""
        return self.with_message(result.message)

    def with_results(self, results: Sequence[ProbeResult]) -> Problems:
        """Return a new record with every broken probe result appended in order."""
        problems = self
        for result in results:
            if isinstance(result, Broken):
                problems = problems.with_probe(result)
        return problems

    @property
    def count(self) -> int:
        """Return how many problems were collected."""
        return len(self.messages)

    @property
    def summary(self) -> str:
        """Return the closing error line naming the number of problems."""
        return f"bootstrap stopped after {len(self.messages)} problems"

    def report(
        self,
        *,
        write_error: Emitter = _write_error,
        error: Emitter = _console_error,
    ) -> None:
        """Emit one error line per problem, then one summary error."""
        for message in self.messages:
            write_error(message)
        if self.messages:
            error(self.summary)
