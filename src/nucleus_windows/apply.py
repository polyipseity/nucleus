"""The Windows apply: the ordered convergence one elevated session runs.

``src/hosts/Windows/apply.ps1`` owned this order in PowerShell and started a
fresh interpreter for every step. The sequence and each step's arguments are the
same here; the difference is that one interpreter runs the whole apply, so a
step's session mutation reaches the steps after it without a second process, and
about thirty fewer interpreters start per run.

What stays in the PowerShell file is the part only PowerShell can own on this
host: the refusal to run unelevated, the UAC re-launch, and recording
``NUCLEUS_REPO_ROOT`` at machine scope. Every step reaches the module that owns
it through :func:`nucleus_windows.service_entries.run`, so this module decides
only the order.
"""

import getpass
import os
import shutil
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from nucleus import Invocation
from nucleus.core import jsonio, output, process
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level
from nucleus_apply import history
from nucleus_windows import (
    executable,
    log_management,
    managed_paths,
    managed_services,
    service_entries,
    setup_pi,
    user_registry,
    wallpapers,
)
from nucleus_windows.secrets import decrypt as secrets_decrypt

"""Public API of this module."""
__all__ = ("main",)

"""The label every line this command writes carries."""
_COMMAND = "apply"

"""The host name the apply records and passes to the host-keyed steps."""
_HOST = "Windows"

"""The usage text ``--help`` prints."""
_USAGE = """Usage: apply.ps1 [options]

Options:
  -User <name>              configure this user; repeatable, defaults to the session user
  -ConfigFile <file>        apply this DSC file; repeatable, defaults to the host set
  -NoOptionalParity         skip the secrets, user-state, and system parity groups
  -NoSecretsParity          skip the per-user secret materialization
  -NoUserStateParity        skip the per-user home convergence
  -NoSystemParity           skip the machine-level remote-access and power steps
  -NoAISync                 skip the post-apply model sync
  -ReplicaSync              run the post-apply replica sync now
  -NoVMSync                 skip the post-apply VM config refresh
  -VMSetup                  provision the VMs fully in the post-apply
  -Action status            show the apply history instead of applying
  -Action health-check      report the health surface (not implemented on Windows)
  -Action audit-store       report the store surface (not implemented on Windows)
  -Help                     show this help
"""

"""The DSC files the host applies when no ``-ConfigFile`` is given, in order."""
_DEFAULT_CONFIG_FILES = (
    "system/env.dsc.yml",
    "system/scheduler.dsc.yml",
    "system/scheduler-user.dsc.yml",
    "system/developer-mode.dsc.yml",
    "system/firewall.dsc.yml",
    "system/taskbar.dsc.yml",
    "system/computer-name.dsc.yml",
    "system/long-paths.dsc.yml",
    "system/storage-sense.dsc.yml",
    "system/font-substitutes.dsc.yml",
    "system/remote-desktop.dsc.yml",
    "system/power-policy.dsc.yml",
    "system/hyperv.dsc.yml",
    "system/packages.dsc.yml",
)

"""The DSC files the lockfile pins before WinGet sees them."""
_LOCKED_CONFIG_FILES = (
    "system/computer-name.dsc.yml",
    "system/developer-mode.dsc.yml",
    "system/firewall.dsc.yml",
    "system/font-substitutes.dsc.yml",
    "system/long-paths.dsc.yml",
    "system/remote-desktop.dsc.yml",
    "system/scheduler-user.dsc.yml",
    "system/scheduler.dsc.yml",
    "system/storage-sense.dsc.yml",
    "system/taskbar.dsc.yml",
)

"""The DSC file whose WinGet package set the declared registry narrows."""
_PACKAGES_CONFIG = "system/packages.dsc.yml"

"""The directory below the configuration directory that holds pinned copies."""
_GENERATED = ".generated"

"""The suffixes a DSC file name carries before and after the pinned copy renames it."""
_DSC_SUFFIX = ".dsc.yml"

"""The suffix a pinned copy appends in place of the source suffix."""
_LOCKED_SUFFIX = ".locked.dsc.yml"

"""The WinGet package directory that carries SOPS."""
_SOPS_PACKAGE = "SecretsOPerationS.SOPS_*"

"""The WinGet package directory that carries prek."""
_PREK_PACKAGE = "j178.Prek_*"

"""The lockfile that pins every converted WinGet package."""
_LOCKFILE = Path("src") / "lockfiles" / "lockfile.json"

"""The service registry, which declares the camilladsp port and the log roots."""
_SERVICES_JSON = Path("src") / "modules" / "services.json"

"""The declared WinGet package set that the packages DSC file narrows to."""
_WINGET_PACKAGES = Path("system") / "winget-packages.json"

"""The SOPS configuration the host-age-key registration rewrites."""
_SOPS_YAML = ".sops.yaml"

"""The plugin checkout whose skills layer over the committed ones."""
_SUPERPOWERS_SKILLS = ("plugins", "superpowers", "skills")

"""The flags that take no value, as the option dataclass spells them."""
_SWITCHES = frozenset(
    {
        "--no-ai-sync",
        "--no-optional-parity",
        "--no-secrets-parity",
        "--no-system-parity",
        "--no-user-state-parity",
        "--no-vm-sync",
        "--replica-sync",
        "--vm-setup",
    }
)


class _ApplyError(RuntimeError):
    """A step failed, so the apply stops and reports it."""


@dataclass(frozen=True, slots=True)
class _Options:
    """Everything the command line selects."""

    users: tuple[str, ...] = ()
    """The users to configure; empty means the session user alone."""

    config_files: tuple[str, ...] = _DEFAULT_CONFIG_FILES
    """The DSC files to apply, in order."""

    no_optional_parity: bool = False
    """Whether to skip the secrets, user-state, and system groups together."""

    no_secrets_parity: bool = False
    """Whether to skip the per-user secret materialization."""

    no_user_state_parity: bool = False
    """Whether to skip the per-user home convergence."""

    no_system_parity: bool = False
    """Whether to skip the machine-level remote-access and power steps."""

    no_ai_sync: bool = False
    """Whether to skip the post-apply model sync."""

    replica_sync: bool = False
    """Whether to run the post-apply replica sync now."""

    no_vm_sync: bool = False
    """Whether to skip the post-apply VM config refresh."""

    vm_setup: bool = False
    """Whether to provision the VMs fully in the post-apply."""

    help: bool = False
    """Whether the caller asked for the usage text instead of a run."""

    @property
    def secrets(self) -> bool:
        """Whether the per-user secret materialization runs."""
        return not (self.no_secrets_parity or self.no_optional_parity)

    @property
    def user_state(self) -> bool:
        """Whether the per-user home convergence runs."""
        return not (self.no_user_state_parity or self.no_optional_parity)

    @property
    def system(self) -> bool:
        """Whether the machine-level remote-access and power steps run."""
        return not (self.no_system_parity or self.no_optional_parity)


@dataclass(frozen=True, slots=True)
class _User:
    """One managed user's record, as the registry document projects it."""

    name: str
    """The username every step is keyed by."""

    home: Path
    """That user's profile directory."""

    dsc_config_files: tuple[str, ...] = ()
    """The per-user DSC files the user's registry entry appends."""

    dev_repos: Mapping[str, JSON] = field(default_factory=dict)
    """The user's ``devRepos`` declaration, which decides the clone step."""


@dataclass(frozen=True, slots=True)
class _Paths:
    """The locations, executables, and identity the steps read."""

    repo_root: Path
    """The live checkout being applied."""

    config_dir: Path
    """The directory holding the host's DSC files."""

    secrets_dir: Path
    """The directory holding the encrypted secret files."""

    machine_ssh_key: Path
    """The machine's SSH host key, which proves the age recipient."""

    primary_ssh_key: Path
    """The primary user's personal SSH key, or an empty path when unset."""

    sops: str
    """The resolved ``sops.exe``."""

    gpg: str
    """The resolved ``gpg.exe``."""

    ssh_keygen: str
    """The resolved ``ssh-keygen.exe``."""

    prek: str
    """The resolved ``prek``, or an empty string when it is on no candidate."""


class _History:
    """The apply-history record the run appends, and the phase it is in."""

    def __init__(self, root: Path, user: str) -> None:
        """Hold the record's identity and start in the pre-flight phase."""
        self._root = root
        self._user = user
        self.phase = "preflight"

    def record_success(self) -> None:
        """Append one successful record, warning when it cannot be written."""
        try:
            history.record("success", "", self._root, _HOST, self._user)
        except (history.HistoryError, OSError) as error:
            _emit(f"failed to record apply success: {error}", Level.WARNING)

    def record_failure(self) -> None:
        """Append one failed record at the phase in flight, best effort.

        WHY nothing is reported: the run is already ending with the failure that
        matters, and a record that cannot be written must not replace it.
        """
        try:
            history.record("failure", self.phase, self._root, _HOST, self._user)
        except history.HistoryError, OSError:
            return


def main(invocation: Invocation) -> int:
    """Run the Windows apply and return its exit code."""
    options = _options(invocation.args)
    if options is None:
        return 2
    if options.help:
        sys.stdout.write(_USAGE)
        return 0
    try:
        _apply(options)
    except _ApplyError as error:
        _emit(str(error), Level.ERROR)
        return 1
    return 0


def _options(arguments: Sequence[str]) -> _Options | None:
    """Parse the command line, or answer ``None`` after reporting the mistake."""
    users: list[str] = []
    config_files: list[str] = []
    switches: set[str] = set()
    index = 0
    while index < len(arguments):
        token = arguments[index]
        match token:
            case "-h" | "--help":
                return _Options(help=True)
            case "--user" | "--config-file":
                if index + 1 >= len(arguments):
                    _emit(f"{token} requires a value", Level.ERROR)
                    return None
                index += 1
                if token == "--user":
                    users.append(arguments[index])
                else:
                    config_files.append(arguments[index])
            case _ if token in _SWITCHES:
                switches.add(token)
            case _:
                _emit(f"unsupported argument '{token}'", Level.ERROR)
                return None
        index += 1
    return _Options(
        users=tuple(users),
        config_files=tuple(config_files) or _DEFAULT_CONFIG_FILES,
        no_optional_parity="--no-optional-parity" in switches,
        no_secrets_parity="--no-secrets-parity" in switches,
        no_user_state_parity="--no-user-state-parity" in switches,
        no_system_parity="--no-system-parity" in switches,
        no_ai_sync="--no-ai-sync" in switches,
        replica_sync="--replica-sync" in switches,
        no_vm_sync="--no-vm-sync" in switches,
        vm_setup="--vm-setup" in switches,
    )


def _apply(options: _Options) -> None:
    """Run every phase in order, recording the outcome in the apply history."""
    root = log_management.repo_root()
    os.environ["NUCLEUS_REPO_ROOT"] = str(root)
    os.environ["NUCLEUS_HOST"] = _HOST
    document = user_registry.assemble(root)
    paths = _paths(root, document)
    record = _History(root, getpass.getuser())
    try:
        selected, config_files = _preflight(document, options)
        _identity(paths, options, selected)
        wallpaper = _wallpapers(paths, selected)
        record.phase = "rebuild"
        cleared = _dsc(paths, config_files, wallpaper)
        _toolchains(paths, options)
        _user_surfaces(paths, options, selected)
        _services(paths, options, selected, cleared)
        record.phase = "post-apply"
        _post_apply(paths, options)
    except BaseException:
        record.record_failure()
        raise
    record.record_success()


def _preflight(
    document: Mapping[str, JSON], options: _Options
) -> tuple[tuple[_User, ...], tuple[str, ...]]:
    """Validate the requested users and return them with the DSC files to apply."""
    records = _user_records(document)
    known = {record.name for record in records}
    for name in options.users:
        if name not in known:
            raise _ApplyError(
                f"user '{name}' not found in registry. Registered users: "
                f"{', '.join(sorted(known))}"
            )
    if not document.get("primaryUser"):
        raise _ApplyError("no primary user marked (isPrimary=true) in user registry")
    session = getpass.getuser()
    wanted = options.users or (session,)
    if session not in wanted:
        raise _ApplyError(
            f"current user '{session}' must be included in -Users ({', '.join(wanted)})"
        )
    selected = tuple(record for record in records if record.name in wanted)
    return selected, _config_files(records, wanted, options.config_files)


def _config_files(
    records: tuple[_User, ...],
    users: tuple[str, ...],
    requested: tuple[str, ...],
) -> tuple[str, ...]:
    """Return the DSC files to apply, with each selected user's files appended.

    A per-user entry stays a plain file name under ``user/``: a separator or a
    ``..`` would let a registry entry name a file outside the directory the host
    owns, so it is refused rather than normalised.
    """
    effective = list(requested)
    for record in records:
        if record.name not in users:
            continue
        for name in record.dsc_config_files:
            if not name.strip():
                continue
            if "\\" in name or "/" in name or ".." in name:
                raise _ApplyError(
                    f"user '{record.name}' dscConfigFiles entry '{name}' contains "
                    "path separators or '..'; entries must be plain filenames "
                    "relative to the user/ directory"
                )
            candidate = f"user/{name}"
            if candidate not in effective:
                effective.append(candidate)
    return tuple(effective)


def _identity(paths: _Paths, options: _Options, users: tuple[_User, ...]) -> None:
    """Prove the machine identity, create each hub, and materialize secrets."""
    if options.system:
        _service(
            "ssh-host-key",
            "--key-path",
            str(paths.machine_ssh_key),
            "--timeout-seconds",
            "10",
        )
        _register_host_key(paths)
    # The per-user ~/.nucleus hub and its junctions need the elevated context.
    for user in users:
        _service("misc", "--name", "hub", "--user-home", str(user.home))
    if options.secrets:
        for user in users:
            _sync_user_secret(paths, user)
    else:
        _service(
            "secrets",
            "--repo-root",
            str(paths.repo_root),
            "--name",
            "remove-managed",
            "--users",
            ",".join(user.name for user in users),
        )
    for user in users:
        secret_file = paths.secrets_dir / "users" / f"{user.name}.yml"
        if not secret_file.is_file():
            continue
        _service(
            "secrets",
            "--repo-root",
            str(paths.repo_root),
            "--name",
            "verify",
            "--gpg-exe",
            paths.gpg,
            "--ssh-keygen-exe",
            paths.ssh_keygen,
            "--host-key-path",
            str(paths.machine_ssh_key),
            "--user",
            user.name,
            "--secrets-dir",
            str(paths.secrets_dir),
        )


def _register_host_key(paths: _Paths) -> None:
    """Register the machine's SSH host key as a SOPS age recipient."""
    _service(
        "secrets",
        "--repo-root",
        str(paths.repo_root),
        "--name",
        "register-host-key",
        "--host-key-pub-path",
        f"{paths.machine_ssh_key}.pub",
        "--sops-exe",
        paths.sops,
        "--sops-yaml-path",
        str(paths.repo_root / _SOPS_YAML),
        "--secrets-dir",
        str(paths.secrets_dir),
    )


def _sync_user_secret(paths: _Paths, user: _User) -> None:
    """Materialize one user's secrets from their own SSH key, else the primary's."""
    own_key = user.home / ".ssh" / f"ssh_personal_{user.name}"
    fallback = own_key if own_key.is_file() else paths.primary_ssh_key
    arguments = [
        "--repo-root",
        str(paths.repo_root),
        "--name",
        "sync-user",
        "--gpg-exe",
        paths.gpg,
        "--host-key-path",
        str(paths.machine_ssh_key),
        "--sops-exe",
        paths.sops,
        "--user",
        user.name,
    ]
    if str(fallback).strip():
        arguments += ["--ssh-key-fallback-path", str(fallback)]
    _service("secrets", *arguments)


def _wallpapers(paths: _Paths, users: tuple[_User, ...]) -> str:
    """Deploy the decrypted wallpapers and return the one that is now active.

    The deployed path feeds the DSC wallpaper resource, so it is read from the
    module rather than parsed back out of a step's console output.
    """
    session = getpass.getuser()
    record = next((user for user in users if user.name == session), None)
    if record is None:
        raise _ApplyError(f"current user '{session}' has no registry record")
    try:
        deployed = wallpapers.sync_inventory(
            repo_root=paths.repo_root,
            users=(session,),
            decrypt=lambda blob: _plaintext(paths, blob),
        )
        wallpapers.remove_stale(
            record.home / "Pictures" / "wallpapers",
            repo_root=paths.repo_root,
            user=session,
        )
    except (
        wallpapers.WallpaperError,
        secrets_decrypt.DecryptError,
        ValueError,
    ) as error:
        raise _ApplyError(str(error)) from error
    return "" if deployed is None else str(deployed)


def _plaintext(paths: _Paths, blob: Path) -> bytes:
    """Decrypt one wallpaper blob with the identity chain this apply resolved."""
    document = service_entries.decrypted(
        blob,
        repo_root=paths.repo_root,
        gpg_exe=Path(paths.gpg),
        host_key_path=paths.machine_ssh_key,
        sops_exe=Path(paths.sops),
        primary_ssh_key_path=paths.primary_ssh_key or None,
    )
    rendered = document.get("data")
    if not isinstance(rendered, str):
        raise ValueError(f"decrypted {blob} carries no data")
    return rendered.encode("latin-1")


def _dsc(
    paths: _Paths, config_files: tuple[str, ...], wallpaper: str
) -> tuple[str, ...]:
    """Pin the DSC files from the lockfile, then apply them through WinGet.

    Returns the services whose enable gates the pinning pass cleared, which the
    repair after the services converge restores.
    """
    _locked_documents(paths)
    # The gates are cleared before DSC so the rebuild sees enabled targets; no
    # target starts here, and the repair after the services runs once.
    cleared = managed_services.enable_managed_service_set(
        paths.repo_root / _SERVICES_JSON, _HOST
    )
    for name in _remapped(config_files):
        _service(
            "winget-configuration",
            "--config-path",
            str(paths.config_dir / name),
            "--wallpaper-path",
            wallpaper,
            "--existing-wallpaper",
            "",
            "--temp-dir",
            tempfile.gettempdir(),
            "--fallback-wallpaper",
            "",
        )
    _resize_application_log()
    return cleared


def _locked_documents(paths: _Paths) -> None:
    """Write every lockfile-pinned copy of a DSC file WinGet will apply."""
    lockfile = str(paths.repo_root / _LOCKFILE)
    for name in _LOCKED_CONFIG_FILES:
        target = _locked_path(paths, name)
        target.parent.mkdir(parents=True, exist_ok=True)
        _service(
            "winget-dsc",
            "--config-path",
            str(paths.config_dir / name),
            "--lockfile-path",
            lockfile,
            "--output-path",
            str(target),
        )
    packages = _locked_path(paths, _PACKAGES_CONFIG)
    packages.parent.mkdir(parents=True, exist_ok=True)
    arguments = [
        "--config-path",
        str(paths.config_dir / _PACKAGES_CONFIG),
        "--lockfile-path",
        lockfile,
        "--output-path",
        str(packages),
    ]
    for name in _enabled_packages(paths):
        arguments += ["--enabled-packages", name]
    _service("winget-dsc", *arguments)


def _locked_path(paths: _Paths, config_file: str) -> Path:
    """Return where the pinned copy of ``config_file`` is written."""
    return paths.config_dir / _GENERATED / _pinned_name(config_file)


def _remapped(config_files: tuple[str, ...]) -> tuple[str, ...]:
    """Return the applied names, naming each pinned copy where one exists."""
    pinned = {
        name: f"{_GENERATED}/{_pinned_name(name)}" for name in _LOCKED_CONFIG_FILES
    }
    pinned[_PACKAGES_CONFIG] = f"{_GENERATED}/{_pinned_name(_PACKAGES_CONFIG)}"
    return tuple(pinned.get(name, name) for name in config_files)


def _pinned_name(config_file: str) -> str:
    """Return the pinned copy's file name."""
    return config_file.replace(_DSC_SUFFIX, _LOCKED_SUFFIX)


def _enabled_packages(paths: _Paths) -> tuple[str, ...]:
    """Return the WinGet package ids the declared set enables.

    An absent or unreadable declaration keeps every package, which is the
    degradation the PowerShell apply reported and continued from: a conversion
    without the declaration still converges, it just does not narrow.
    """
    declaration = paths.repo_root / _WINGET_PACKAGES
    if not declaration.is_file():
        _emit(
            f"winget-packages.json not found at {declaration}, emitting all packages",
            Level.WARNING,
        )
        return ()
    try:
        document = jsonio.read(declaration)
    except OSError, ValueError:
        _emit("winget-packages.json parse failed, emitting all packages", Level.WARNING)
        return ()
    packages = _member(document, "packages")
    if not isinstance(packages, list):
        _emit("winget-packages.json parse failed, emitting all packages", Level.WARNING)
        return ()
    enabled = tuple(
        dict.fromkeys(
            name
            for name in cast("list[JSON]", packages)
            if isinstance(name, str) and name
        )
    )
    _emit(
        f"loaded {len(enabled)} enabled WinGet packages from winget-packages.json",
        None,
    )
    return enabled


def _resize_application_log() -> None:
    """Raise the Application event log's maximum size to 200 MiB.

    WHY the failure is ignored: a log that already carries the size exits
    non-zero, and the size is a ceiling rather than a state to converge.
    """
    process.run(("wevtutil", "sl", "Application", "/ms:209715200"), check=False)


def _toolchains(paths: _Paths, options: _Options) -> None:
    """Provision every toolchain the user-state steps below depend on."""
    root = str(paths.repo_root)
    session = getpass.getuser()
    _service("setup", "--repo-root", root, "--name", "rustup", "--user", session)
    _service("setup", "--repo-root", root, "--name", "scoop")
    _service("setup", "--repo-root", root, "--name", "cargo-binstall")
    if options.user_state:
        _bun(paths)
        # pi itself is a bun global package, so it follows the bun step that
        # made the pi CLI reachable.
        _service("setup", "--repo-root", root, "--name", "pi")
    _service("setup", "--repo-root", root, "--name", "uv")
    _service("setup", "--repo-root", root, "--name", "harness-python")
    _service("setup", "--repo-root", root, "--name", "pwsh-modules")
    _service("setup", "--repo-root", root, "--name", "camilladsp")
    _service("setup", "--repo-root", root, "--name", "camillagui")
    _service("setup", "--repo-root", root, "--name", "source-builds")
    _prek_hook(paths)


def _bun(paths: _Paths) -> None:
    """Install the declared bun globals, after making DSC's bun resolve.

    WHY the explicit resolution: WinGet updates the persisted machine and user
    ``PATH`` while this elevated process still carries its startup one, so the
    step's own children would otherwise find no bun even though DSC installed it.
    """
    bun = setup_pi.installed_bun_executable()
    if not bun.strip():
        raise _ApplyError(
            "bun not found in the process PATH or the persisted User/Machine PATH; "
            "ensure the Oven-sh.Bun DSC package was installed before this setup step"
        )
    _prepend_path(str(Path(bun).parent))
    _service("setup", "--repo-root", str(paths.repo_root), "--name", "bun")


def _prek_hook(paths: _Paths) -> None:
    """Create ``~/dev`` and install the declared repository's Git hooks."""
    arguments = [
        "setup-misc",
        "--home",
        str(Path.home()),
        "--enabled",
        "true",
        "--repository",
        str(paths.repo_root),
    ]
    if paths.prek:
        arguments += ["--prek-exe", paths.prek]
    _service(*arguments)


def _user_surfaces(paths: _Paths, options: _Options, users: tuple[_User, ...]) -> None:
    """Converge every per-user surface: skills, editors, configs, and clones."""
    root = str(paths.repo_root)
    session = getpass.getuser()
    parity = _enabled(options.user_state)
    for label in ("agents-config", "opencode-config", "pi-agent-config"):
        _service(
            "links",
            "--repo-root",
            root,
            "--user",
            session,
            "--label",
            label,
            "--enabled",
            parity,
        )
    _service("superpowers-plugin", "--repo-root", root, "--enabled", parity)
    for section in ("deepfilternet", "nltk", "qmd", "whisper"):
        _service(
            "artifacts",
            "--repo-root",
            root,
            "--section",
            section,
            "--enabled",
            parity,
        )
    _service(
        "agents-skill-manifest",
        "--repo-root",
        root,
        "--user",
        session,
        "--enabled",
        parity,
        "--extra-skills-source",
        str(Path(managed_paths.user_root(os.environ)).joinpath(*_SUPERPOWERS_SKILLS)),
    )
    _service(
        "links",
        "--repo-root",
        root,
        "--user",
        session,
        "--label",
        "cursor-config",
        "--enabled",
        parity,
    )
    _service(
        "clawhub-skill-manifest",
        "--repo-root",
        root,
        "--user",
        session,
        "--enabled",
        parity,
    )
    _service(
        "editors",
        "--repo-root",
        root,
        "--enabled",
        parity,
        "--username",
        session,
        "--vscode-config",
        "true",
    )
    _service(
        "editors",
        "--repo-root",
        root,
        "--enabled",
        parity,
        "--vscode-extensions",
        "true",
    )
    _service(
        "editors",
        "--repo-root",
        root,
        "--enabled",
        parity,
        "--cursor-extensions",
        "true",
    )
    _service("setup-misc", "--home", str(Path.home()), "--enabled", parity)
    _service(
        "editors", "--repo-root", root, "--enabled", parity, "--vscode-trust", "true"
    )
    _service("editors", "--repo-root", root, "--enabled", parity, "--pi-trust", "true")
    # check-suppress:config-method: method 3 (merge) -- LibreOffice owns
    # registrymodifications.xcu and overwrites it on exit, so a symlink would be
    # replaced; the merge keeps the user's own keys.
    _service("libreoffice", "--repo-root", root, "--enabled", parity)
    _service(
        "git-ssh",
        "--repo-root",
        root,
        "--host",
        _HOST,
        "--enabled",
        parity,
        "--system-drive",
        _environment("SystemDrive"),
    )
    _service(
        "app-configs",
        "--repo-root",
        root,
        "--app",
        "obsidian",
        "--enabled",
        parity,
    )
    # check-suppress:config-method: method 3 (merge) -- RimSort writes theme,
    # sorting, and window state into settings.json, so the merge preserves both
    # the managed and the app-owned keys.
    _service(
        "app-configs",
        "--repo-root",
        root,
        "--app",
        "rimsort",
        "--enabled",
        parity,
        "--host",
        _HOST,
    )
    _steamcmd(paths, options.user_state, users)
    _service("app-configs", "--repo-root", root, "--app", "picard", "--enabled", parity)
    # WHY QtPass goes through the merge: its settings live in the registry on
    # Windows, so a writable symlink has no target.
    # check-suppress:config-method: method 3 (merge) -- QtPass native settings
    # store shared with the POSIX settings JSON.
    _service("qtpass", "--repo-root", root, "--enabled", parity)
    # After Git and SSH, so a clone sees the same secret and key ordering.
    _service(
        "dev-repos",
        "--repo-root",
        root,
        "--user",
        session,
        "--enabled",
        _enabled(options.user_state and _dev_repos_enabled(users, session)),
    )
    _service(
        "shell-profile",
        "--repo-root",
        root,
        "--user",
        session,
        "--enabled",
        parity,
    )
    # check-suppress:config-method: method 1 (writable symlink) -- the tool
    # configs below symlink the repository's own files.
    for config in ("bun", "direnv", "nextest", "rumdl", "starship", "uv"):
        _service(
            "user-configs",
            "--repo-root",
            root,
            "--config",
            config,
            "--enabled",
            parity,
            "--user",
            session,
        )
    _service(
        "user-configs",
        "--repo-root",
        root,
        "--config",
        "srt",
        "--enabled",
        "true",
        "--user",
        session,
    )
    _service(
        "hermes-config",
        "--repo-root",
        root,
        "--user",
        session,
        "--enabled",
        "true",
        *_identity_arguments(paths),
    )
    _service("nucleus-app-shim", "--repo-root", root, "--enabled", parity)
    _service("safe-delete", "--repo-root", root, "--enabled", "true")
    _service(
        "user-configs",
        "--repo-root",
        root,
        "--config",
        "claude",
        "--enabled",
        "true",
        "--user",
        session,
    )


def _steamcmd(paths: _Paths, user_state: bool, users: tuple[_User, ...]) -> None:
    """Provision SteamCMD where each selected user's RimSort settings expect it."""
    arguments = [
        "--enabled",
        _enabled(user_state),
        "--repo-root",
        str(paths.repo_root),
        "--host-key",
        _HOST,
        "--download",
        str(Path(tempfile.gettempdir()) / "steamcmd.zip"),
    ]
    if user_state:
        for user in users:
            arguments += ["--user", f"{user.name}={user.home}"]
    _service("steamcmd", *arguments)


def _dev_repos_enabled(users: tuple[_User, ...], session: str) -> bool:
    """Return whether the session user declares the clone step enabled."""
    record = next((user for user in users if user.name == session), None)
    if record is None or not record.dev_repos.get("repositories"):
        return False
    return bool(record.dev_repos.get("enable"))


def _services(
    paths: _Paths,
    options: _Options,
    users: tuple[_User, ...],
    cleared: tuple[str, ...],
) -> None:
    """Converge the daemons, then restore the gates the DSC pass cleared."""
    root = str(paths.repo_root)
    session = getpass.getuser()
    record = next((user for user in users if user.name == session), None)
    if record is None:
        raise _ApplyError(f"current user '{session}' has no registry record")
    parity = _enabled(options.user_state)
    _service(
        "litellm",
        "--repo-root",
        root,
        "--enabled",
        "true",
        "--secrets-dir",
        str(paths.secrets_dir),
        *_identity_arguments(paths),
    )
    # After the harness configs sync, so each harness's final shape is known
    # before the model slots are merged into it.
    _service(
        "harness-models",
        "--repo-root",
        root,
        "--host",
        _HOST,
        "--home",
        str(record.home),
        "--master-key-file",
        str(_program_data() / "nucleus" / "secrets" / "env_litellm_master_key"),
        "--enabled",
        parity,
    )
    _service("rv-packages", "--repo-root", root, "--enabled", parity)
    if options.user_state:
        _service("cloud-drives", "--repo-root", root, "--enabled", "true")
    # The health re-arm clears every instance record so no blocked state or loop
    # history survives an apply, matching the POSIX resetServiceHealth step.
    _service("service-health")
    _service(
        "ensure-log-dir",
        "--services-json",
        str(paths.repo_root / _SERVICES_JSON),
        "--repo-root",
        root,
    )
    _service("caddy", "--repo-root", root, "--enabled", "true")
    _service("caddy-ca", "--repo-root", root, "--enabled", "true")
    _service("jellyfin-accounts", "--repo-root", root, *_identity_arguments(paths))
    _service("jellyfin-libraries", "--repo-root", root, *_identity_arguments(paths))
    _service("symlink-manifest", "--repo-root", root, "--enabled", parity)
    home = _environment("USERPROFILE")
    _service("discord-music-rpc", "--enabled", parity)
    port = _camilladsp_port(paths)
    _service("camilladsp-service", "--enabled", parity, "--home", home, "--port", port)
    _service("camilladsp-heartbeat", "--enabled", parity, "--port", port)
    _service("camilladsp-gui", "--enabled", parity, "--home", home)
    # Auto-start and icon visibility have one owner each, and that owner reads
    # apps.json, so these converge the same declaration macOS reads.
    _service("autostart", "apply" if options.user_state else "disable-all")
    _service("menu-bar", "apply" if options.user_state else "disable-all")
    # Input parity: en-US plus zh-HK Cangjie, switched with Win+Space because
    # Windows reserves it. That is the one accepted deviation from Ctrl+Space.
    _service("input-language", "--enabled", "true")
    _service("redis", "--repo-root", root, "--enabled", "true")
    _service("postgres", "--repo-root", root, "--enabled", "true")
    _service("replica-task", "--repo-root", root, "--enabled", parity)
    _service("openssh", "--enabled", _enabled(options.system))
    # Re-run after sshd starts, which generates host keys on a fresh machine. It
    # is a no-op once the key is registered, so a first apply needs no second run.
    if options.system:
        _register_host_key(paths)
    _service("rdp", "--enabled", _enabled(options.system))
    # WHY the repair after the last service-mutating step: rdp stops TermService
    # when its parity is off, so the gates are restored only once every service
    # write has landed. It reports through its exit status, which ``_service``
    # already raises on.
    _service(
        "managed-services",
        "--name",
        "repair",
        "--registry-path",
        str(paths.repo_root / _SERVICES_JSON),
        "--host",
        _HOST,
        "--targets",
        ",".join(cleared),
    )
    _service("power-policy", "--enabled", _enabled(options.system))
    _service(
        "user-state",
        "path",
        "--directories",
        _managed_path_directories(),
        "--enabled",
        parity,
    )
    _service("wifi-mac", "--enabled", _enabled(options.system))
    _service("terminal-activation", "--local-app-data", _environment("LOCALAPPDATA"))
    # WHY terminal-activations (last resort): this stage runs in the user's
    # terminal context (outside the Nix rebuild) for macOS TCC-sensitive
    # commands. The Windows manifest is absent by default, but the mechanism is
    # shared cross-platform. See src/modules/terminal-activations.nix.
    _service("agent-host-shell", "--program-data", _environment("PROGRAMDATA"))


def _post_apply(paths: _Paths, options: _Options) -> None:
    """Run the best-effort post-apply steps: verification, syncs, and GC."""
    arguments = ["--repo-root", str(paths.repo_root)]
    for flag, wanted in (
        ("--no-ai-sync", options.no_ai_sync),
        ("--replica-sync", options.replica_sync),
        ("--vm-setup", options.vm_setup),
        ("--no-vm-sync", options.no_vm_sync),
    ):
        if wanted:
            arguments.append(flag)
    _service("post-apply", *arguments)


def _identity_arguments(paths: _Paths) -> tuple[str, ...]:
    """Return the identity chain every SOPS-decrypting step binds."""
    return (
        "--gpg-exe",
        paths.gpg,
        "--host-key-path",
        str(paths.machine_ssh_key),
        "--sops-exe",
        paths.sops,
        "--primary-ssh-key-path",
        str(paths.primary_ssh_key),
    )


def _managed_path_directories() -> str:
    """Return the managed bin entries the session's ``PATH`` carries.

    The value is a Windows ``PATH`` whatever host runs this, so it splits on
    ``;`` rather than on the running platform's separator.
    """
    entries = (
        entry
        for entry in os.environ.get("PATH", "").split(";")
        if "\\nucleus\\bin".casefold() in entry.casefold()
    )
    return ";".join(entries)


def _camilladsp_port(paths: _Paths) -> str:
    """Return the websocket port ``services.json`` declares for camilladsp."""
    document = jsonio.read(paths.repo_root / _SERVICES_JSON)
    port = _member(
        _member(_member(_member(document, "camilladsp"), "network"), "websocket"),
        "port",
    )
    if not isinstance(port, int):
        raise _ApplyError(
            f"{paths.repo_root / _SERVICES_JSON} declares no camilladsp websocket port"
        )
    return str(port)


def _member(value: JSON, key: str) -> JSON:
    """Return ``value[key]`` when ``value`` is an object, else ``None``."""
    if not isinstance(value, Mapping):
        return None
    return cast("Mapping[str, JSON]", value).get(key)


def _paths(root: Path, document: Mapping[str, JSON]) -> _Paths:
    """Resolve every location, executable, and identity key the steps need."""
    return _Paths(
        repo_root=root,
        config_dir=root / "src" / "hosts" / _HOST,
        secrets_dir=root / "src" / "secrets",
        machine_ssh_key=_program_data() / "ssh" / "ssh_host_ed25519_key",
        primary_ssh_key=_primary_ssh_key(document),
        sops=executable.resolve("sops", _sops_candidates()),
        gpg=executable.resolve("gpg", _gpg_candidates()),
        ssh_keygen=executable.resolve("ssh-keygen", _ssh_keygen_candidates()),
        prek=_prek(),
    )


def _primary_ssh_key(document: Mapping[str, JSON]) -> Path:
    """Return the primary user's personal SSH key, or an empty path when unset."""
    primary = document.get("primaryUser")
    if not isinstance(primary, Mapping):
        return Path()
    body = cast("Mapping[str, JSON]", primary)
    name = body.get("name")
    home = body.get("homeDirectory")
    if not isinstance(name, str) or not isinstance(home, str):
        return Path()
    return Path(home) / ".ssh" / f"ssh_personal_{name}"


def _user_records(document: Mapping[str, JSON]) -> tuple[_User, ...]:
    """Return the registry document's users, rejecting a record it cannot place."""
    rows = document.get("users")
    if not isinstance(rows, list):
        raise _ApplyError("the user registry carries no users list")
    records: list[_User] = []
    for row in cast("list[JSON]", rows):
        if not isinstance(row, Mapping):
            raise _ApplyError(
                "the user registry carries a record that is not an object"
            )
        body = cast("Mapping[str, JSON]", row)
        name = body.get("name")
        home = body.get("homeDirectory")
        if not isinstance(name, str) or not isinstance(home, str):
            raise _ApplyError(
                "the user registry carries a record with no home directory"
            )
        declared = body.get("dscConfigFiles")
        dev_repos = body.get("devRepos")
        records.append(
            _User(
                name=name,
                home=Path(home),
                dsc_config_files=tuple(
                    entry for entry in _list(declared) if isinstance(entry, str)
                ),
                dev_repos=(
                    cast("Mapping[str, JSON]", dev_repos)
                    if isinstance(dev_repos, Mapping)
                    else {}
                ),
            )
        )
    return tuple(records)


def _list(value: JSON) -> list[JSON]:
    """Return ``value`` as a list, or an empty list when it is not one."""
    return cast("list[JSON]", value) if isinstance(value, list) else []


def _sops_candidates() -> tuple[str, ...]:
    """Return the SOPS locations, the WinGet install first.

    The package directory leads because DSC installs SOPS there, and the path
    probe follows so a copy the user installed still resolves.
    """
    return _existing(
        _winget_package_file(_SOPS_PACKAGE, "sops.exe"), shutil.which("sops.exe")
    )


def _ssh_keygen_candidates() -> tuple[str, ...]:
    """Return the OpenSSH client locations, the inbox client first."""
    locations = (
        Path(_environment("SystemRoot")) / "System32" / "OpenSSH" / "ssh-keygen.exe",
        Path(_environment("ProgramFiles")) / "Git" / "usr" / "bin" / "ssh-keygen.exe",
        shutil.which("ssh-keygen.exe"),
    )
    return tuple(str(location) for location in locations if location)


def _existing(*candidates: str | None) -> tuple[str, ...]:
    """Return the candidates that resolved to a non-empty path."""
    return tuple(candidate for candidate in candidates if candidate)


def _gpg_candidates() -> tuple[str, ...]:
    """Return the GnuPG locations, the 32-bit install directory included.

    WHY a missing variable is skipped: each entry names a directory that may not
    exist on this host, so an absent ``ProgramFiles(x86)`` removes a location
    rather than a value the apply needs.
    """
    locations = (
        _under(("ProgramFiles",), "GnuPG", "bin", "gpg.exe"),
        _under(("ProgramFiles(x86)",), "GnuPG", "bin", "gpg.exe"),
        shutil.which("gpg.exe"),
    )
    return tuple(str(location) for location in locations if location)


def _under(variables: tuple[str, ...], *parts: str) -> Path | None:
    """Return the path ``parts`` name below the first set ``variables`` entry."""
    for name in variables:
        value = os.environ.get(name, "")
        if value.strip():
            return Path(value).joinpath(*parts)
    return None


def _prek() -> str:
    """Return the prek executable, or an empty string when none is installed."""
    package = _newest_package(_PREK_PACKAGE)
    bundled = sorted(package.rglob("prek*.exe")) if package is not None else []
    for candidate in (
        str(bundled[0]) if bundled else "",
        shutil.which("prek.exe"),
        shutil.which("prek"),
    ):
        if candidate:
            return candidate
    return ""


def _winget_package_file(pattern: str, name: str) -> str:
    """Return ``name`` inside the newest WinGet package matching ``pattern``."""
    package = _newest_package(pattern)
    if package is None:
        return ""
    candidate = package / name
    return str(candidate) if candidate.is_file() else ""


def _newest_package(pattern: str) -> Path | None:
    """Return the newest WinGet package directory matching ``pattern``, if any."""
    packages = Path(_environment("LOCALAPPDATA")) / "Microsoft" / "WinGet" / "Packages"
    matches = sorted(packages.glob(pattern), reverse=True)
    return matches[0] if matches else None


def _service(service: str, *arguments: str) -> None:
    """Converge one service step, failing the apply when it does not answer zero.

    Raises:
        _ApplyError: When the step reported a non-zero status.
    """
    status = service_entries.run((service, *arguments))
    if status != 0:
        raise _ApplyError(f"{service} failed with status {status}")


def _prepend_path(directory: str) -> None:
    """Put ``directory`` first on this session's ``PATH`` unless it is already on it."""
    current = os.environ.get("PATH", "")
    if directory.casefold() in current.casefold():
        return
    os.environ["PATH"] = f"{directory}{os.pathsep}{current}" if current else directory


def _environment(name: str) -> str:
    """Return the environment variable ``name``, refusing to invent a value."""
    value = os.environ.get(name, "")
    if not value.strip():
        raise _ApplyError(f"{name} is unset; the Windows apply needs it")
    return value


def _program_data() -> Path:
    """Return the machine-wide program data directory."""
    return Path(_environment("PROGRAMDATA"))


def _enabled(value: bool) -> str:
    """Return the lowercase boolean a step's ``--enabled`` flag takes."""
    return "true" if value else "false"


def _emit(message: str, level: Level | None) -> None:
    """Write one console line under this command's label."""
    output.emit(
        _COMMAND,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
