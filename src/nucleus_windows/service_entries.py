"""Service convergence entry points for the Windows host apply.

Each function answers the question its PowerShell predecessor answered and takes
the same arguments, so the apply can call one or the other without changing the
surrounding step. The bodies live in :mod:`nucleus_windows.system_services`.
"""

import importlib
import os
import shutil
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import cast

import nucleus
from nucleus.core import (
    dev_repos,
    harness_models,
    jsonio,
    output,
    process,
    rv_packages,
    skills,
    user_overlay,
)
from nucleus.core.jsonio import JSON
from nucleus_integrations import autostart, menu_bar
from nucleus_svc import health_records
from nucleus_windows import (
    app_configs,
    app_shim,
    artifacts,
    caddy_service,
    cloud_drive_catalog,
    config_deploy,
    executable,
    git_ssh_config,
    hermes_config,
    jellyfin_accounts,
    jellyfin_libraries,
    language_list,
    libreoffice,
    link_declarations,
    log_management,
    managed_links,
    managed_paths,
    managed_services,
    misc,
    post_apply,
    pwsh_module_removal,
    qtpass,
    safe_delete_shims,
    setup_bun,
    setup_camilla,
    setup_cargo_binstall,
    setup_harness_python,
    setup_misc,
    setup_pi,
    setup_rustup,
    setup_scoop,
    setup_source_build,
    setup_uv,
    shell_profile,
    small,
    superpowers,
    symlink_manifest,
    system_keys,
    system_misc,
    system_posture,
    system_services,
    user_configs,
    user_registry,
    user_services,
    user_state,
    wallpapers,
    watchdog,
    winget_configuration,
    winget_dsc,
)
from nucleus_windows.editors import (
    cursor_manifest,
    pi_trust,
    vscode_config,
    vscode_extension_manifest,
    vscode_setting_manifest,
    vscode_trust,
)
from nucleus_windows.secrets import (
    decrypt as secrets_decrypt,
)
from nucleus_windows.secrets import (
    host_age_key as secrets_host_age_key,
)
from nucleus_windows.secrets import (
    management as secrets_management,
)
from nucleus_windows.secrets import (
    verification as secrets_verification,
)

"""Public API of this module."""
__all__ = (
    "agent_host_shell_main",
    "app_configs_main",
    "app_shim_main",
    "artifacts_main",
    "caddy_ca_main",
    "caddy_main",
    "cloud_drives_main",
    "dev_repos_main",
    "camilladsp_gui_main",
    "camilladsp_heartbeat_main",
    "camilladsp_service_main",
    "discord_music_rpc_main",
    "ensure_log_dir_main",
    "jellyfin_accounts_main",
    "jellyfin_libraries_main",
    "libreoffice_main",
    "language_list_main",
    "links_main",
    "litellm_main",
    "openssh_main",
    "post_apply_main",
    "postgres_main",
    "power_policy_main",
    "rdp_main",
    "redis_main",
    "replica_task_main",
    "run",
    "rv_packages_main",
    "ssh_host_key_main",
    "steamcmd_main",
    "terminal_activation_main",
    "wifi_mac_main",
    "wallpapers_main",
    "winget_configuration_main",
)


"""The command name every line reports under."""
_COMMAND = "system/services"

"""The camilladsp supervisor wrapper the task action runs."""
_AUTOCONFIG_TEMPLATE = "CamillaDSP-autoconfig.ps1"

"""The log file the camilladsp supervisor writes."""
_CAMILLADSP_LOG = "camilladsp/combined.log"

"""The statefile camilladsp and the heartbeat share."""
_CAMILLADSP_STATE = "statefile.yml"

"""The heartbeat wrapper template the task action runs."""
_HEARTBEAT_TEMPLATE = "CamillaDSP-heartbeat-run.ps1"

"""The user log directory the heartbeat streams are written under."""
_HEARTBEAT_LOG = "camilladsp-heartbeat"

"""Where Windows keeps machine-wide program data."""
_PROGRAM_DATA = Path("C:/ProgramData")

"""The Windows system directory, where the posture binaries live."""
_SYSTEM_ROOT = Path("C:/Windows")


def redis_main(argv: Sequence[str]) -> int:
    """Converge the Redis service from ``--repo-root`` and ``--enabled``."""
    repo_root, enabled = _common(argv, "redis")
    if repo_root is None:
        return 2
    system_services.sync_redis_service(repo_root, _PROGRAM_DATA, enabled=enabled)
    return 0


def postgres_main(argv: Sequence[str]) -> int:
    """Converge the PostgreSQL service from ``--repo-root`` and ``--enabled``."""
    repo_root, enabled = _common(argv, "postgres")
    if repo_root is None:
        return 2
    system_services.sync_postgres_service(repo_root, _PROGRAM_DATA, enabled=enabled)
    return 0


def litellm_main(argv: Sequence[str]) -> int:
    """Converge the LiteLLM service, which also needs the secrets bundle.

    The decryption is passed in rather than imported here so this module keeps
    exactly one identity chain in the tree.
    """
    names = (
        "--repo-root",
        "--enabled",
        "--secrets-dir",
        "--gpg-exe",
        "--host-key-path",
        "--sops-exe",
        "--primary-ssh-key-path",
    )
    parsed = _parse(argv, names)
    if parsed is None:
        return 2
    repo_root = Path(parsed["--repo-root"])
    if not repo_root.is_dir():
        _error(f"RepoRoot does not exist: {repo_root}")
        return 1
    system_services.sync_litellm_service(
        repo_root,
        _PROGRAM_DATA,
        enabled=_flag(parsed["--enabled"]),
        secrets_dir=Path(parsed["--secrets-dir"]),
        secrets_file=repo_root / "src" / "modules" / "env" / "env-secrets.json",
        decrypt=_chain(parsed, repo_root),
    )
    return 0


def _error(message: str) -> None:
    """Report one failing line under this module's command name."""
    jellyfin_accounts.report(_COMMAND, output.Level.ERROR, message)


def _warn(message: str) -> None:
    """Report one skipping line under this module's command name."""
    jellyfin_accounts.report(_COMMAND, output.Level.WARNING, message)


def _runner(argv: Sequence[str], env: Mapping[str, str]) -> process.Completed:
    """Run one decryption command with the environment the chain resolved."""
    return process.run(argv, env=dict(env), check=False)


def decrypted(
    path: Path,
    *,
    repo_root: Path,
    gpg_exe: Path,
    host_key_path: Path,
    sops_exe: Path,
    primary_ssh_key_path: Path | None,
) -> Mapping[str, JSON]:
    """Decrypt one SOPS file through the shared secrets module.

    The caller resolves the identity chain once and passes it here, so the tree
    keeps exactly one decryption implementation.
    """
    data = secrets_decrypt.secret(
        file_path=path,
        gpg_exe=gpg_exe,
        host_key_path=host_key_path,
        repo_root=repo_root,
        sops_exe=sops_exe,
        run=_runner,
        primary_ssh_key_path=primary_ssh_key_path,
    )
    if not isinstance(data, Mapping):
        raise ValueError(f"decrypted {path} is not a mapping")
    return cast("Mapping[str, JSON]", data)


def _chain(
    parsed: Mapping[str, str], repo_root: Path
) -> Callable[[Path], Mapping[str, JSON]]:
    """Return the decryptor every step that reads encrypted config binds."""
    primary = parsed["--primary-ssh-key-path"]
    return lambda path: decrypted(
        path,
        repo_root=repo_root,
        gpg_exe=Path(parsed["--gpg-exe"]),
        host_key_path=Path(parsed["--host-key-path"]),
        sops_exe=Path(parsed["--sops-exe"]),
        primary_ssh_key_path=Path(primary) if primary else None,
    )


def _common(argv: Sequence[str], name: str) -> tuple[Path | None, bool]:
    """Parse the two arguments the Redis and PostgreSQL services share."""
    parsed = _parse(argv, ("--repo-root", "--enabled"))
    if parsed is None:
        return None, False
    repo_root = Path(parsed["--repo-root"])
    if not repo_root.is_dir():
        _error(f"{name}: RepoRoot does not exist: {repo_root}")
        return None, False
    return repo_root, _flag(parsed["--enabled"])


def _flag(value: str) -> bool:
    """Read the PowerShell-style boolean an apply passes as ``$true``."""
    return value.strip().lower() in {"1", "true", "yes"}


def _parse(
    argv: Sequence[str],
    names: tuple[str, ...],
    *,
    optional: tuple[str, ...] = (),
) -> dict[str, str] | None:
    """Return ``name -> value`` for ``--name value`` pairs, or ``None`` on misuse."""
    found: dict[str, str] = {}
    index = 0
    while index < len(argv):
        token = argv[index]
        if token not in names and token not in optional:
            _error(f"unknown argument: {token}")
            return None
        if index + 1 >= len(argv):
            _error(f"{token} requires a value")
            return None
        found[token] = argv[index + 1]
        index += 2
    missing = [name for name in names if name not in found]
    if missing:
        _error(f"missing required argument: {', '.join(missing)}")
        return None
    return found


def run(argv: Sequence[str]) -> int:
    """Dispatch on ``argv[0]``, which names the service to converge.

    Raises:
        ValueError: When the name matches no entry point.
    """
    if not argv:
        _error("a service name is required as the first argument")
        return 2
    if argv[0] == "autostart":
        return autostart.main(argv[1:])
    if argv[0] == "menu-bar":
        return menu_bar.main(argv[1:])
    target = _ENTRY_POINTS.get(argv[0])
    if target is None:
        _error(f"unknown service: {argv[0]}")
        return 2
    return target(argv[1:])


def caddy_main(argv: Sequence[str]) -> int:
    """Converge the Caddy TLS ingress from ``--repo-root`` and ``--enabled``."""
    repo_root, enabled = _common(argv, "caddy")
    if repo_root is None:
        return 2
    caddy_service.sync_caddy_service(repo_root, _PROGRAM_DATA, enabled=enabled)
    return 0


def caddy_ca_main(argv: Sequence[str]) -> int:
    """Trust the local Caddy CA from ``--repo-root`` and ``--enabled``."""
    repo_root, enabled = _common(argv, "caddy-ca")
    if repo_root is None:
        return 2
    system_posture.trust_caddy_local_ca(repo_root, enabled=enabled)
    return 0


def openssh_main(argv: Sequence[str]) -> int:
    """Converge the OpenSSH Server role from ``--enabled``."""
    parsed = _parse(argv, ("--enabled",))
    if parsed is None:
        return 2
    system_posture.openssh_server(_PROGRAM_DATA, enabled=_flag(parsed["--enabled"]))
    return 0


def power_policy_main(argv: Sequence[str]) -> int:
    """Converge the host power policy from ``--enabled``."""
    parsed = _parse(argv, ("--enabled",))
    if parsed is None:
        return 2
    system_posture.power_policy(_SYSTEM_ROOT, enabled=_flag(parsed["--enabled"]))
    return 0


def wifi_mac_main(argv: Sequence[str]) -> int:
    """Converge Wi-Fi MAC randomization from ``--enabled``."""
    parsed = _parse(argv, ("--enabled",))
    if parsed is None:
        return 2
    system_posture.wifi_mac_randomization(enabled=_flag(parsed["--enabled"]))
    return 0


def rdp_main(argv: Sequence[str]) -> int:
    """Converge Remote Desktop from ``--enabled``."""
    parsed = _parse(argv, ("--enabled",))
    if parsed is None:
        return 2
    system_keys.windows_rdp(enabled=_flag(parsed["--enabled"]))
    return 0


def ssh_host_key_main(argv: Sequence[str]) -> int:
    """Make sure the SSH host key exists, generating it when absent."""
    parsed = _parse(argv, ("--key-path", "--timeout-seconds"))
    if parsed is None:
        return 2
    raw = parsed["--timeout-seconds"]
    system_keys.initialize_ssh_host_key(
        Path(parsed["--key-path"]),
        timeout_seconds=int(raw),
        present=None,
    )
    return 0


def ensure_log_dir_main(argv: Sequence[str]) -> int:
    """Create every declared log directory below ``--services-json``."""
    parsed = _parse(argv, ("--services-json", "--repo-root"))
    if parsed is None:
        return 2
    system_misc.ensure_log_dir(
        Path(parsed["--services-json"]), Path(parsed["--repo-root"])
    )
    return 0


def terminal_activation_main(argv: Sequence[str]) -> int:
    """Run the pending terminal activations for one user profile."""
    parsed = _parse(argv, ("--local-app-data",))
    if parsed is None:
        return 2
    system_misc.terminal_activations(Path(parsed["--local-app-data"]))
    return 0


def agent_host_shell_main(argv: Sequence[str]) -> int:
    """Write the agent-host shell wrapper into program data."""
    parsed = _parse(argv, ("--program-data",))
    if parsed is None:
        return 2
    system_misc.agent_host_shell(Path(parsed["--program-data"]))
    return 0


def replica_task_main(argv: Sequence[str]) -> int:
    """Register or remove the replica-sync scheduled task."""
    repo_root, enabled = _common(argv, "replica-task")
    if repo_root is None:
        return 2
    system_misc.replica_sync_scheduled_task(repo_root, enabled=enabled)
    return 0


def steamcmd_main(argv: Sequence[str]) -> int:
    """Provision SteamCMD for the users named by repeated ``--user name=home``."""
    parsed = _parse(
        argv, ("--enabled", "--repo-root", "--host-key", "--download", "--user")
    )
    if parsed is None:
        return 2
    users = tuple(_steam_user(raw) for raw in _repeated(argv, "--user"))
    winget_configuration.provision_steamcmd(
        users,
        Path(parsed["--repo-root"]),
        enabled=_flag(parsed["--enabled"]),
        host_key=parsed["--host-key"],
        download=Path(parsed["--download"]),
    )
    return 0


def _steam_user(raw: str) -> winget_configuration.SteamCmdUser:
    """Parse one ``name=home`` pair into the record the provisioner takes.

    Raises:
        ValueError: When the pair carries no ``=`` separator.
    """
    name, separator, home = raw.partition("=")
    if not separator:
        raise ValueError(f"--user expects name=home, got {raw!r}")
    return winget_configuration.SteamCmdUser(username=name, home=Path(home))


def _repeated(argv: Sequence[str], name: str) -> tuple[str, ...]:
    """Return every value given for the repeatable flag ``name``."""
    found: list[str] = []
    index = 0
    while index < len(argv):
        if argv[index] == name and index + 1 < len(argv):
            found.append(argv[index + 1])
            index += 2
            continue
        index += 2
    return tuple(found)


def winget_configuration_main(argv: Sequence[str]) -> int:
    """Render the DSC configuration from ``--config-path`` and the wallpaper."""
    parsed = _parse(
        argv,
        (
            "--config-path",
            "--wallpaper-path",
            "--existing-wallpaper",
            "--temp-dir",
            "--fallback-wallpaper",
        ),
    )
    if parsed is None:
        return 2
    winget_configuration.winget_configuration(
        Path(parsed["--config-path"]),
        wallpaper_path=parsed["--wallpaper-path"],
        existing_wallpaper=parsed["--existing-wallpaper"],
        temp_dir=Path(parsed["--temp-dir"]),
        fallback_wallpaper=Path(parsed["--fallback-wallpaper"]),
    )
    return 0


def jellyfin_accounts_main(argv: Sequence[str]) -> int:
    """Converge the declared Jellyfin accounts."""
    parsed, repo_root = _jellyfin(argv, "jellyfin-accounts")
    if parsed is None or repo_root is None:
        return 2
    server = jellyfin_accounts.Server(base_url=_jellyfin_base(repo_root, parsed))
    records = _user_records(repo_root)
    accounts = jellyfin_accounts.accounts(
        records,
        repo_root,
        decrypt=_chain(parsed, repo_root),
    )
    jellyfin_accounts.sync_accounts(server, accounts, wait=time.sleep)
    return 0


def jellyfin_libraries_main(argv: Sequence[str]) -> int:
    """Converge the declared Jellyfin libraries."""
    parsed, repo_root = _jellyfin(argv, "jellyfin-libraries")
    if parsed is None or repo_root is None:
        return 2
    server = jellyfin_accounts.Server(base_url=_jellyfin_base(repo_root, parsed))
    records = _user_records(repo_root)
    declared, credentials = jellyfin_libraries.libraries(
        records,
        repo_root,
        decrypt=_chain(parsed, repo_root),
    )
    jellyfin_libraries.provision_libraries(
        server, declared, credentials, wait=time.sleep
    )
    return 0


def _jellyfin_base(repo_root: Path, parsed: Mapping[str, str]) -> str:
    """Return the declared base URL, or the one services.json names."""
    declared = parsed.get("--base-url", "")
    if declared:
        return declared
    services = jsonio.read(repo_root / "src" / "modules" / "services.json")
    jellyfin = _member(services, "jellyfin")
    network = _member(jellyfin, "network")
    http = _member(network, "http")
    if http is None:
        return "http://127.0.0.1:8096"
    return f"http://{http['host']}:{http['port']}"


def _member(value: JSON, key: str) -> Mapping[str, JSON] | None:
    """Return the nested mapping at ``key``, or ``None`` when the shape differs."""
    if not isinstance(value, Mapping):
        return None
    inner = cast("Mapping[str, JSON]", value).get(key)
    return cast("Mapping[str, JSON]", inner) if isinstance(inner, Mapping) else None


def _text(value: JSON, key: str) -> str:
    """Return the string at ``key``, failing when the record does not carry one."""
    field = _member(value, key)
    if field is not None:
        raise ValueError(f"record field {key!r} must be a string, not an object")
    inner = (
        cast("Mapping[str, JSON]", value).get(key)
        if isinstance(value, Mapping)
        else None
    )
    if not isinstance(inner, str):
        raise ValueError(f"record is missing the string field {key!r}")
    return inner


def _jellyfin(
    argv: Sequence[str], name: str, *, user: bool = False, output: bool = False
) -> tuple[dict[str, str] | None, Path | None]:
    """Parse the arguments the two Jellyfin entry points share."""
    parsed = _parse(
        argv,
        (
            "--repo-root",
            "--gpg-exe",
            "--host-key-path",
            "--sops-exe",
            "--primary-ssh-key-path",
        ),
        optional=(
            ("--base-url", "--user", "--output-dir")
            if output
            else ("--base-url", "--user")
            if user
            else ("--base-url",)
        ),
    )
    if parsed is None:
        return None, None
    repo_root = Path(parsed["--repo-root"])
    if not repo_root.is_dir():
        _error(f"{name}: RepoRoot does not exist: {repo_root}")
        return None, None
    return parsed, repo_root


def _user_records(repo_root: Path) -> tuple[Mapping[str, JSON], ...]:
    """Read every user's registry record for the manifests to scan."""
    registry = repo_root / "src" / "users"
    records: list[Mapping[str, JSON]] = []
    for path in sorted(registry.glob("*/user.json")):
        loaded = jsonio.read(path)
        if isinstance(loaded, Mapping):
            records.append(cast("Mapping[str, JSON]", loaded))
    return tuple(records)


def post_apply_main(argv: Sequence[str]) -> int:
    """Run the best-effort post-apply steps, reporting the ones that failed."""
    parsed = _parse(argv, ("--repo-root",), optional=tuple(_POST_APPLY_FLAGS))
    if parsed is None:
        return 2
    repo_root = Path(parsed["--repo-root"])
    if not repo_root.is_dir():
        _error(f"post-apply: RepoRoot does not exist: {repo_root}")
        return 2
    options = post_apply.Options(
        replica_sync="--replica-sync" in parsed,
        vm_setup="--vm-setup" in parsed,
        no_ai_sync="--no-ai-sync" in parsed,
        no_vm_sync="--no-vm-sync" in parsed,
    )
    incomplete = post_apply.post_apply(
        repo_root,
        options=options,
        run=lambda step, root: _run_step(step, root),
        available=_on_path,
        gc=_collect,
    )
    del incomplete
    return 0


def _run_step(step: str, repo_root: Path) -> bool:
    """Perform one named post-apply step through the ported command.

    Raises:
        RuntimeError: When the step's interpreter or module is unavailable.
    """
    command = _POST_APPLY_STEPS.get(step)
    if command is None:
        raise RuntimeError(f"post-apply: no command registered for step {step!r}")
    name, module = command
    return _invoke(module, name, (), repo_root)


def _invoke(module: str, command: str, extra: Sequence[str], repo_root: Path) -> bool:
    """Run a ported nucleus command in this interpreter and answer success.

    The interpreter is this process's own, so the import root is the checkout
    this module already loaded from rather than a second resolution.
    """
    sys.path.insert(0, str(repo_root / "src"))
    try:
        imported = importlib.import_module(module)
        invocation = nucleus.Invocation(
            command=command, args=tuple(extra), flags=frozenset(), values={}
        )
        return imported.main(invocation) == 0
    finally:
        sys.path.pop(0)


def _on_path(program: str) -> bool:
    """Answer whether ``program`` is on the path."""
    return (
        shutil.which(f"{program}.exe") is not None or shutil.which(program) is not None
    )


def _collect(repo_root: Path) -> int:
    """Run the garbage collector through the ported command."""
    return 0 if _invoke("nucleus_gc", "gc", (), repo_root) else 1


def winget_dsc_main(argv: Sequence[str]) -> int:
    """Convert a WinGet lockfile into a DSC configuration document."""
    parsed = _parse(
        argv,
        ("--config-path", "--lockfile-path", "--output-path"),
        optional=("--enabled-packages",),
    )
    if parsed is None:
        return 2
    # WHY the repeatable read: the apply passes one flag per enabled package, and
    # `_parse` keeps only the last value of a flag it sees twice.
    enabled = _repeated(argv, "--enabled-packages")
    winget_dsc.convert(
        Path(parsed["--config-path"]),
        Path(parsed["--lockfile-path"]),
        Path(parsed["--output-path"]),
        enabled or None,
    )
    return 0


"""The flags ``post-apply`` accepts after ``--repo-root``."""
_POST_APPLY_FLAGS = ("--no-ai-sync", "--no-vm-sync", "--replica-sync", "--vm-setup")

"""The ported command each named post-apply step runs."""
_POST_APPLY_STEPS = {
    "ai": ("ai", "nucleus_ai"),
    "cloud": ("cloud", "nucleus_cloud"),
    "gc": ("gc", "nucleus_gc"),
    "svc": ("svc", "nucleus_svc"),
    "vm": ("vm", "nucleus_vm"),
}


def user_configs_main(argv: Sequence[str]) -> int:
    """Deploy the declared user configs, or the one ``--config`` names."""
    parsed = _parse(
        argv, ("--repo-root",), optional=("--config", "--enabled", "--user")
    )
    if parsed is None:
        return 2
    repo_root = Path(parsed["--repo-root"])
    if not repo_root.is_dir():
        _error(f"user-configs: RepoRoot does not exist: {repo_root}")
        return 2
    enabled = _flag(parsed.get("--enabled", "true"))
    user = parsed.get("--user", os.environ.get("USERNAME", ""))
    if not user:
        _error("user-configs: --user is required when USERNAME is unset")
        return 2
    environ = dict(os.environ)
    name = parsed.get("--config")
    if name is None:
        user_configs.sync_all(user, repo_root, enabled=enabled, environ=environ)
        return 0
    for config in user_configs.CONFIGS:
        if config.name == name:
            user_configs.sync_one(
                config, user, repo_root, enabled=enabled, environ=environ
            )
            return 0
    _error(f"user-configs: unknown config: {name}")
    return 2


def user_state_main(argv: Sequence[str]) -> int:
    """Converge one user projection: ``menu-bar`` or ``path``."""
    if not argv:
        _error("user-state: a projection name is required")
        return 2
    verb, rest = argv[0], argv[1:]
    if verb == "path":
        return _user_path(rest)
    if verb != "menu-bar":
        _error(f"user-state: unknown projection: {verb}")
        return 2
    parsed = _parse(rest, ("--repo-root",), optional=("--enabled",))
    if parsed is None:
        return 2
    apps = user_state.read_apps(
        cast(
            "Mapping[str, object]",
            jsonio.read(Path(parsed["--repo-root"]) / "src" / "modules" / "apps.json"),
        )
    )
    enabled = _flag(parsed.get("--enabled", "true"))
    user_state.converge_menu_bar(apps, enabled=enabled)
    return 0


def _user_path(argv: Sequence[str]) -> int:
    """Replace the managed portion of the user PATH."""
    parsed = _parse(argv, ("--directories",), optional=("--enabled",))
    if parsed is None:
        return 2
    if not _flag(parsed.get("--enabled", "true")):
        return 0
    user_state.converge_path(
        tuple(parsed["--directories"].split(os.pathsep)), environ=dict(os.environ)
    )
    return 0


def rv_packages_main(argv: Sequence[str]) -> int:
    """Sync the rv project from its lockfile, reporting an unusable root."""
    parsed = _parse(argv, ("--repo-root", "--enabled"), optional=("--rv-exe",))
    if parsed is None:
        return 2
    repo_root = Path(parsed["--repo-root"])
    if not repo_root.is_dir():
        _error(f"rv-packages: RepoRoot does not exist: {repo_root}")
        return 2
    try:
        rv_packages.rv_packages(
            repo_root,
            enabled=_flag(parsed["--enabled"]),
            rv_exe=parsed.get("--rv-exe", ""),
        )
    except rv_packages.RvPackagesError as error:
        _error(str(error))
        return 1
    return 0


def artifacts_main(argv: Sequence[str]) -> int:
    """Converge the pinned model and corpus artifacts by lockfile section."""
    parsed = _parse(argv, ("--repo-root",), optional=("--enabled", "--section"))
    if parsed is None:
        return 2
    repo_root = Path(parsed["--repo-root"])
    if not repo_root.is_dir():
        _error(f"artifacts: RepoRoot does not exist: {repo_root}")
        return 2
    lockfile = artifacts.read_lockfile(repo_root)
    wanted = parsed.get("--section")
    if wanted is not None:
        if wanted not in {artifact.section for artifact in artifacts.SECTIONS}:
            _error(f"artifacts: unknown section: {wanted}")
            return 2
        lockfile = {wanted: lockfile[wanted]} if wanted in lockfile else {}
    user_root = _user_root(os.environ)
    enabled = _flag(parsed.get("--enabled", "true"))
    if enabled and wanted in {None, "qmd"}:
        # WHY: qmd resolves QMD_CONFIG_DIR and INDEX_PATH before its first run,
        # so the roots must exist even when every model is already in place.
        for name in ("config", "state"):
            (user_root / name / "qmd").mkdir(parents=True, exist_ok=True)
    artifacts.converge(user_root, lockfile, enabled=enabled, fetch=artifacts.download)
    return 0


def _profile(environ: Mapping[str, str]) -> Path:
    """Return the profile the ``.local`` shim directory hangs below.

    Raises:
        KeyError: When neither variable names the profile, so the shims never land
            in an invented directory.
    """
    home = environ.get("USERPROFILE") or environ.get("HOME")
    if not home:
        raise KeyError("neither USERPROFILE nor HOME is set, so the profile is unknown")
    return Path(home)


def _user_root(environ: Mapping[str, str]) -> Path:
    """Return the nucleus USER root the artifacts are deployed under."""
    local_app_data = environ.get("LOCALAPPDATA")
    if not local_app_data:
        raise KeyError("LOCALAPPDATA is unset, so the nucleus USER root is unknown")
    return Path(local_app_data) / "nucleus"


"""The entry points this module exposes, keyed by the name an apply passes."""


def camilladsp_service_main(argv: Sequence[str]) -> int:
    """Register or remove the camilladsp supervisor task."""
    parsed = _parse(
        argv, ("--enabled", "--home", "--port", "--log-root", "--state-dir")
    )
    if parsed is None:
        return 2
    home = Path(parsed["--home"])
    user_services.camilladsp_service(
        enabled=_flag(parsed["--enabled"]),
        tasks=_live_tasks(),
        home=home,
        port=int(parsed["--port"]),
        log_file=Path(parsed["--log-root"]) / _CAMILLADSP_LOG,
        state_file=Path(parsed["--state-dir"]) / _CAMILLADSP_STATE,
        wrapper=lambda: _autoconfig_wrapper(home),
    )
    return 0


def _autoconfig_wrapper(home: Path) -> Path:
    """Write the camilladsp supervisor wrapper and return its path.

    The template declares every parameter the task action binds, so the wrapper
    is copied verbatim and the action supplies the values.
    """
    template = (
        log_management.repo_root()
        / "src"
        / "platforms"
        / "Windows"
        / "modules"
        / "scripts"
        / _AUTOCONFIG_TEMPLATE
    )
    target = home / ".config" / "camilladsp" / "bin" / "autoconfig.ps1"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(template.read_text())
    return target


def camilladsp_gui_main(argv: Sequence[str]) -> int:
    """Register or remove the CamillaGUI backend task."""
    parsed = _parse(argv, ("--enabled", "--home"))
    if parsed is None:
        return 2
    user_services.camilladsp_gui_service(
        enabled=_flag(parsed["--enabled"]),
        tasks=_live_tasks(),
        home=Path(parsed["--home"]),
    )
    return 0


def _log_root(parsed: Mapping[str, str], *, system: bool = False) -> Path:
    """Return the log directory, resolving it when no root was passed."""
    declared = parsed.get("--log-root", "")
    root = Path(declared) if declared else log_management.repo_root()
    if system:
        return log_management.system_log_dir(root)
    return log_management.log_dir(root)


def camilladsp_heartbeat_main(argv: Sequence[str]) -> int:
    """Register or remove the heartbeat task and write its stream wrapper."""
    parsed = _parse(
        argv, ("--enabled", "--port"), optional=("--config-file", "--log-root")
    )
    if parsed is None:
        return 2
    home = Path(os.environ.get("USERPROFILE", ""))
    user_services.camilladsp_heartbeat_service(
        enabled=_flag(parsed["--enabled"]),
        tasks=_live_tasks(),
        wrapper=lambda: _heartbeat_wrapper(home, parsed, _log_root(parsed)),
        port=int(parsed["--port"]),
    )
    return 0


def discord_music_rpc_main(argv: Sequence[str]) -> int:
    """Link the app config file and converge its scheduled task."""
    parsed = _parse(argv, ("--enabled",))
    if parsed is None:
        return 2
    user_services.discord_music_rpc(
        enabled=_flag(parsed["--enabled"]),
        tasks=_live_tasks(),
        deploy=lambda: _discord_config_link(),
        on_path=_on_path,
    )
    return 0


def _heartbeat_wrapper(home: Path, parsed: Mapping[str, str], log_root: Path) -> Path:
    """Write the heartbeat wrapper from its template and return its path.

    The template is the single source of the wrapper body, so a token the
    template declares and this mapping omits would survive into the deployed
    script; the assertion in the test suite pins that every token is replaced.
    """
    repo_root = log_management.repo_root()
    template = (
        repo_root
        / "src"
        / "platforms"
        / "Windows"
        / "modules"
        / "scripts"
        / _HEARTBEAT_TEMPLATE
    )
    config = parsed.get("--config-file") or str(
        home / ".config" / "camilladsp" / "configs" / "config.yml"
    )
    target = home / ".config" / "camilladsp" / "bin" / "heartbeat-run.ps1"
    target.parent.mkdir(parents=True, exist_ok=True)
    replacements = (
        (
            "__HANDOVER__",
            str(repo_root / "src" / "scripts" / "lib" / "python-handover.ps1"),
        ),
        ("__REPO_ROOT__", str(repo_root)),
        ("__PORT__", parsed["--port"]),
        ("__STDOUT_LOG__", str(log_root / _HEARTBEAT_LOG / "stdout.log")),
        ("__STDERR_LOG__", str(log_root / _HEARTBEAT_LOG / "stderr.log")),
        ("__CONFIG_FILE__", config),
    )
    text = template.read_text()
    for token, value in replacements:
        text = text.replace(token, value)
    target.write_text(text)
    return target


def _live_tasks() -> user_services.Tasks:
    """Return the scheduling operations, driving the Windows cmdlets by name."""
    return _LiveTasks()


class _LiveTasks:
    """Drive the Windows scheduling cmdlets for :class:`user_services.Tasks`."""

    def existing(self, name: str) -> user_services.TaskState | None:
        """Return the live task's state, or ``None`` when it is not registered."""
        return _task_state(name)

    def unregister(self, name: str) -> None:
        """Remove the registered task ``name``."""
        _task_shell("Unregister-ScheduledTask -TaskName '%s' -Confirm:$false" % name)

    def register(self, name: str, execute: str, argument: str) -> None:
        """Register ``name`` to run ``execute`` with ``argument`` at logon."""
        _task_register(name, execute, argument)

    def restart(self, name: str) -> None:
        """Start the newly registered task ``name``."""
        _task_shell("Start-ScheduledTask -TaskName '%s'" % name)


def _task_state(name: str) -> user_services.TaskState | None:
    """Return the live task's state, or ``None`` when it is not registered."""
    completed = process.run(
        (
            process.executable("powershell"),
            "-NoProfile",
            "-Command",
            "if (Get-ScheduledTask -TaskName '%s' -ErrorAction SilentlyContinue) { 'present' }"
            % name,
        ),
        check=False,
    )
    if completed.returncode != 0 or "present" not in completed.stdout:
        return None
    running = process.run(
        (
            process.executable("powershell"),
            "-NoProfile",
            "-Command",
            "(Get-ScheduledTask -TaskName '%s' -ErrorAction SilentlyContinue).State"
            % name,
        ),
        check=False,
    )
    return user_services.TaskState(running="Running" in running.stdout)


def _task_register(name: str, execute: str, argument: str) -> None:
    """Register one logon task under ``name`` running ``execute``."""
    _task_shell(
        "Register-ScheduledTask -TaskName '%s' -Action (New-ScheduledTaskAction "
        "-Execute '%s' -Argument '%s') -Trigger (New-ScheduledTaskTrigger -AtLogOn) "
        "-Settings (New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries "
        "-DontStopIfGoingOnBatteries -StartWhenAvailable) -Force"
        % (name, execute, argument.replace("'", "''"))
    )


def _task_shell(script: str) -> None:
    """Run one scheduled-task statement, failing when it exits non-zero.

    Raises:
        RuntimeError: When the statement exits non-zero.
    """
    completed = process.run(
        (process.executable("powershell"), "-NoProfile", "-Command", script),
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"task scheduler exited {completed.returncode}: {completed.stderr}"
        )


def _discord_config_link() -> None:
    """Link the app's upstream-named config file to the repository source."""
    config_dir = Path(os.environ.get("LOCALAPPDATA", "")) / "discord-music-rpc"
    config_dir.mkdir(parents=True, exist_ok=True)
    source = user_overlay.resolve_user_config_file(
        "default", "discord-music-rpc", "config.yml", log_management.repo_root()
    )
    config_deploy.deploy_user_writable_symlink(
        "discord-music-rpc",
        "default",
        "discord-music-rpc",
        "config.yml",
        log_management.repo_root(),
        config_dir / "config.yaml",
    )
    del source


def links_main(argv: Sequence[str]) -> int:
    """Converge one declaration's managed symlinks for one user."""
    parsed = _parse(argv, ("--repo-root", "--user", "--enabled", "--label"))
    if parsed is None:
        return 2
    label = parsed["--label"]
    try:
        links = link_declarations.build(
            label, _home(parsed["--user"], parsed["--repo-root"])
        )
    except KeyError:
        _error(f"no link declaration is labelled {label!r}")
        return 2
    except ValueError as error:
        _error(str(error))
        return 1
    if not links and _flag(parsed["--enabled"]):
        _error(f"the {label!r} declaration converges no links for {parsed['--user']}")
        return 1
    try:
        managed_links.converge_links(
            links,
            user=parsed["--user"],
            repo_root=Path(parsed["--repo-root"]),
            label=label,
            enabled=_flag(parsed["--enabled"]),
        )
    except managed_links.LinkError as error:
        _error(str(error))
        return 1
    return 0


def _home(user: str, repo_root: str) -> Path:
    """Return ``user``'s home directory from the registry.

    Raises:
        ValueError: When the registry carries no such user, so a mistyped name
            never converges another user's links.
    """
    for record in _user_records(Path(repo_root)):
        if _text(record, "name") == user:
            return Path(_text(record, "homeDirectory"))
    raise ValueError(f"no user record is named {user!r}")


def superpowers_main(argv: Sequence[str]) -> int:
    """Converge the pinned superpowers plugin checkout and its two links."""
    repo_root, enabled = _common(argv, "superpowers-plugin")
    if repo_root is None:
        return 2
    try:
        superpowers.converge(repo_root, enabled=enabled)
    except superpowers.SuperpowersError as error:
        _error(str(error))
        return 1
    return 0


def skills_main(argv: Sequence[str]) -> int:
    """Link the committed skills, layering any optional extra source on top."""
    parsed = _parse(
        argv,
        ("--repo-root", "--user", "--enabled"),
        optional=("--extra-skills-source",),
    )
    if parsed is None:
        return 2
    extra = parsed.get("--extra-skills-source")
    try:
        skills.committed_skills(
            skills.skills_dir(),
            skills.sources(
                parsed["--user"], Path(parsed["--repo-root"]), (extra,) if extra else ()
            ),
            enabled=_flag(parsed["--enabled"]),
            # WHY the ACL pair: a Windows symlink has no write bit to clear, so
            # delete protection there is a deny entry on the link itself.
            effects=replace(
                skills.default_effects(),
                remove_protection=small.remove_delete_protection,
                set_protection=small.set_delete_protection,
            ),
        )
    except (
        user_overlay.ConfigResolveError,
        skills.SkillsError,
    ) as error:
        _error(str(error))
        return 1
    return 0


def clawhub_skills_main(argv: Sequence[str]) -> int:
    """Install the fetched skills the manifest lists and drop the ones it dropped."""
    parsed = _parse(argv, ("--repo-root", "--user", "--enabled"))
    if parsed is None:
        return 2
    try:
        skills.clawhub_skills(
            skills.skills_dir(),
            skills.manifest_path(parsed["--user"], Path(parsed["--repo-root"])),
            enabled=_flag(parsed["--enabled"]),
        )
    except (
        user_overlay.ConfigResolveError,
        skills.ClawHubError,
    ) as error:
        _error(str(error))
        return 1
    return 0


def app_configs_main(argv: Sequence[str]) -> int:
    """Merge one app's managed keys into every selected user's config."""
    parsed = _parse(argv, ("--repo-root", "--enabled", "--app"), optional=("--host",))
    if parsed is None:
        return 2
    repo_root = Path(parsed["--repo-root"])
    module = _APP_MODULES[parsed["--app"]]
    records = _user_records(repo_root)
    try:
        for record in records:
            app_configs.converge(
                {module: _MANAGE_ALL},
                enabled=_flag(parsed["--enabled"]),
                user=_text(record, "name"),
                home=Path(_text(record, "homeDirectory")),
                repo_root=repo_root,
                host=parsed.get("--host") or "",
            )
    except app_configs.MergeError as error:
        _error(str(error))
        return 1
    return 0


"""The declaration that makes every overlay key managed."""
_MANAGE_ALL: Mapping[str, object] = {}


def app_shim_main(argv: Sequence[str]) -> int:
    """Write or remove the ``nucleus-*`` command shims on the managed PATH.

    The managed bin directory comes from the same lookup the PowerShell original
    used, so the shim location and the PATH projection cannot drift apart.
    """
    repo_root, enabled = _common(argv, "nucleus-app-shim")
    if repo_root is None:
        return 2
    environ = dict(os.environ)
    # WHY outside the convergence's own tolerance: the original resolved the
    # managed bin directory before its ``try``, so an undefined profile was a
    # hard failure rather than the warning a refused shim write was.
    shim_dir = Path(managed_paths.managed_bin_dir("local", environ))
    app_shim.converge(shim_dir, repo_root, enabled=enabled, environ=environ)
    return 0


"""The app each ``--app`` value merges, so the flag never names a free string."""
_APP_MODULES = {"obsidian": "obsidian", "picard": "picard", "rimsort": "rimsort"}


def symlink_manifest_main(argv: Sequence[str]) -> int:
    """Converge every selected user's declared links and record them."""
    parsed = _parse(argv, ("--repo-root", "--enabled"))
    if parsed is None:
        return 2
    repo_root = Path(parsed["--repo-root"])
    enabled = _flag(parsed["--enabled"])
    try:
        for record in _user_records(repo_root):
            home = _text(record, "homeDirectory")
            if not home.strip():
                _warn(
                    f"skipping user {_text(record, 'name')!r} because homeDirectory is missing"
                )
                continue
            manifest = _symlinks(record)
            symlink_manifest.converge(
                Path(home),
                Path(home) / "AppData" / "Local" / "nucleus",
                symlink_manifest.entries(manifest, Path(home)),
                enabled=enabled,
            )
    except symlink_manifest.SymlinkManifestError as error:
        _error(str(error))
        return 1
    return 0


def _symlinks(record: Mapping[str, JSON]) -> tuple[Mapping[str, JSON], ...]:
    """Return the ``symlinks`` entries one user record declares."""
    declared = record.get("symlinks")
    if not isinstance(declared, list):
        return ()
    return tuple(
        cast("Mapping[str, JSON]", entry)
        for entry in cast("list[JSON]", declared)
        if isinstance(entry, Mapping)
    )


def language_list_main(argv: Sequence[str]) -> int:
    """Rewrite the Windows input language list when it differs."""
    parsed = _parse(argv, ("--enabled",))
    if parsed is None:
        return 2
    try:
        language_list.converge(enabled=_flag(parsed["--enabled"]))
    except (RuntimeError, ValueError) as error:
        _error(str(error))
        return 1
    return 0


def safe_delete_main(argv: Sequence[str]) -> int:
    """Deploy or remove the ``rip`` shims and the manifest the filter reads."""
    parsed = _parse(argv, ("--repo-root", "--enabled"))
    if parsed is None:
        return 2
    try:
        safe_delete_shims.converge(
            Path(parsed["--repo-root"]),
            _user_root(os.environ),
            _profile(os.environ),
            enabled=_flag(parsed["--enabled"]),
        )
    except (
        managed_paths.ManagedPathError,
        safe_delete_shims.SafeDeleteError,
    ) as error:
        _error(str(error))
        return 1
    return 0


def shell_profile_main(argv: Sequence[str]) -> int:
    """Write or remove the managed block in the PowerShell profiles."""
    parsed = _parse(argv, ("--repo-root", "--user", "--enabled"))
    if parsed is None:
        return 2
    try:
        shell_profile.converge(
            Path(parsed["--repo-root"]),
            parsed["--user"],
            enabled=_flag(parsed["--enabled"]),
            append=("\\.bun\\bin", "\\.cargo\\bin", "\\.local\\bin"),
            llvm_bin=_llvm_bin(),
        )
    except (OSError, shell_profile.ShellProfileError) as error:
        _error(str(error))
        return 1
    return 0


def _llvm_bin() -> str:
    """Return the LLVM bin directory, which the shared profile splices in."""
    return managed_paths.llvm_bin_dir()


def harness_models_main(argv: Sequence[str]) -> int:
    """Merge the model slots into each harness's config for this host."""
    parsed = _parse(
        argv,
        ("--repo-root", "--host", "--enabled"),
        optional=("--home", "--python", "--master-key-file"),
    )
    if parsed is None:
        return 2
    home = parsed.get("--home")
    python = parsed.get("--python")
    master = parsed.get("--master-key-file")
    try:
        harness_models.converge(
            Path(parsed["--repo-root"]),
            parsed["--host"],
            Path(home) if home else _profile(os.environ),
            enabled=_flag(parsed["--enabled"]),
            # WHY the pin: the Windows apply runs before any POSIX activation step
            # exists, so the harness interpreter is resolved here, not passed in.
            python=Path(python)
            if python
            else Path(managed_paths.harness_python_exe(os.environ)),
            master_key_file=Path(master) if master else None,
        )
    except (
        harness_models.HarnessModelsError,
        managed_paths.ManagedPathError,
        ValueError,
    ) as error:
        _error(str(error))
        return 1
    return 0


def qtpass_main(argv: Sequence[str]) -> int:
    """Write or remove each selected user's QtPass settings in their own hive."""
    parsed = _parse(argv, ("--repo-root", "--enabled"))
    if parsed is None:
        return 2
    repo_root = Path(parsed["--repo-root"])
    try:
        qtpass.converge(
            _user_records(repo_root),
            repo_root,
            enabled=_flag(parsed["--enabled"]),
        )
    except (
        user_overlay.ConfigResolveError,
        qtpass.QtPassError,
        ValueError,
    ) as error:
        _error(str(error))
        return 1
    return 0


def dev_repos_main(argv: Sequence[str]) -> int:
    """Provision every declared development repository below ``~/dev``."""
    parsed = _parse(argv, ("--repo-root", "--user", "--enabled"))
    if parsed is None:
        return 2
    repo_root = Path(parsed["--repo-root"])
    try:
        record = _record(repo_root, parsed["--user"])
        dev_repos.converge(
            Path(_text(record, "homeDirectory")),
            _declared(record, "devRepositories"),
            enabled=_flag(parsed["--enabled"]),
            confine_to_home=True,
            protection=dev_repos.Protection(
                set=small.set_delete_protection,
                clear=small.remove_delete_protection,
            ),
        )
    except (dev_repos.CatalogError, ValueError) as error:
        _error(str(error))
        return 1
    return 0


def cloud_drives_main(argv: Sequence[str]) -> int:
    """Create each user's mount and replica directories and register the tasks."""
    parsed = _parse(argv, ("--repo-root", "--enabled"))
    if parsed is None:
        return 2
    repo_root = Path(parsed["--repo-root"])
    logs = _user_root(os.environ) / "logs"
    try:
        for record in _user_records(repo_root):
            declared = record.get("cloudDrives")
            if not isinstance(declared, Mapping):
                continue
            cloud_drive_catalog.converge(
                Path(_text(record, "homeDirectory")),
                cast("Mapping[str, JSON]", declared),
                repo_root,
                Path(_rclone_dir()),
                logs=logs,
                cloud_drive_dir=_user_root(os.environ) / "cloud-drive",
            )
    except (
        cloud_drive_catalog.CloudDriveError,
        managed_paths.ManagedPathError,
        ValueError,
    ) as error:
        _error(str(error))
        return 1
    return 0


def _rclone_dir() -> str:
    """Return the directory holding ``rclone``, which the wrapper prepends."""
    found = shutil.which("rclone")
    if found is None:
        raise ValueError("rclone not found on PATH; install it and re-apply")
    return str(Path(found).parent)


def _declared(record: Mapping[str, JSON], key: str) -> tuple[Mapping[str, JSON], ...]:
    """Return the object rows one user record declares under ``key``."""
    value = record.get(key)
    if not isinstance(value, list):
        return ()
    return tuple(
        cast("Mapping[str, JSON]", row)
        for row in cast("list[JSON]", value)
        if isinstance(row, Mapping)
    )


def _record(repo_root: Path, user: str) -> Mapping[str, JSON]:
    """Return one user's registry record.

    Raises:
        ValueError: When no record carries that name.
    """
    for record in _user_records(repo_root):
        if _text(record, "name") == user:
            return record
    raise ValueError(f"no user record is named {user!r}")


def libreoffice_main(argv: Sequence[str]) -> int:
    """Merge or remove each user's managed LibreOffice profile entries."""
    parsed = _parse(argv, ("--repo-root", "--enabled"))
    if parsed is None:
        return 2
    try:
        libreoffice.converge(
            _user_records(Path(parsed["--repo-root"])),
            Path(parsed["--repo-root"]),
            enabled=_flag(parsed["--enabled"]),
        )
    except (
        libreoffice.LibreOfficeError,
        user_overlay.ConfigResolveError,
        ValueError,
    ) as error:
        _error(str(error))
        return 1
    return 0


def git_ssh_main(argv: Sequence[str]) -> int:
    """Converge each managed profile's Git and SSH config, then the system scope."""
    parsed = _parse(argv, ("--repo-root", "--host", "--enabled", "--system-drive"))
    if parsed is None:
        return 2
    repo_root = Path(parsed["--repo-root"])
    host = parsed["--host"]
    enabled = _flag(parsed["--enabled"])
    drive = Path(parsed["--system-drive"])
    try:
        git_ssh_config.converge(
            tuple(_text(record, "name") for record in _user_records(repo_root)),
            drive,
            repo_root,
            host,
            enabled=enabled,
        )
        executable = shutil.which("git")
        if executable is None and enabled:
            raise git_ssh_config.GitSshError(
                "git is required for managed Git parity but was not found on PATH"
            )
        if executable is not None:
            git_ssh_config.system_link(
                Path(executable), repo_root, host, enabled=enabled
            )
            if enabled:
                git_ssh_config.enable_agent()
    except (
        git_ssh_config.GitSshError,
        user_overlay.ConfigResolveError,
        ValueError,
    ) as error:
        _error(str(error))
        return 1
    return 0


def hermes_config_main(argv: Sequence[str]) -> int:
    """Converge one user's Hermes profile, its skills, and its autostart.

    The profile's ``.env`` files carry the user's declared secrets, so the step
    binds the identity chain the apply resolved instead of resolving its own.
    """
    parsed = _parse(
        argv,
        (
            "--enabled",
            "--gpg-exe",
            "--host-key-path",
            "--primary-ssh-key-path",
            "--repo-root",
            "--sops-exe",
            "--user",
        ),
    )
    if parsed is None:
        return 2
    repo_root = Path(parsed["--repo-root"])
    if not repo_root.is_dir():
        _error(f"hermes-config: RepoRoot does not exist: {repo_root}")
        return 2
    user = parsed["--user"]
    chain = _chain(parsed, repo_root)

    def decrypt(root: Path, name: str) -> Mapping[str, str]:
        """Decrypt one user's SOPS document into name-to-value pairs."""
        document = chain(root / "src" / "secrets" / "users" / f"{name}.yml")
        return {key: value for key, value in document.items() if isinstance(value, str)}

    try:
        hermes_config.converge(
            _home(user, str(repo_root)),
            repo_root,
            user,
            enabled=_flag(parsed["--enabled"]),
            decrypt=decrypt,
        )
    except (
        hermes_config.HermesError,
        config_deploy.ConfigDeployError,
        user_overlay.ConfigResolveError,
        secrets_decrypt.DecryptError,
        ValueError,
        OSError,
    ) as error:
        _error(str(error))
        return 1
    return 0


def wallpapers_main(argv: Sequence[str]) -> int:
    """Deploy the managed wallpapers and remove every stale one."""
    parsed, repo_root = _jellyfin(argv, "wallpapers", user=True, output=True)
    if parsed is None or repo_root is None:
        return 2
    output = parsed.get("--output-dir")
    user = parsed.get("--user")
    if output is None or user is None:
        _error("wallpapers: --output-dir and --user are required")
        return 2

    def decrypt(blob: Path) -> bytes:
        """Decrypt one wallpaper blob with the identity chain the apply resolved."""
        document = decrypted(
            blob,
            repo_root=repo_root,
            gpg_exe=Path(parsed["--gpg-exe"]),
            host_key_path=Path(parsed["--host-key-path"]),
            sops_exe=Path(parsed["--sops-exe"]),
            primary_ssh_key_path=(
                Path(parsed["--primary-ssh-key-path"])
                if parsed["--primary-ssh-key-path"]
                else None
            ),
        )
        rendered = document.get("data")
        if not isinstance(rendered, str):
            raise ValueError(f"decrypted {blob} carries no data")
        return rendered.encode("latin-1")

    try:
        deployed = wallpapers.sync_inventory(
            repo_root=repo_root,
            users=(user,),
            decrypt=decrypt,
        )
        wallpapers.remove_stale(Path(output), repo_root=repo_root, user=user)
        if deployed is not None:
            print(deployed)
    except (
        wallpapers.WallpaperError,
        user_overlay.ConfigResolveError,
        secrets_decrypt.DecryptError,
        ValueError,
    ) as error:
        _error(str(error))
        return 1
    return 0


def user_registry_main(argv: Sequence[str]) -> int:
    """Assemble the Windows user registry and print it as JSON."""
    parsed = _parse(argv, ("--repo-root",))
    if parsed is None:
        return 2
    return user_registry.main(("--repo-root", parsed["--repo-root"]))


def paths_main(argv: Sequence[str]) -> int:
    """Print one managed path, or resolve one executable name.

    The apply needs both as values before it can call anything else, so this
    answers a query rather than converging state.
    """
    parsed = _parse(argv, ("--name",), optional=("--candidate", "--component"))
    if parsed is None:
        return 2
    candidates = tuple(_repeated(argv, "--candidate"))
    try:
        match parsed["--name"]:
            case "user-root":
                print(managed_paths.user_root(os.environ))
            case "managed-bin":
                component = parsed.get("--component")
                if component is None:
                    _error("--name managed-bin needs --component")
                    return 2
                print(managed_paths.managed_bin_dir(component, os.environ))
            case "scoop-shims":
                print(managed_paths.scoop_shims_dir(os.environ))
            case "llvm-bin":
                print(managed_paths.llvm_bin_dir())
            case "harness-python":
                print(managed_paths.harness_python_exe(os.environ))
            case "executable":
                print(executable.resolve(candidates[0], candidates[1:]))
            case other:
                _error(f"unknown path: {other}")
                return 2
    except (managed_paths.ManagedPathError, executable.ExecutableError) as failure:
        _error(str(failure))
        return 1
    return 0


def service_health_main(argv: Sequence[str]) -> int:
    """Clear every service health record, or report one instance."""
    parsed = _parse(argv, (), optional=("--instance",))
    if parsed is None:
        return 2
    instance = parsed.get("--instance")
    if instance is None:
        health_records.clear_all()
        return 0
    print(health_records.status(instance))
    return 0


def managed_services_main(argv: Sequence[str]) -> int:
    """Clear or repair the registry's service enable gates for one host."""
    parsed = _parse(
        argv, ("--registry-path", "--host", "--name"), optional=("--targets",)
    )
    if parsed is None:
        return 2
    registry_path = Path(parsed["--registry-path"])
    host = parsed["--host"]
    try:
        match parsed["--name"]:
            case "clear":
                cleared = managed_services.enable_managed_service_set(
                    registry_path, host
                )
                for target in cleared:
                    print(target)
            case "repair":
                declared = parsed.get("--targets", "")
                targets = tuple(part for part in declared.split(",") if part)
                managed_services.repair_managed_service_set(
                    registry_path, host, targets
                )
            case other:
                _error(f"unknown managed-services step: {other}")
                return 2
    except managed_services.ManagedServiceError as failure:
        _error(str(failure))
        return 1
    return 0


"""The verbs ``health_main`` accepts, each mapping to one record operation."""
_HEALTH_VERBS = (
    "boot-id",
    "clear",
    "is-blocked",
    "field",
    "record-run",
    "record-success",
    "record-live",
    "set-blocked",
    "state-file",
)


def health_main(argv: Sequence[str]) -> int:
    """Answer one service health question, or record one transition.

    The POSIX activation scripts ask these through this dispatch instead of
    sourcing a shell library, so there is one implementation of the record format
    on every host.
    """
    parsed = _parse(
        argv,
        ("--verb", "--instance"),
        optional=("--class", "--field", "--remedy"),
    )
    if parsed is None:
        return 2
    verb = parsed["--verb"]
    instance = parsed["--instance"]
    if verb not in _HEALTH_VERBS:
        _error(f"unknown health verb {verb!r}")
        return 2
    match verb:
        case "is-blocked":
            return 0 if health_records.is_blocked(instance) else 1
        case "field":
            print(health_records.field(instance, parsed["--field"]))
            return 0
        case "record-run":
            health_records.add_restart(instance, "supervisor")
            return 0
        case "record-success":
            health_records.set_success(instance)
            return 0
        case "record-live":
            health_records.set_field(instance, "lastLive", health_records.boot_id())
            return 0
        case "boot-id":
            print(health_records.boot_id())
            return 0
        case "clear":
            health_records.clear(instance)
            return 0
        case "state-file":
            print(health_records.state_file(instance))
            return 0
        case "set-blocked":
            health_records.set_blocked(instance, parsed["--class"], parsed["--remedy"])
            return 0
        case _:  # pragma: no cover - the membership test above is exhaustive
            return 2


def watchdog_main(argv: Sequence[str]) -> int:
    """Run the service watchdog once, or forever, on whichever host calls it."""
    parsed = _parse(argv, (), optional=("--oneshot", "--scope"))
    if parsed is None:
        return 2
    try:
        return watchdog.run(
            oneshot=_flag(parsed.get("--oneshot", "false")),
            scope=parsed.get("--scope"),
        )
    except watchdog.WatchdogError as cause:
        _error(str(cause))
        return 1


def setup_misc_main(argv: Sequence[str]) -> int:
    """Create the dev root and install the prek hooks of a declared repository."""
    parsed = _parse(
        argv, ("--home", "--enabled"), optional=("--repository", "--prek-exe")
    )
    if parsed is None:
        return 2
    try:
        setup_misc.dev_directory(
            Path(parsed["--home"]), enabled=_flag(parsed["--enabled"])
        )
        repository = parsed.get("--repository")
        if repository is not None:
            setup_misc.prek_hook(
                Path(repository),
                executable=parsed.get("--prek-exe"),
                exists=_exists,
                run=_prek_run,
            )
    except setup_misc.SetupError as error:
        _error(str(error))
        return 1
    return 0


def _exists(path: str | Path) -> bool:
    """Answer whether ``path`` is present."""
    return Path(path).exists()


def _prek_run(
    program: str, arguments: tuple[str, ...], cwd: str | Path
) -> setup_misc._Result:
    """Run one prek invocation from ``cwd`` and answer its status."""
    completed = process.run((program, *arguments), cwd=Path(cwd), check=False)
    return setup_misc._Result(ok=completed.ok, returncode=completed.returncode)


def editors_main(argv: Sequence[str]) -> int:
    """Converge every managed editor surface from one named flag."""
    parsed = _parse(
        argv,
        ("--repo-root",),
        optional=(
            "--enabled",
            "--username",
            "--vscode-config",
            "--vscode-extensions",
            "--cursor-extensions",
            "--vscode-settings",
            "--vscode-trust",
            "--pi-trust",
        ),
    )
    if parsed is None:
        return 2
    repo_root = Path(parsed["--repo-root"])
    if not repo_root.is_dir():
        _error(f"editors: RepoRoot does not exist: {repo_root}")
        return 2
    enabled = _flag(parsed.get("--enabled", "true"))
    try:
        if _flag(parsed.get("--vscode-config", "false")):
            vscode_config.sync_vscode_config(
                repo_root=repo_root,
                enabled=enabled,
                username=parsed.get("--username"),
            )
        if _flag(parsed.get("--vscode-extensions", "false")):
            vscode_extension_manifest.sync_vscode_extension_manifest(
                repo_root=repo_root, enabled=enabled
            )
        if _flag(parsed.get("--cursor-extensions", "false")):
            cursor_manifest.sync_cursor_extension_manifest(
                repo_root=repo_root, enabled=enabled
            )
        if _flag(parsed.get("--vscode-settings", "false")):
            vscode_setting_manifest.sync_vscode_setting_manifest(enabled=enabled)
        if _flag(parsed.get("--vscode-trust", "false")):
            vscode_trust.set_vscode_workspace_trust(
                repo_root=repo_root, enabled=enabled
            )
        if _flag(parsed.get("--pi-trust", "false")):
            pi_trust.set_pi_project_trust(repo_root=repo_root, enabled=enabled)
    except (
        vscode_config.VSCodeConfigError,
        vscode_extension_manifest.ExtensionManifestError,
        vscode_setting_manifest.VSCodeSettingManifestError,
        ValueError,
        OSError,
    ) as error:
        _error(str(error))
        return 1
    return 0


def setup_main(argv: Sequence[str]) -> int:
    """Run the provisioning step ``--name`` selects, in the apply's order."""
    parsed = _parse(
        argv,
        ("--name", "--repo-root"),
        optional=("--user", "--lockfile-path"),
    )
    if parsed is None:
        return 2
    repo_root = Path(parsed["--repo-root"])
    if not repo_root.is_dir():
        _error(f"setup: RepoRoot does not exist: {repo_root}")
        return 2
    lockfile = parsed.get("--lockfile-path")
    try:
        match parsed["--name"]:
            case "rustup":
                setup_rustup.setup_rustup(
                    user=parsed.get("--user"), repo_root=repo_root
                )
            case "scoop":
                setup_scoop.setup_scoop(repo_root=repo_root)
            case "cargo-binstall":
                setup_cargo_binstall.setup_cargo_binstall(repo_root=repo_root)
            case "bun":
                setup_bun.setup_bun(repo_root=repo_root)
            case "pi":
                setup_pi.setup_pi(repo_root=repo_root)
            case "uv":
                setup_uv.setup_uv(repo_root=repo_root)
            case "harness-python":
                setup_harness_python.setup_harness_python(
                    lockfile_path=Path(lockfile) if lockfile is not None else None
                )
            case "pwsh-modules":
                _pwsh_modules(lockfile)
            case "camilladsp":
                setup_camilla.install_dsp(repo_root=repo_root)
            case "camillagui":
                setup_camilla.install_gui(repo_root=repo_root)
            case "source-builds":
                setup_source_build.setup_source_build(repo_root=repo_root)
            case _:
                _error(f"setup: unknown step: {parsed['--name']}")
                return 2
    except (
        setup_pi.PiSetupError,
        setup_harness_python.HarnessPythonSetupError,
        pwsh_module_removal.PwshModuleRemovalError,
        ValueError,
        OSError,
    ) as error:
        _error(str(error))
        return 1
    return 0


def _pwsh_modules(lockfile: str | None) -> None:
    """Install every PSGallery module the lockfile pins."""
    del lockfile
    pwsh_module_removal.invoke_powershell_module_setup()


def secrets_main(argv: Sequence[str]) -> int:
    """Run the secret step ``--name`` selects: register, sync, remove, or verify."""
    parsed = _parse(argv, ("--repo-root", "--name"), optional=_SECRET_ARGUMENTS)
    if parsed is None:
        return 2
    repo_root = Path(parsed["--repo-root"])
    if not repo_root.is_dir():
        _error(f"secrets: RepoRoot does not exist: {repo_root}")
        return 2
    name = parsed["--name"]
    required = _SECRET_STEP_ARGUMENTS.get(name)
    if required is None:
        _error(f"secrets: unknown step: {name}")
        return 2
    missing = [flag for flag in required if flag not in parsed]
    if missing:
        _error(f"secrets: {name} needs {', '.join(missing)}")
        return 2
    try:
        match name:
            case "register-host-key":
                secrets_host_age_key.register_host_age_key(
                    machine_ssh_host_key_pub_path=Path(parsed["--host-key-pub-path"]),
                    sops_exe=Path(parsed["--sops-exe"]),
                    sops_yaml_path=Path(parsed["--sops-yaml-path"]),
                    secrets_dir=Path(parsed["--secrets-dir"]),
                    repo_root=repo_root,
                )
            case "remove-managed":
                secrets_management.remove_managed_secret(
                    users=tuple(part for part in parsed["--users"].split(",") if part)
                )
            case "sync-user":
                fallback = parsed.get("--ssh-key-fallback-path", "")
                secrets_management.sync_user_secret(
                    gpg_exe=Path(parsed["--gpg-exe"]),
                    host_key_path=Path(parsed["--host-key-path"]),
                    repo_root=repo_root,
                    run=_runner,
                    sops_exe=Path(parsed["--sops-exe"]),
                    username=parsed["--user"],
                    ssh_key_fallback_path=Path(fallback) if fallback else None,
                )
            case _:
                secrets_verification.verify_secrets(
                    gpg_exe=Path(parsed["--gpg-exe"]),
                    host_key_path=Path(parsed["--host-key-path"]),
                    repo_root=repo_root,
                    secrets_dir=Path(parsed["--secrets-dir"]),
                    ssh_keygen_exe=Path(parsed["--ssh-keygen-exe"]),
                    username=parsed["--user"],
                )
    except (
        secrets_decrypt.DecryptError,
        secrets_host_age_key.HostAgeKeyError,
        secrets_management.SecretManagementError,
        secrets_verification.SecretVerificationError,
        KeyError,
        ValueError,
        OSError,
    ) as error:
        _error(str(error))
        return 1
    return 0


"""The arguments any ``secrets`` step may carry after ``--repo-root`` and ``--name``."""
_SECRET_ARGUMENTS = (
    "--gpg-exe",
    "--host-key-path",
    "--host-key-pub-path",
    "--secrets-dir",
    "--sops-exe",
    "--sops-yaml-path",
    "--ssh-key-fallback-path",
    "--ssh-keygen-exe",
    "--user",
    "--users",
)

"""The arguments each ``secrets`` step requires, keyed by step name."""
_SECRET_STEP_ARGUMENTS = {
    "register-host-key": (
        "--host-key-pub-path",
        "--secrets-dir",
        "--sops-exe",
        "--sops-yaml-path",
    ),
    "remove-managed": ("--users",),
    "sync-user": ("--gpg-exe", "--host-key-path", "--sops-exe", "--user"),
    "verify": (
        "--gpg-exe",
        "--host-key-path",
        "--secrets-dir",
        "--ssh-keygen-exe",
        "--user",
    ),
}


def misc_main(argv: Sequence[str]) -> int:
    """Run the residual helper ``--name`` selects."""
    parsed = _parse(
        argv,
        ("--name",),
        optional=("--user-home", "--enabled", "--catalog", "--dry-run"),
    )
    if parsed is None:
        return 2
    try:
        match parsed["--name"]:
            case "hub":
                home = parsed.get("--user-home")
                if home is None:
                    _error("misc: --user-home is required for the hub")
                    return 2
                misc.create_hub(
                    Path(home), dry_run=_flag(parsed.get("--dry-run", "false"))
                )
            case "archiving":
                if not misc.check_archiving_stack():
                    return 1
            case "key-specs":
                catalog = parsed.get("--catalog")
                if catalog is None:
                    _error("misc: --catalog is required for the key specs")
                    return 2
                for spec in misc.litellm_key_specs(Path(catalog)):
                    print(f"{spec.name}\t{spec.env_var}")
            case _:
                _error(f"misc: unknown helper: {parsed['--name']}")
                return 2
    except (misc.MiscError, KeyError, ValueError, OSError) as error:
        _error(str(error))
        return 1
    return 0


"""Every service name this module dispatches to its own main."""
_ENTRY_POINTS = {
    "agent-host-shell": agent_host_shell_main,
    "artifacts": artifacts_main,
    "caddy": caddy_main,
    "cloud-drives": cloud_drives_main,
    "dev-repos": dev_repos_main,
    "app-configs": app_configs_main,
    "agents-skill-manifest": skills_main,
    "clawhub-skill-manifest": clawhub_skills_main,
    "caddy-ca": caddy_ca_main,
    "camilladsp-gui": camilladsp_gui_main,
    "camilladsp-heartbeat": camilladsp_heartbeat_main,
    "camilladsp-service": camilladsp_service_main,
    "discord-music-rpc": discord_music_rpc_main,
    "editors": editors_main,
    "ensure-log-dir": ensure_log_dir_main,
    "jellyfin-accounts": jellyfin_accounts_main,
    "git-ssh": git_ssh_main,
    "hermes-config": hermes_config_main,
    "harness-models": harness_models_main,
    "input-language": language_list_main,
    "jellyfin-libraries": jellyfin_libraries_main,
    "libreoffice": libreoffice_main,
    "links": links_main,
    "litellm": litellm_main,
    "nucleus-app-shim": app_shim_main,
    "openssh": openssh_main,
    "paths": paths_main,
    "post-apply": post_apply_main,
    "safe-delete": safe_delete_main,
    "secrets": secrets_main,
    "service-health": service_health_main,
    "postgres": postgres_main,
    "power-policy": power_policy_main,
    "rdp": rdp_main,
    "redis": redis_main,
    "replica-task": replica_task_main,
    "rv-packages": rv_packages_main,
    "setup": setup_main,
    "setup-misc": setup_misc_main,
    "shell-profile": shell_profile_main,
    "ssh-host-key": ssh_host_key_main,
    "steamcmd": steamcmd_main,
    "superpowers-plugin": superpowers_main,
    "symlink-manifest": symlink_manifest_main,
    "terminal-activation": terminal_activation_main,
    "user-configs": user_configs_main,
    "user-registry": user_registry_main,
    "user-state": user_state_main,
    "health": health_main,
    "watchdog": watchdog_main,
    "managed-services": managed_services_main,
    "misc": misc_main,
    "wifi-mac": wifi_mac_main,
    "wallpapers": wallpapers_main,
    "winget-configuration": winget_configuration_main,
    "winget-dsc": winget_dsc_main,
}
