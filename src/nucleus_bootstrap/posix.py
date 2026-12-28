"""The POSIX bootstrap flow: Nix first, then the pinned dependencies.

The flow order: the macOS synthetic mount, the Nix installer when Nix is absent,
then one status line per dependency with an install only when it is missing or
older than its pin. Every child runs through :func:`nucleus.core.stream.run`,
never a shell string.
"""

import hashlib
import os
import re
import shutil
import sys
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path

from nucleus.core import cli as core_cli
from nucleus.core import nixconf, process, stream
from nucleus_bootstrap import console, handoff, runner, status, versions
from nucleus_bootstrap.console import BootstrapError
from nucleus_bootstrap.options import Options
from nucleus_bootstrap.runner import Runner
from nucleus_packages import pwsh_module
from nucleus_packages.spec import COMMAND_SPEC as PACKAGES_SPEC

"""Public API of this module."""
__all__ = (
    "ensure_macos_nix_mount",
    "install_nix",
    "load_environment",
    "merge_nix_config",
    "provision_pwsh_modules",
    "run",
    "run_nix",
    "selected_dependencies",
)

"""The Nix installer placeholder that skips checksum verification."""
_PLACEHOLDER_SHA256 = "REPLACE_WITH_NIX_INSTALLER_SHA256"

"""The Nix path the installer expects the flake registry to resolve."""
_NIX_PATH = "nixpkgs=flake:nixpkgs"

"""The version in a pinned Nix installer URL such as ``nix-2.34.6/install``."""
_NIX_URL_VERSION = re.compile(r"nix-([0-9]+(?:\.[0-9]+)+)/")

"""The environment variable through which the shim supplies a resolved ``sudo``."""
_PRIVILEGE_ENVIRONMENT = "NUCLEUS_PRIVILEGE_COMMAND"

"""The label every bootstrap child line carries."""
_LABEL = "bootstrap"


def run(
    root: Path,
    options: Options,
    pinned: versions.Versions,
) -> int:
    """Run the POSIX bootstrap flow and return its exit status."""
    report = runner.report(options.verbose)
    child = runner.runner(report)
    load_environment(pinned)
    ensure_macos_nix_mount(run=child)
    _add_profile_to_path()
    dependencies = selected_dependencies(pinned, options.with_check_deps)
    problems = status.Problems().with_results(
        status.probe_dependencies(dependencies, run=child)
    )
    problems.report()
    for dependency in dependencies:
        status.converge(
            dependency,
            status.probe(dependency, run=child),
            _installer(root, pinned, dependency, run=child),
            run=child,
        )
    if options.with_check_deps:
        provision_pwsh_modules(root, run=child)
    if options.apply_arguments is not None:
        return handoff.run(root, options.apply_arguments)
    console.say(
        "dependencies ready. Run 'uv run --locked scripts/apply.py' to configure this host."
    )
    return 0


def load_environment(pinned: versions.Versions) -> None:
    """Export every pin and name the installer pins.

    The pins reach the installer child through the environment, so a missing
    checksum or URL is a hard error before anything downloads.
    """
    os.environ.update(pinned.values)
    pinned.required("NUCLEUS_NIX_INSTALLER_SHA256")
    pinned.required("NUCLEUS_NIX_INSTALLER_URL")


def merge_nix_config() -> str:
    """Return ``NIX_CONFIG`` with automatic GC disabled."""
    return nixconf.nix_config(os.environ.get("NIX_CONFIG"))


def run_nix(
    arguments: Sequence[str], *, run: Runner, check: bool = True
) -> process.Completed:
    """Run ``nix`` with the quiet flags and the merged configuration."""
    argv: list[str] = ["nix", "--quiet"]
    argv.extend(("--option", "warn-dirty", "false"))
    argv.extend(arguments)
    environment = {
        **os.environ,
        "NIX_CONFIG": merge_nix_config(),
        "NIX_PATH": _NIX_PATH,
    }
    completed = run(
        argv,
        display=stream.Display.LIVE,
        label=_LABEL,
        env=environment,
        check=False,
    )
    if check and not completed.ok:
        raise BootstrapError("", completed.returncode, reported=True)
    return completed


def selected_dependencies(
    pinned: versions.Versions, with_check_deps: bool
) -> tuple[status.Dependency, ...]:
    """Return the dependencies to converge, in install order.

    Nix leads, then the platform file's provision keys, then the shared check
    keys when opted in. Entry-owned tools and Nix installer keys carry no
    package, duplicates keep their first position, and a pin scoped to another
    platform is skipped.
    """
    _platform_scope()
    dependencies: list[status.Dependency] = [_nix_dependency(pinned)]
    sections = ("provision", "check") if with_check_deps else ("provision",)
    names = {"nix"}
    for section in sections:
        for key in pinned.keys(section):
            if versions.is_nix_installer_key(key):
                continue
            tool = versions.tool_for_key(key)
            if versions.is_entry_owned_tool(tool) or tool in names:
                continue
            scope = versions.tool_scope(pinned, tool)
            if not _in_scope(scope):
                continue
            names.add(tool)
            dependencies.append(
                status.dependency(tool, pinned.tool_version(tool), scope=scope)
            )
    return tuple(dependencies)


def install_nix(pinned: versions.Versions, *, run: Runner) -> Path:
    """Run the pinned official installer and return the installed ``nix``.

    The digest is verified unless the file still carries its development
    placeholder. ``curl`` is the only downloader a stock machine is expected
    to have.
    """
    _require_command("curl")
    url = pinned.required("NUCLEUS_NIX_INSTALLER_URL")
    expected = pinned.required("NUCLEUS_NIX_INSTALLER_SHA256")
    with tempfile.TemporaryDirectory(prefix="nucleus-nix-installer-") as directory:
        installer = Path(directory) / "install"
        downloaded = run(
            ("curl", "-fsSL", url, "-o", str(installer)),
            display=stream.Display.LIVE,
            label=_LABEL,
            check=False,
        )
        if not downloaded.ok:
            console.error(f"failed to download the Nix installer from {url}")
        if expected == _PLACEHOLDER_SHA256:
            console.warn(
                "NUCLEUS_NIX_INSTALLER_SHA256 is not set; skipping installer "
                "checksum verification."
            )
        else:
            actual = hashlib.sha256(installer.read_bytes()).hexdigest()
            if not versions.same_digest(expected, actual):
                console.error(
                    f"Nix installer checksum mismatch (expected: {expected}, "
                    f"actual: {actual})"
                )
        installed = run(
            ("sh", str(installer), "--yes", "--no-daemon"),
            display=stream.Display.LIVE,
            label=_LABEL,
            check=False,
        )
        if not installed.ok:
            raise BootstrapError("", installed.returncode, reported=True)
    _activate_nix_profile()
    found = shutil.which("nix")
    if found is None:
        console.error("nix was installed but was not found on PATH")
    return Path(found)


def ensure_macos_nix_mount(*, run: Runner) -> None:
    """Declare ``/nix`` in ``/etc/synthetic.conf`` and stop until the reboot.

    macOS seals the root volume, so a top-level ``/nix`` cannot be created. It
    has to be declared and materialised by ``apfs.util`` at boot, which means a
    reboot before the install can continue.
    """
    if sys.platform != "darwin" or _nix_mount_present():
        return
    console.say("macOS requires /nix before Nix installation can proceed.")
    if not _synthetic_conf_declares_nix():
        privilege = _privilege_command("write /etc/synthetic.conf on macOS")
        console.say("Adding 'nix' to /etc/synthetic.conf (sudo may prompt).")
        completed = run(
            (privilege, "tee", "-a", "/etc/synthetic.conf"),
            display=stream.Display.LIVE,
            label=_LABEL,
            input="nix\n",
            shown_input="nix\n",
            check=False,
        )
        if not completed.ok:
            raise BootstrapError("", completed.returncode, reported=True)
    console.error(status.NIX_REBOOT_MESSAGE)


def provision_pwsh_modules(root: Path, *, run: Runner) -> None:
    """Converge every lockfile-pinned PowerShell module, one status line each.

    A pin is either a version string or a ``{version, hash}`` object; only the
    version is passed on, since ``Install-Module`` cannot verify a nupkg hash.
    The install is the ``install-pwsh-module`` verb of ``nucleus packages``,
    which Nix activation runs through the same module, so the two cannot
    converge a module differently.
    """
    pwsh = shutil.which("pwsh")
    if pwsh is None:
        console.error("pwsh is required to converge the pinned PowerShell modules")
    lockfile = root / "src" / "lockfiles" / "lockfile.json"
    results = status.probe_lockfile_modules(lockfile, _module_listing(pwsh, run))
    status.Problems().with_results(results).report()
    privilege: list[str] = []

    def privilege_command() -> str:
        """Resolve the privilege command once, and only when a module installs."""
        if not privilege:
            privilege.append(
                _privilege_command("install the pinned PowerShell modules")
            )
        return privilege[0]

    def verify(dependency: status.Dependency, _path: Path) -> status.ProbeResult:
        """Re-list the installed modules and report this module's version."""
        minimum = dependency.minimum if dependency.minimum is not None else "0"
        probed = status.probe_modules(
            ((dependency.name, minimum),), _module_listing(pwsh, run)
        )
        return probed[0]

    for result in results:
        dependency = result.dependency

        def install(
            module: status.Dependency = dependency,
        ) -> Path:
            """Install one pinned module and return its placeholder location."""
            code = pwsh_module.run(
                core_cli.parse(
                    PACKAGES_SPEC,
                    (
                        "install-pwsh-module",
                        pwsh,
                        module.name,
                        module.minimum or "0",
                        privilege_command(),
                    ),
                ),
                run=run,
            )
            if code != 0:
                raise BootstrapError("", code, reported=True)
            return Path()

        status.converge(dependency, result, install, run=run, verify=verify)


def _module_listing(pwsh: str, run: Runner) -> str:
    """Return the installed-module listing ``pwsh`` reports."""
    completed = run(
        (pwsh, "-NoProfile", "-Command", status.MODULE_LISTING_COMMAND),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
        out=sys.stderr,
        err=sys.stderr,
    )
    if not completed.ok:
        console.error(
            f"failed to list the PowerShell modules: pwsh exited with status "
            f"{completed.returncode}"
        )
    return completed.stdout


def _nix_dependency(pinned: versions.Versions) -> status.Dependency:
    """Return the Nix dependency, with its minimum read from the installer URL."""
    url = pinned.required("NUCLEUS_NIX_INSTALLER_URL")
    match = _NIX_URL_VERSION.search(url)
    if match is None:
        console.error(f"cannot read the Nix version from {url}")
    return status.dependency("nix", match.group(1))


def _installer(
    root: Path,
    pinned: versions.Versions,
    dependency: status.Dependency,
    *,
    run: Runner,
) -> Callable[[], Path]:
    """Return the install step for ``dependency``, which returns its binary path."""

    def install() -> Path:
        """Install one dependency and return the executable the pin resolves to."""
        if dependency.name == "nix":
            return install_nix(pinned, run=run)
        run_nix(
            ("profile", "add", f"{root}/src#bootstrap-{dependency.name}"),
            run=run,
        )
        for binary in dependency.binaries:
            found = shutil.which(binary)
            if found is not None:
                return Path(found)
        console.error(
            f"{dependency.name} was installed but none of its binaries "
            f"({', '.join(dependency.binaries)}) is on PATH"
        )

    return install


def _in_scope(scope: str | None) -> bool:
    """Return whether a pin ``scope`` applies to this host."""
    if scope is None:
        return True
    return scope in ("posix", _platform_scope())


def _platform_scope() -> str:
    """Return the pin scope this host declares, or abandon the run naming the host.

    WHY explicit: a ``darwin``-else-``linux`` ternary reads FreeBSD as Linux,
    and then verifies a dependency set this host does not have.
    """
    if sys.platform == "darwin":
        return "darwin"
    if sys.platform == "linux":
        return "linux"
    console.error(
        f"bootstrap has no dependency scope for platform '{sys.platform}'; "
        "only macOS and Linux are supported"
    )


def _privilege_command(purpose: str) -> str:
    """Return the privilege command the script layer resolved, or abandon the run.

    WHY here and not in this module: privilege escalation belongs to the
    user-facing script layer, so ``scripts/bootstrap.sh`` resolves ``sudo`` and
    exports it. This module only consumes the result, and a step that needs one
    and receives none is a hard error rather than an empty program name.
    """
    command = os.environ.get(_PRIVILEGE_ENVIRONMENT)
    if not bool(command):
        console.error(
            f"sudo is required to {purpose}, and no privilege command was supplied "
            f"in {_PRIVILEGE_ENVIRONMENT}; run scripts/bootstrap.sh, which resolves it"
        )
    return command


def _activate_nix_profile() -> None:
    """Prepend the installed profile's bin when its profile script exists."""
    home = Path.home()
    profile = home / ".nix-profile"
    if (profile / "etc" / "profile.d" / "nix.sh").is_file():
        _prepend_path(profile / "bin")
        return
    daemon = Path("/nix/var/nix/profiles/default")
    if (daemon / "etc" / "profile.d" / "nix-daemon.sh").is_file():
        _prepend_path(daemon / "bin")


def _add_profile_to_path() -> None:
    """Add ``$HOME/.nix-profile/bin`` when it is absent."""
    profile = Path.home() / ".nix-profile" / "bin"
    entry = str(profile)
    entries = os.environ.get("PATH", "").split(os.pathsep)
    if entry not in entries:
        os.environ["PATH"] = os.pathsep.join([entry, *entries])


def _prepend_path(directory: Path) -> None:
    """Put ``directory`` first on ``PATH`` without dropping the existing entries."""
    entry = str(directory)
    entries = os.environ.get("PATH", "").split(os.pathsep)
    if entry not in entries:
        os.environ["PATH"] = os.pathsep.join([entry, *entries])


def _require_command(name: str) -> None:
    """Abandon the run when ``name`` resolves from no directory on ``PATH``."""
    if shutil.which(name) is None:
        console.error(f"{name} is required but was not found in PATH")


def _nix_mount_present() -> bool:
    """Return whether ``/nix`` already exists."""
    return Path("/nix").exists()


def _synthetic_conf_declares_nix() -> bool:
    """Return whether ``/etc/synthetic.conf`` already carries the ``nix`` line."""
    path = Path("/etc/synthetic.conf")
    if not path.is_file():
        return False
    return any(line == "nix" for line in path.read_text(encoding="utf-8").splitlines())
