"""The POSIX bootstrap flow: Nix first, then the pinned dependencies.

This is the port of ``scripts/bootstrap.sh``. The order is the script's order:
the macOS synthetic mount, the official Nix installer when Nix is absent, the
two profile additions, the PATH verification, the PowerShell modules, and the
optional ``--apply`` handoff. Every child runs through
:func:`nucleus.core.process.run`, never a shell string.
"""

import hashlib
import os
import shutil
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

from nucleus.core import process
from nucleus_bootstrap import console, versions
from nucleus_bootstrap.console import BootstrapError
from nucleus_bootstrap.options import Options

"""Public API of this module."""
__all__ = (
    "PROVISION_DEPS",
    "CHECK_DEPS",
    "ensure_macos_nix_mount",
    "install_nix_if_missing",
    "merge_nix_config",
    "provision_pwsh_modules",
    "run",
    "run_nix",
    "verify_deps",
)

"""The flake attribute that carries the PROVISION dependency set."""
PROVISION_DEPS = "bootstrap-deps"

"""The flake attribute that carries the CHECK-ONLY dependency set."""
CHECK_DEPS = "bootstrap-check-deps"

"""The Nix installer placeholder that skips checksum verification."""
_PLACEHOLDER_SHA256 = "REPLACE_WITH_NIX_INSTALLER_SHA256"

"""The base Nix configuration ``merge_nix_config`` appends ``min-free = 0`` to."""
_NIX_CONFIG_BASE = "experimental-features = nix-command flakes"

"""The line that disables Nix automatic GC; see ``merge_nix_config`` in ``lib.sh``."""
_NIX_CONFIG_MIN_FREE = "min-free = 0"

"""The Nix path the installer expects the flake registry to resolve."""
_NIX_PATH = "nixpkgs=flake:nixpkgs"

"""The tools whose binary name differs from the env-file name."""
_BINARY_NAMES = {"gnupg": "gpg", "libnotify": "notify-send"}


def run(
    root: Path,
    options: Options,
    pinned: versions.Versions,
) -> int:
    """Run the POSIX bootstrap flow and return its exit status."""
    load_environment(pinned)
    ensure_macos_nix_mount()
    install_nix_if_missing(pinned)
    _install_profile(
        root,
        PROVISION_DEPS,
        "Installing bootstrap-managed dependencies...",
        "Bootstrap dependencies already present, skipping installation.",
    )
    if options.with_check_deps:
        _install_profile(
            root,
            CHECK_DEPS,
            "Installing check-only bootstrap dependencies...",
            "Check-only bootstrap dependencies already present, skipping installation.",
        )
    verify_deps(root, pinned, options.with_check_deps)
    provision_pwsh_modules(root)
    if options.apply:
        _hand_off(root, options)
        return 0
    console.say("Bootstrap complete. Run 'nix run ./src#apply' to configure this host.")
    return 0


def load_environment(pinned: versions.Versions) -> None:
    """Export every pin, as the shell's ``set -a`` did, and name the installer pins.

    The pins reach the installer child through the environment, so a missing
    checksum or URL is a hard error before anything downloads.
    """
    os.environ.update(pinned.values)
    pinned.required("NUCLEUS_NIX_INSTALLER_SHA256")
    pinned.required("NUCLEUS_NIX_INSTALLER_URL")


def merge_nix_config(base: str = _NIX_CONFIG_BASE) -> str:
    """Return ``NIX_CONFIG`` with automatic GC disabled, as ``merge_nix_config`` does."""
    current = os.environ.get("NIX_CONFIG")
    if current:
        return f"{current}\n{base}\n{_NIX_CONFIG_MIN_FREE}"
    return f"{base}\n{_NIX_CONFIG_MIN_FREE}"


def run_nix(
    arguments: Sequence[str], *, forward: bool = True, check: bool = True
) -> process.Completed:
    """Run ``nix`` with the quiet flags and the merged configuration.

    ``forward`` writes the child's streams through, as the shell did when it
    left them inherited; a probe such as ``profile list`` turns it off so its
    output stays captured.
    """
    argv: list[str] = ["nix"]
    if os.environ.get("NUCLEUS_VERBOSE", "false") == "false":
        argv.append("--quiet")
    argv.extend(("--option", "warn-dirty", "false"))
    argv.extend(arguments)
    environment = {
        **os.environ,
        "NIX_CONFIG": merge_nix_config(),
        "NIX_PATH": _NIX_PATH,
    }
    completed = process.run(argv, env=environment, check=False)
    if forward:
        sys.stdout.write(completed.stdout)
        sys.stderr.write(completed.stderr)
    if check and not completed.ok:
        raise BootstrapError("", completed.returncode, reported=True)
    return completed


def ensure_macos_nix_mount() -> None:
    """Declare ``/nix`` in ``/etc/synthetic.conf`` and stop until the reboot.

    macOS seals the root volume, so a top-level ``/nix`` cannot be created. It
    has to be declared and materialised by ``apfs.util`` at boot, which means a
    reboot before the install can continue.
    """
    if sys.platform != "darwin" or _nix_mount_present():
        return
    console.say("macOS requires /nix before Nix installation can proceed.")
    if not _synthetic_conf_declares_nix():
        sudo = shutil.which("sudo")
        if sudo is None:
            console.error("sudo is required to write /etc/synthetic.conf on macOS")
        console.say("Adding 'nix' to /etc/synthetic.conf (sudo may prompt).")
        completed = process.run(
            (sudo, "tee", "-a", "/etc/synthetic.conf"),
            input="nix\n",
            check=False,
        )
        if not completed.ok:
            raise BootstrapError("", completed.returncode, reported=True)
    console.error(
        "Reboot once to materialize /nix, then re-run bootstrap.sh. "
        "See src/hosts/MacBook/MANUAL.md."
    )


def install_nix_if_missing(pinned: versions.Versions) -> None:
    """Run the pinned official installer when ``nix`` is absent.

    The digest is verified unless the file still carries its development
    placeholder. ``curl`` is the only downloader a stock machine is expected
    to have, matching the shell.
    """
    if shutil.which("nix") is not None:
        return
    _require_command("curl")
    url = pinned.required("NUCLEUS_NIX_INSTALLER_URL")
    expected = pinned.required("NUCLEUS_NIX_INSTALLER_SHA256")
    with tempfile.TemporaryDirectory(prefix="nucleus-nix-installer-") as directory:
        installer = Path(directory) / "install"
        downloaded = process.run(
            ("curl", "-fsSL", url, "-o", str(installer)), check=False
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
            if actual != expected:
                console.error(
                    f"Nix installer checksum mismatch (expected: {expected}, "
                    f"actual: {actual})"
                )
        installed = process.run(
            ("sh", str(installer), "--yes", "--no-daemon"), check=False
        )
        if not installed.ok:
            raise BootstrapError("", installed.returncode, reported=True)
    _activate_nix_profile()
    _require_command("nix")


def verify_deps(root: Path, pinned: versions.Versions, with_check_deps: bool) -> None:
    """Prove every declared binary for the selected sections resolves on ``PATH``."""
    platform = "darwin" if sys.platform == "darwin" else "linux"
    section = "posixCheck" if with_check_deps else None
    _add_profile_to_path()
    missing: list[str] = []
    for name in ("posixProvision", section):
        if name is None:
            continue
        for key in pinned.keys(name):
            if key.startswith("NUCLEUS_NIX_INSTALLER_"):
                continue
            tool = versions.tool_for_key(key)
            scope = versions.tool_scope(pinned, tool)
            if scope is not None and scope != platform:
                continue
            binary = _BINARY_NAMES.get(tool, tool)
            if binary in missing:
                continue
            if shutil.which(binary) is None:
                missing.append(binary)
    if missing:
        console.error(
            "bootstrap dependencies missing from PATH after profile add:"
            + "".join(f" {name}" for name in missing)
        )
    console.say(f"Bootstrap dependency binaries verified from {pinned.path}.")


def provision_pwsh_modules(root: Path) -> None:
    """Install the lockfile-pinned PowerShell modules when ``pwsh`` exists.

    Reads the ``psgallery`` section and installs each module at its pinned
    version. A pin is either a version string or a ``{version, hash}`` object;
    only the version is passed on, since ``Install-Module`` cannot verify a
    nupkg hash. ``install-pwsh-module.sh`` is shared with Nix activation.
    """
    pwsh = shutil.which("pwsh")
    if pwsh is None:
        return
    lockfile = root / "src" / "lockfiles" / "lockfile.json"
    if not lockfile.is_file():
        return
    sudo = shutil.which("sudo") or ""
    command = _PWSh_MODULE_LIST.replace("__LOCKFILE__", _quote_pwsh(str(lockfile)))
    listed = process.run((pwsh, "-NoProfile", "-Command", command), check=False)
    if not listed.ok:
        return
    helper = root / "src" / "scripts" / "packages" / "install-pwsh-module.sh"
    for line in listed.stdout.splitlines():
        name, separator, version = line.partition("|")
        if not separator or not name:
            continue
        completed = process.run((str(helper), pwsh, name, version, sudo), check=False)
        if not completed.ok:
            raise BootstrapError("", completed.returncode, reported=True)


def _install_profile(root: Path, attribute: str, installing: str, present: str) -> None:
    """Add ``attribute`` to the profile, or say it is already present."""
    listed = run_nix(("profile", "list"), forward=False, check=False)
    if attribute in listed.stdout:
        console.say(present)
        return
    console.say(installing)
    run_nix(("profile", "add", f"{root}/src#{attribute}"))


def _hand_off(root: Path, options: Options) -> None:
    """Build the apply argv the script built and run the apply flow."""
    console.say("Running apply flow via src#apply...")
    arguments: list[str] = []
    if not options.ai_sync:
        arguments.append("--no-ai-sync")
    if options.replica_sync:
        arguments.append("--replica-sync")
    if options.target_user:
        arguments.extend(("--target-user", options.target_user))
    arguments.extend(options.passthrough)
    run_nix(("run", f"{root}/src#apply", "--", *arguments))


def _activate_nix_profile() -> None:
    """Prepend the installed profile's bin, as sourcing its profile script did."""
    home = Path.home()
    profile = home / ".nix-profile"
    if (profile / "etc" / "profile.d" / "nix.sh").is_file():
        _prepend_path(profile / "bin")
        return
    daemon = Path("/nix/var/nix/profiles/default")
    if (daemon / "etc" / "profile.d" / "nix-daemon.sh").is_file():
        _prepend_path(daemon / "bin")


def _add_profile_to_path() -> None:
    """Add ``$HOME/.nix-profile/bin`` when it is absent, as ``verify_bootstrap_deps`` did."""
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


def _quote_pwsh(value: str) -> str:
    """Quote ``value`` for a single-quoted PowerShell string."""
    return "'" + value.replace("'", "''") + "'"


"""The PowerShell that lists the lockfile's psgallery modules as ``name|version``."""
_PWSh_MODULE_LIST = """
$lf = Get-Content -Raw __LOCKFILE__ | ConvertFrom-Json
if ($lf.psgallery) {
  $lf.psgallery.PSObject.Properties | ForEach-Object {
    $v = $_.Value
    if ($v -isnot [string]) { $v = $v.version }
    Write-Output \"$($_.Name)|$v\"
  }
}
"""
