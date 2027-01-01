"""Convergence entry points the Windows host apply invokes.

Each function receives the arguments the DSC handover passes for that step and
delegates the work to the module named in its body.
"""

import os
import shutil
import time
import zipfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import cast

from nucleus.core import (
    dev_repos,
    harness_models,
    jsonio,
    output,
    process,
    rv_packages,
    skills,
    stream,
    user_overlay,
    users,
)
from nucleus.core.command import command_argv
from nucleus.core.jsonio import JSON
from nucleus.dsc import apply as dsc_apply
from nucleus.dsc import convert as dsc_convert
from nucleus_apply import jellyfin_accounts, jellyfin_libraries, setup_misc
from nucleus_integrations import autostart, menu_bar
from nucleus_svc import (
    console,
    context,
    health_cli,
    health_records,
    log_management,
    registry,
    watchdog_cli,
)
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
    language_list,
    libreoffice,
    link_declarations,
    managed_links,
    managed_paths,
    managed_services,
    misc,
    post_apply,
    privilege,
    pwsh_module_removal,
    qtpass,
    safe_delete_shims,
    scheduled_tasks,
    setup_bun,
    setup_camilla,
    setup_cargo_binstall,
    setup_harness_python,
    setup_pi,
    setup_rustup,
    setup_scoop,
    setup_source_build,
    setup_uv,
    shell_profile,
    small,
    steamcmd,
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
    "camilladsp_gui_main",
    "camilladsp_heartbeat_main",
    "camilladsp_service_main",
    "cloud_drives_main",
    "dev_repos_main",
    "discord_music_rpc_main",
    "ensure_log_dir_main",
    "jellyfin_accounts_main",
    "jellyfin_libraries_main",
    "jellyfin_password_reset",
    "jellyfin_pin_reader",
    "language_list_main",
    "libreoffice_main",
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
    "wallpapers_main",
    "wifi_mac_main",
    "winget_configuration_main",
)


"""The command name every line reports under."""
_COMMAND = "system services"

"""The log file the camilladsp supervisor writes."""
_CAMILLADSP_LOG = "camilladsp/combined.log"

"""The statefile camilladsp and the heartbeat share."""
_CAMILLADSP_STATE = "statefile.yml"

"""The user log directory the heartbeat streams are written under."""
_HEARTBEAT_LOG = "camilladsp-heartbeat"

"""The Windows system directory, where the posture binaries live."""
_SYSTEM_ROOT = Path("C:/Windows")

"""The host whose keyed fields the user registry resolves."""
_HOST = "Windows"

"""The Jellyfin directory below the Windows ProgramData root."""
_JELLYFIN = "Jellyfin"

"""The assembled registry's last key, which names a user instead of holding one."""
_PRIMARY_USER = "primaryUser"


def _program_data() -> Path:
    """Return the machine-wide program data directory from ``PROGRAMDATA``."""
    return managed_paths.host_path(managed_paths.program_data(os.environ))


def redis_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Converge the Redis service from ``--repo-root`` and ``--enabled``."""
    repo_root, enabled = _common(argv, "redis")
    if repo_root is None:
        return 2
    system_services.sync_redis_service(
        repo_root, _program_data(), enabled=enabled, report=report, stage=stage
    )
    return 0


def postgres_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Converge the PostgreSQL service from ``--repo-root`` and ``--enabled``."""
    repo_root, enabled = _common(argv, "postgres")
    if repo_root is None:
        return 2
    system_services.sync_postgres_service(
        repo_root, _program_data(), enabled=enabled, report=report, stage=stage
    )
    return 0


def litellm_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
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
        _program_data(),
        enabled=_flag(parsed["--enabled"]),
        secrets_dir=Path(parsed["--secrets-dir"]),
        secrets_file=repo_root / "src" / "nucleus" / "environment" / "env-secrets.json",
        decrypt=_chain(parsed, repo_root, report=report, stage=stage),
        report=report,
        stage=stage,
    )
    return 0


def _error(message: str) -> None:
    """Report one failing line under this module's command name."""
    jellyfin_accounts.report(_COMMAND, output.Level.ERROR, message)


def _warn(message: str) -> None:
    """Report one skipping line under this module's command name."""
    jellyfin_accounts.report(_COMMAND, output.Level.WARNING, message)


def _runner(
    argv: Sequence[str],
    env: Mapping[str, str],
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> process.Completed:
    """Run one decryption command hidden with the environment the chain resolved."""
    resolved = dict(env)
    unset = tuple(name for name in os.environ if name not in resolved)
    return stream.run(
        argv,
        display=stream.Display.HIDDEN,
        label=_COMMAND,
        reason=stream.HiddenReason.SECRET,
        env=resolved,
        unset_env=unset,
        check=False,
        report=report,
        stage=stage,
    )


def decrypted(
    path: Path,
    *,
    repo_root: Path,
    gpg_exe: Path,
    host_key_path: Path,
    sops_exe: Path,
    primary_ssh_key_path: Path | None,
    report: stream.Report | None = None,
    stage: str = "rebuild",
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
        run=lambda argv, env: _runner(argv, env, report=report, stage=stage),
        primary_ssh_key_path=primary_ssh_key_path,
        report=report,
        stage=stage,
    )
    if not isinstance(data, Mapping):
        raise TypeError(f"decrypted {path} is not a mapping")
    return cast("Mapping[str, JSON]", data)


def _chain(
    parsed: Mapping[str, str],
    repo_root: Path,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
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
        report=report,
        stage=stage,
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


def _integer(raw: str, *, command: str, flag: str) -> int | None:
    """Return ``raw`` as an integer, reporting one usage error otherwise."""
    try:
        return int(raw)
    except ValueError:
        _error(f"{command}: {flag} must be an integer: {raw!r}")
        return None


def _parse(
    argv: Sequence[str],
    names: tuple[str, ...],
    *,
    optional: tuple[str, ...] = (),
    switches: tuple[str, ...] = (),
) -> dict[str, str] | None:
    """Return ``name -> value`` for ``--name value`` pairs, or ``None`` on misuse.

    Flags in ``switches`` are bare: they record an empty string and never
    consume the token that follows them.
    """
    found: dict[str, str] = {}
    index = 0
    while index < len(argv):
        token = argv[index]
        if token in switches:
            found[token] = ""
            index += 1
            continue
        if token not in names and token not in optional:
            _error(f"unknown argument: {token}")
            return None
        if index + 1 >= len(argv) or argv[index + 1] in switches:
            _error(f"{token} requires a value")
            return None
        found[token] = argv[index + 1]
        index += 2
    missing = [name for name in names if name not in found]
    if missing:
        _error(f"missing required argument: {', '.join(missing)}")
        return None
    return found


def run(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Dispatch on ``argv[0]``, which names the service to converge.

    Raises:
        ValueError: When the name matches no entry point.
    """
    if not argv:
        _error("a service name is required as the first argument")
        return 2
    if argv[0] == "autostart":
        return autostart.main(argv[1:], report=report, stage=stage)
    if argv[0] == "menu-bar":
        return menu_bar.main(argv[1:], report=report, stage=stage)
    target = _ENTRY_POINTS.get(argv[0])
    if target is None:
        _error(f"unknown service: {argv[0]}")
        return 2
    return target(argv[1:], report=report, stage=stage)


def caddy_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Converge the Caddy TLS ingress from ``--repo-root`` and ``--enabled``."""
    repo_root, enabled = _common(argv, "caddy")
    if repo_root is None:
        return 2
    caddy_service.sync_caddy_service(
        repo_root, _program_data(), enabled=enabled, report=report, stage=stage
    )
    return 0


def caddy_ca_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Trust the local Caddy CA from ``--repo-root`` and ``--enabled``."""
    repo_root, enabled = _common(argv, "caddy-ca")
    if repo_root is None:
        return 2
    system_posture.trust_caddy_local_ca(
        repo_root, enabled=enabled, report=report, stage=stage
    )
    return 0


def openssh_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Converge the OpenSSH Server role from ``--enabled``."""
    parsed = _parse(argv, ("--enabled",))
    if parsed is None:
        return 2
    system_posture.openssh_server(
        _program_data(), enabled=_flag(parsed["--enabled"]), report=report, stage=stage
    )
    return 0


def power_policy_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Converge the host power policy from ``--enabled``."""
    parsed = _parse(argv, ("--enabled",))
    if parsed is None:
        return 2
    system_posture.power_policy(
        _SYSTEM_ROOT, enabled=_flag(parsed["--enabled"]), report=report, stage=stage
    )
    return 0


def wifi_mac_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Converge Wi-Fi MAC randomization from ``--enabled``."""
    parsed = _parse(argv, ("--enabled",))
    if parsed is None:
        return 2
    system_posture.wifi_mac_randomization(
        enabled=_flag(parsed["--enabled"]), report=report, stage=stage
    )
    return 0


def rdp_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Converge Remote Desktop from ``--enabled``."""
    parsed = _parse(argv, ("--enabled",))
    if parsed is None:
        return 2
    system_keys.windows_rdp(
        enabled=_flag(parsed["--enabled"]), report=report, stage=stage
    )
    return 0


def ssh_host_key_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Make sure the SSH host key exists, generating it when absent."""
    parsed = _parse(argv, ("--key-path", "--timeout-seconds"))
    if parsed is None:
        return 2
    timeout = _integer(
        parsed["--timeout-seconds"],
        command="ssh-host-key",
        flag="--timeout-seconds",
    )
    if timeout is None:
        return 2
    try:
        system_keys.initialize_ssh_host_key(
            Path(parsed["--key-path"]),
            timeout_seconds=timeout,
            present=None,
            report=report,
            stage=stage,
        )
    except (OSError, TypeError, ValueError) as error:
        _error(str(error))
        return 1
    return 0


def ensure_log_dir_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Create every declared log directory below ``--services-json``."""
    parsed = _parse(argv, ("--services-json", "--repo-root"))
    if parsed is None:
        return 2
    system_misc.ensure_log_dir(
        Path(parsed["--services-json"]), Path(parsed["--repo-root"])
    )
    return 0


def agent_host_shell_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Write the agent-host shell wrapper into program data."""
    parsed = _parse(argv, ("--program-data",))
    if parsed is None:
        return 2
    system_misc.agent_host_shell(Path(parsed["--program-data"]))
    return 0


def replica_task_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Register or remove the replica-sync scheduled task."""
    repo_root, enabled = _common(argv, "replica-task")
    if repo_root is None:
        return 2
    try:
        system_misc.replica_sync_scheduled_task(
            repo_root, enabled=enabled, report=report, stage=stage
        )
    except scheduled_tasks.ScheduledTaskError as error:
        _error(str(error))
        return 1
    return 0


def steamcmd_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Provision SteamCMD for the users named by repeated ``--user name=home``."""
    parsed = _parse(
        argv, ("--enabled", "--repo-root", "--host-key", "--download", "--user")
    )
    if parsed is None:
        return 2
    try:
        users = tuple(_steam_user(raw) for raw in _repeated(argv, "--user"))
    except ValueError as error:
        _error(f"steamcmd: {error}")
        return 2
    try:
        steamcmd.provision_steamcmd(
            users,
            Path(parsed["--repo-root"]),
            enabled=_flag(parsed["--enabled"]),
            host_key=parsed["--host-key"],
            download=Path(parsed["--download"]),
        )
    except (
        user_overlay.ConfigResolveError,
        zipfile.BadZipFile,
        OSError,
        TypeError,
        ValueError,
    ) as error:
        _error(str(error))
        return 1
    return 0


def _steam_user(raw: str) -> steamcmd.SteamCmdUser:
    """Parse one ``name=home`` pair into the record the provisioner takes.

    Raises:
        ValueError: When the pair carries no ``=`` separator.
    """
    name, separator, home = raw.partition("=")
    if not separator:
        raise ValueError(f"--user expects name=home, got {raw!r}")
    return steamcmd.SteamCmdUser(username=name, home=Path(home))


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


def winget_configuration_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Render the DSC configuration from ``--config-path``, wallpaper, and roots."""
    parsed = _parse(
        argv,
        (
            "--config-path",
            "--wallpaper-path",
            "--existing-wallpaper",
            "--repo-root",
            "--user-root",
            "--temp-dir",
            "--fallback-wallpaper",
        ),
    )
    if parsed is None:
        return 2
    dsc_apply.apply_configuration(
        Path(parsed["--config-path"]),
        wallpaper_path=parsed["--wallpaper-path"],
        existing_wallpaper=parsed["--existing-wallpaper"],
        repo_root=parsed["--repo-root"],
        user_root=parsed["--user-root"],
        temp_dir=Path(parsed["--temp-dir"]),
        fallback_wallpaper=Path(parsed["--fallback-wallpaper"]),
        report=report,
        stage=stage,
    )
    return 0


def jellyfin_accounts_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Converge the declared Jellyfin accounts."""
    parsed, repo_root = _jellyfin(argv, "jellyfin-accounts")
    if parsed is None or repo_root is None:
        return 2
    server = jellyfin_accounts.Server(base_url=_jellyfin_base(repo_root, parsed))
    try:
        records = _user_records(repo_root)
    except (users.RegistryError, OSError, ValueError) as error:
        _error(str(error))
        return 1
    accounts = jellyfin_accounts.accounts(
        records,
        repo_root,
        decrypt=_chain(parsed, repo_root, report=report, stage=stage),
    )
    jellyfin_accounts.sync_accounts(
        server, accounts, wait=time.sleep, reset=jellyfin_password_reset()
    )
    return 0


def jellyfin_libraries_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Converge the declared Jellyfin libraries."""
    parsed, repo_root = _jellyfin(argv, "jellyfin-libraries")
    if parsed is None or repo_root is None:
        return 2
    server = jellyfin_accounts.Server(base_url=_jellyfin_base(repo_root, parsed))
    try:
        records = _user_records(repo_root)
    except (users.RegistryError, OSError, ValueError) as error:
        _error(str(error))
        return 1
    declared, credentials = jellyfin_libraries.libraries(
        records,
        repo_root,
        decrypt=_chain(parsed, repo_root, report=report, stage=stage),
    )
    jellyfin_libraries.provision_libraries(
        server,
        declared,
        credentials,
        wait=time.sleep,
        reset=jellyfin_password_reset(),
    )
    return 0


def jellyfin_password_reset() -> jellyfin_accounts.PasswordReset:
    """Return the Windows Jellyfin data root and its PIN reader."""
    root = _program_data() / _JELLYFIN
    return jellyfin_accounts.PasswordReset(
        reader=jellyfin_pin_reader(root), roots=(root,)
    )


def jellyfin_pin_reader(root: Path) -> Callable[[Path], Mapping[str, JSON]]:
    """Return the reader that accepts PIN files only below ``root``.

    The Windows apply runs elevated, so the reader opens the file directly.
    """

    def read(path: Path) -> Mapping[str, JSON]:
        """Return the parsed pin object at ``path``."""
        if not jellyfin_accounts.within(path, (root,)):
            raise ValueError(f"{path} is outside the Jellyfin data directory {root}")
        return jellyfin_accounts.pin_mapping(_read_pin_text(path), path)

    return read


def _read_pin_text(path: Path) -> str:
    """Return the text of ``path`` directly."""
    return path.read_text(encoding="utf-8")


def _jellyfin_base(repo_root: Path, parsed: Mapping[str, str]) -> str:
    """Return the declared base URL, or the one services.json names."""
    declared = parsed.get("--base-url", "")
    if declared:
        return declared
    services = jsonio.read(repo_root / "src" / "nucleus_svc" / "services.json")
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
    """Return the string at ``key``, failing when the record does not carry one.

    Raises:
        TypeError: When the field is absent or is not a string.
        ValueError: When the field is a nested object rather than a string.
    """
    field = _member(value, key)
    if field is not None:
        raise ValueError(f"record field {key!r} must be a string, not an object")
    inner = (
        cast("Mapping[str, JSON]", value).get(key)
        if isinstance(value, Mapping)
        else None
    )
    if not isinstance(inner, str):
        raise TypeError(f"record is missing the string field {key!r}")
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
    registry = users.assemble(repo_root, _HOST)
    records: list[Mapping[str, JSON]] = []
    for name, entry in registry.items():
        if name == _PRIMARY_USER:
            continue
        # WHY the cast: the assembly projects every user through one fixed
        # object shape, so each entry is an object and the alias's loss of its
        # type arguments is all that stands between it and the record.
        records.append({"name": name, **cast("Mapping[str, JSON]", entry)})
    return tuple(records)


def post_apply_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Run the post-apply steps, failing this entry when one of them failed.

    The service verification is the warn-only exception, as it is neither named
    nor status-changing.
    """
    parsed = _parse(argv, ("--repo-root",), switches=_POST_APPLY_FLAGS)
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
    failed = post_apply.post_apply(
        repo_root,
        options=options,
        run=lambda step, root: _run_step(step, root, report=report, stage=stage),
        available=_on_path,
        gc=lambda root: _collect(root, report=report, stage=stage),
    )
    # WHY the names gate the status: each failed step already reported its own
    # cause, so this entry owes the apply a failure instead of answering zero.
    if failed:
        return 1
    return 0


def _run_post_apply_child(
    argv: tuple[str, ...], *, report: stream.Report | None, stage: str
) -> process.Completed:
    """Run one nucleus post-apply child through the shared report under its own label."""
    return stream.run(
        argv,
        display=stream.Display.LIVE,
        label="",
        merge=True,
        check=False,
        report=report,
        stage=stage,
    )


def _run_step(
    step: str,
    repo_root: Path,
    *,
    report: stream.Report | None = None,
    stage: str = "post-apply",
) -> bool:
    """Perform one named post-apply step through the nucleus command it maps to.

    Raises:
        RuntimeError: When the step has no registered command.
    """
    command = _POST_APPLY_STEPS.get(step)
    if command is None:
        raise RuntimeError(f"post-apply: no command registered for step {step!r}")
    completed = _run_post_apply_child(
        command_argv(repo_root / "src", *command),
        report=report,
        stage=stage,
    )
    return completed.ok


def _on_path(program: str) -> bool:
    """Answer whether ``program`` is on the path."""
    return (
        shutil.which(f"{program}.exe") is not None or shutil.which(program) is not None
    )


def _collect(
    repo_root: Path,
    *,
    report: stream.Report | None = None,
    stage: str = "post-apply",
) -> int:
    """Run the garbage collector through its nucleus command."""
    return _run_post_apply_child(
        command_argv(repo_root / "src", "gc"),
        report=report,
        stage=stage,
    ).returncode


def winget_dsc_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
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
    dsc_convert.convert(
        Path(parsed["--config-path"]),
        Path(parsed["--lockfile-path"]),
        Path(parsed["--output-path"]),
        enabled or None,
    )
    return 0


"""The flags ``post-apply`` accepts after ``--repo-root``."""
_POST_APPLY_FLAGS = ("--no-ai-sync", "--no-vm-sync", "--replica-sync", "--vm-setup")

"""The nucleus command each named post-apply step runs."""
_POST_APPLY_STEPS = {
    "ai": ("ai", "sync"),
    "replica-sync": ("cloud", "sync"),
    "svc": ("svc", "verify"),
    "vm-setup": ("vm", "setup", "--accept-gsi-license"),
    "vm-sync": ("vm", "sync"),
}


def user_configs_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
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


def user_state_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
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
            jsonio.read(
                Path(parsed["--repo-root"])
                / "src"
                / "nucleus_integrations"
                / "apps.json"
            ),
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


def rv_packages_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Sync the live checkout's rv project, rejecting an unusable root.

    A failed sync answers 1 without a line of its own, because the core step
    already reported it under its own label.
    """
    parsed = _parse(argv, ("--repo-root", "--enabled"), optional=("--rv-exe",))
    if parsed is None:
        return 2
    repo_root = Path(parsed["--repo-root"])
    if not repo_root.is_dir():
        _error(f"rv-packages: RepoRoot does not exist: {repo_root}")
        return 2
    try:
        rv_packages.rv_packages_live(
            repo_root,
            enabled=_flag(parsed["--enabled"]),
            rv_exe=parsed.get("--rv-exe", ""),
            report=report,
            stage=stage,
        )
    except rv_packages.RvPackagesError:
        # WHY no line here: the core step writes its own labelled error before it
        # raises, so a line here would print one failure under two labels.
        return 1
    return 0


def artifacts_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Converge the pinned model and corpus artifacts by lockfile section."""
    parsed = _parse(argv, ("--repo-root",), optional=("--enabled", "--section"))
    if parsed is None:
        return 2
    repo_root = Path(parsed["--repo-root"])
    if not repo_root.is_dir():
        _error(f"artifacts: RepoRoot does not exist: {repo_root}")
        return 2
    wanted = parsed.get("--section")
    if wanted is not None and wanted not in {
        artifact.section for artifact in artifacts.SECTIONS
    }:
        _error(f"artifacts: unknown section: {wanted}")
        return 2
    try:
        lockfile = artifacts.read_lockfile(repo_root)
        if wanted is not None:
            lockfile = {wanted: lockfile[wanted]} if wanted in lockfile else {}
        user_root = managed_paths.host_path(managed_paths.user_root(os.environ))
        enabled = _flag(parsed.get("--enabled", "true"))
        if enabled and wanted in {None, "qmd"}:
            # WHY: qmd resolves QMD_CONFIG_DIR and INDEX_PATH before its first
            # run, so the roots must exist even when every model is in place.
            for name in ("config", "state"):
                (user_root / name / "qmd").mkdir(parents=True, exist_ok=True)
        artifacts.converge(
            user_root, lockfile, enabled=enabled, fetch=artifacts.download
        )
    except (
        artifacts.ArtifactError,
        managed_paths.ManagedPathError,
        OSError,
        TypeError,
        ValueError,
    ) as error:
        _error(str(error))
        return 1
    return 0


"""The entry points this module exposes, keyed by the name an apply passes."""


def camilladsp_service_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Register or remove the camilladsp supervisor task."""
    parsed = _parse(
        argv, ("--enabled", "--home", "--port", "--log-root", "--state-dir")
    )
    if parsed is None:
        return 2
    port = _integer(parsed["--port"], command="camilladsp-service", flag="--port")
    if port is None:
        return 2
    home = Path(parsed["--home"])
    try:
        user_services.camilladsp_service(
            enabled=_flag(parsed["--enabled"]),
            tasks=scheduled_tasks.LiveTasks(),
            home=home,
            port=port,
            log_file=Path(parsed["--log-root"]) / _CAMILLADSP_LOG,
            state_file=Path(parsed["--state-dir"]) / _CAMILLADSP_STATE,
            repo_root=log_management.repo_root(),
            report=report,
            stage=stage,
        )
    except (
        log_management.LogManagementError,
        scheduled_tasks.ScheduledTaskError,
        OSError,
        TypeError,
        ValueError,
    ) as error:
        _error(str(error))
        return 1
    return 0


def camilladsp_gui_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Register or remove the CamillaGUI backend task."""
    parsed = _parse(argv, ("--enabled", "--home"))
    if parsed is None:
        return 2
    try:
        user_services.camilladsp_gui_service(
            enabled=_flag(parsed["--enabled"]),
            tasks=scheduled_tasks.LiveTasks(),
            home=Path(parsed["--home"]),
            report=report,
            stage=stage,
        )
    except (
        scheduled_tasks.ScheduledTaskError,
        OSError,
        TypeError,
        ValueError,
    ) as error:
        _error(str(error))
        return 1
    return 0


def _log_root(parsed: Mapping[str, str], *, system: bool = False) -> Path:
    """Return the log directory, resolving it when no root was passed."""
    declared = parsed.get("--log-root", "")
    root = Path(declared) if declared else log_management.repo_root()
    if system:
        return log_management.system_log_dir(root)
    return log_management.log_dir(root)


def camilladsp_heartbeat_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Register or remove the heartbeat task and write its stream wrapper."""
    parsed = _parse(
        argv, ("--enabled", "--port"), optional=("--config-file", "--log-root")
    )
    if parsed is None:
        return 2
    port = _integer(parsed["--port"], command="camilladsp-heartbeat", flag="--port")
    if port is None:
        return 2
    try:
        # WHY the profile is resolved only for the default: a caller that names
        # its config file does not need the managed profile, and resolving it
        # would refuse a host that has a config but no profile variables.
        config = parsed.get("--config-file")
        if config is None:
            home = managed_paths.host_path(managed_paths.profile_dir(os.environ))
            config = str(home / ".config" / "camilladsp" / "configs" / "config.yml")
        logs = _log_root(parsed) / _HEARTBEAT_LOG
        user_services.camilladsp_heartbeat_service(
            enabled=_flag(parsed["--enabled"]),
            tasks=scheduled_tasks.LiveTasks(),
            repo_root=log_management.repo_root(),
            port=port,
            config_file=Path(config),
            stdout_log=logs / "stdout.log",
            stderr_log=logs / "stderr.log",
            report=report,
            stage=stage,
        )
    except (
        log_management.LogManagementError,
        managed_paths.ManagedPathError,
        scheduled_tasks.ScheduledTaskError,
        OSError,
        TypeError,
        ValueError,
    ) as error:
        _error(str(error))
        return 1
    return 0


def discord_music_rpc_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Link the app config file and converge its scheduled task."""
    parsed = _parse(argv, ("--enabled", "--user"))
    if parsed is None:
        return 2
    try:
        user_services.discord_music_rpc(
            enabled=_flag(parsed["--enabled"]),
            tasks=scheduled_tasks.LiveTasks(),
            deploy=lambda: _discord_config_link(parsed["--user"]),
            on_path=_on_path,
            report=report,
            stage=stage,
        )
    except (
        config_deploy.ConfigDeployError,
        log_management.LogManagementError,
        managed_paths.ManagedPathError,
        scheduled_tasks.ScheduledTaskError,
        user_overlay.ConfigResolveError,
        OSError,
        TypeError,
        ValueError,
    ) as error:
        _error(str(error))
        return 1
    return 0


def _discord_config_link(user: str) -> None:
    """Link the app's upstream-named config file to the repository source."""
    # WHY: the app's config directory sits beside the nucleus USER root below
    # %LOCALAPPDATA%, so resolving the root keeps a missing variable an error.
    local = managed_paths.host_path(managed_paths.user_root(os.environ)).parent
    config_dir = local / "discord-music-rpc"
    config_dir.mkdir(parents=True, exist_ok=True)
    config_deploy.deploy_user_writable_symlink(
        "discord-music-rpc",
        user,
        "discord-music-rpc",
        "config.yml",
        log_management.repo_root(),
        config_dir / "config.yaml",
    )


def links_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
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
    except (TypeError, ValueError, users.RegistryError, OSError) as error:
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
            report=report,
            stage=stage,
        )
    except managed_links.LinkError as error:
        _error(str(error))
        return 1
    return 0


def _home(user: str, repo_root: str) -> Path:
    """Return ``user``'s home directory from the registry.

    Raises:
        TypeError: When a user record lacks a string name or home directory.
        ValueError: When the registry carries no such user, so a mistyped name
            never converges another user's links.
        users.RegistryError: When the user registry cannot be assembled.
    """
    for record in _user_records(Path(repo_root)):
        if _text(record, "name") == user:
            return Path(_text(record, "homeDirectory"))
    raise ValueError(f"no user record is named {user!r}")


def superpowers_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Converge the pinned superpowers plugin checkout and its two links."""
    repo_root, enabled = _common(argv, "superpowers-plugin")
    if repo_root is None:
        return 2
    try:
        superpowers.converge(repo_root, enabled=enabled, report=report, stage=stage)
    except superpowers.SuperpowersError as error:
        _error(str(error))
        return 1
    return 0


def skills_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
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
                parsed["--user"],
                Path(parsed["--repo-root"]),
                (extra,) if bool(extra) else (),
            ),
            enabled=_flag(parsed["--enabled"]),
            # WHY the ACL pair: a Windows symlink has no write bit to clear, so
            # delete protection there is a deny entry on the link itself.
            effects=replace(
                skills.default_effects(report=report, stage=stage),
                remove_protection=lambda *args, **kwargs: (
                    small.remove_delete_protection(
                        *args, **kwargs, report=report, stage=stage
                    )
                ),
                set_protection=lambda *args, **kwargs: small.set_delete_protection(
                    *args, **kwargs, report=report, stage=stage
                ),
            ),
            report=report,
            stage=stage,
        )
    except (
        user_overlay.ConfigResolveError,
        skills.SkillsError,
    ) as error:
        _error(str(error))
        return 1
    return 0


def clawhub_skills_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Install the fetched skills the manifest lists and drop the ones it dropped."""
    parsed = _parse(argv, ("--repo-root", "--user", "--enabled"))
    if parsed is None:
        return 2
    try:
        skills.clawhub_skills(
            skills.skills_dir(),
            skills.manifest_path(parsed["--user"], Path(parsed["--repo-root"])),
            enabled=_flag(parsed["--enabled"]),
            report=report,
            stage=stage,
        )
    except (
        user_overlay.ConfigResolveError,
        skills.ClawHubError,
    ) as error:
        _error(str(error))
        return 1
    return 0


def app_configs_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Merge one app's managed keys into every selected user's config."""
    parsed = _parse(argv, ("--repo-root", "--enabled", "--app"), optional=("--host",))
    if parsed is None:
        return 2
    repo_root = Path(parsed["--repo-root"])
    module = _APP_MODULES[parsed["--app"]]
    try:
        for record in _user_records(repo_root):
            app_configs.converge(
                {module: None},
                enabled=_flag(parsed["--enabled"]),
                user=_text(record, "name"),
                home=Path(_text(record, "homeDirectory")),
                repo_root=repo_root,
                host=parsed.get("--host") or "",
            )
    except (
        TypeError,
        ValueError,
        app_configs.MergeError,
        users.RegistryError,
        OSError,
    ) as error:
        _error(str(error))
        return 1
    return 0


def app_shim_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Write or remove the ``nucleus-*`` command shims on the managed PATH.

    The managed bin directory uses the same lookup as the PATH projection, so
    the shim location and the PATH cannot drift apart.
    """
    repo_root, enabled = _common(argv, "nucleus-app-shim")
    if repo_root is None:
        return 2
    environ = dict(os.environ)
    # WHY outside the convergence's own tolerance: the managed bin directory is
    # resolved before the guarded convergence, so an undefined profile is a hard
    # failure rather than a warning. It is still reported as one F1 error line,
    # because a direct step invocation must not end in a traceback.
    try:
        shim_dir = Path(managed_paths.managed_bin_dir("local", environ))
    except managed_paths.ManagedPathError as error:
        _error(str(error))
        return 1
    app_shim.converge(shim_dir, repo_root, enabled=enabled, environ=environ)
    return 0


"""The app each ``--app`` value merges, so the flag never names a free string."""
_APP_MODULES = {"obsidian": "obsidian", "picard": "picard", "rimsort": "rimsort"}


def symlink_manifest_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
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
                report=report,
                stage=stage,
            )
    except (
        symlink_manifest.SymlinkManifestError,
        TypeError,
        ValueError,
        users.RegistryError,
        OSError,
    ) as error:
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


def language_list_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Rewrite the Windows input language list when it differs."""
    parsed = _parse(argv, ("--enabled",))
    if parsed is None:
        return 2
    try:
        language_list.converge(
            enabled=_flag(parsed["--enabled"]), report=report, stage=stage
        )
    except (RuntimeError, TypeError, ValueError) as error:
        _error(str(error))
        return 1
    return 0


def safe_delete_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Deploy or remove the ``rip`` shims and the manifest the filter reads."""
    parsed = _parse(argv, ("--repo-root", "--enabled"))
    if parsed is None:
        return 2
    try:
        safe_delete_shims.converge(
            Path(parsed["--repo-root"]),
            managed_paths.host_path(managed_paths.user_root(os.environ)),
            managed_paths.host_path(managed_paths.profile_dir(os.environ)),
            enabled=_flag(parsed["--enabled"]),
            report=report,
            stage=stage,
        )
    except (
        managed_paths.ManagedPathError,
        safe_delete_shims.SafeDeleteError,
        OSError,
    ) as error:
        _error(str(error))
        return 1
    return 0


def shell_profile_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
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


def harness_models_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Merge the model slots into each harness's config for this host."""
    parsed = _parse(
        argv,
        ("--repo-root", "--host", "--enabled"),
        optional=("--home", "--master-key-file"),
    )
    if parsed is None:
        return 2
    home = parsed.get("--home")
    master = parsed.get("--master-key-file")
    try:
        harness_models.converge_live(
            Path(parsed["--repo-root"]),
            parsed["--host"],
            (
                Path(home)
                if bool(home)
                else managed_paths.host_path(managed_paths.profile_dir(os.environ))
            ),
            enabled=_flag(parsed["--enabled"]),
            master_key_file=Path(master) if bool(master) else None,
        )
    except (
        harness_models.HarnessModelsError,
        managed_paths.ManagedPathError,
        ValueError,
    ) as error:
        _error(str(error))
        return 1
    return 0


def qtpass_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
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
            report=report,
            stage=stage,
        )
    except (
        user_overlay.ConfigResolveError,
        qtpass.QtPassError,
        ValueError,
        users.RegistryError,
        OSError,
    ) as error:
        _error(str(error))
        return 1
    return 0


def dev_repos_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Provision every declared development repository below ``~/dev``."""
    parsed = _parse(argv, ("--repo-root", "--user", "--enabled"))
    if parsed is None:
        return 2
    repo_root = Path(parsed["--repo-root"])
    try:
        record = _record(repo_root, parsed["--user"])
        declared = _dev_repos_declared(record)
        dev_repos.converge(
            Path(_text(record, "homeDirectory")),
            _declared_rows(declared, "repositories"),
            enabled=_flag(parsed["--enabled"]),
            submodule_directories=_declared_rows(declared, "submoduleDirectories"),
            confine_to_home=True,
            protection=dev_repos.Protection(
                set=lambda *args, **kwargs: small.set_delete_protection(
                    *args, **kwargs, report=report, stage=stage
                ),
                clear=lambda *args, **kwargs: small.remove_delete_protection(
                    *args, **kwargs, report=report, stage=stage
                ),
            ),
            report=report,
            stage=stage,
        )
    except (
        dev_repos.CatalogError,
        TypeError,
        ValueError,
        users.RegistryError,
        OSError,
    ) as error:
        _error(str(error))
        return 1
    return 0


def cloud_drives_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Create each user's mount and replica directories and register the tasks."""
    parsed = _parse(argv, ("--repo-root", "--enabled"))
    if parsed is None:
        return 2
    repo_root = Path(parsed["--repo-root"])
    try:
        user_root = managed_paths.host_path(managed_paths.user_root(os.environ))
        logs = user_root / "logs"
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
                cloud_drive_dir=user_root / "cloud-drive",
                report=report,
                stage=stage,
            )
    except (
        cloud_drive_catalog.CloudDriveError,
        managed_paths.ManagedPathError,
        TypeError,
        ValueError,
        users.RegistryError,
        OSError,
    ) as error:
        _error(str(error))
        return 1
    return 0


def _rclone_dir() -> str:
    """Return the directory holding ``rclone``, which the wrapper prepends."""
    found = shutil.which("rclone")
    if found is None:
        raise ValueError("rclone not found on PATH, install it and re-apply")
    return str(Path(found).parent)


def _dev_repos_declared(record: Mapping[str, JSON]) -> Mapping[str, JSON]:
    """Return one user record's ``devRepos`` object.

    Raises:
        TypeError: When the record's ``devRepos`` field is not an object.
    """
    declared = record.get("devRepos")
    if not isinstance(declared, Mapping):
        raise TypeError("record field 'devRepos' must be an object")
    # WHY the cast: the recursive `JSON` alias loses its type arguments.
    return cast("Mapping[str, JSON]", declared)


def _declared_rows(
    declared: Mapping[str, JSON], key: str
) -> tuple[Mapping[str, JSON], ...]:
    """Return the object rows ``declared`` carries under ``key``.

    Raises:
        TypeError: When the field is not a JSON array of JSON objects.
    """
    value = declared.get(key)
    if value is None:
        return ()
    if not isinstance(value, list):
        raise TypeError(f"devRepos field {key!r} must be a JSON array")
    rows: list[Mapping[str, JSON]] = []
    for item in cast("list[JSON]", value):
        if not isinstance(item, Mapping):
            raise TypeError(f"every devRepos field {key!r} entry must be a JSON object")
        rows.append(cast("Mapping[str, JSON]", item))
    return tuple(rows)


def _record(repo_root: Path, user: str) -> Mapping[str, JSON]:
    """Return one user's registry record.

    Raises:
        TypeError: When a user record lacks a string name.
        ValueError: When no record carries that name.
        users.RegistryError: When the user registry cannot be assembled.
    """
    for record in _user_records(repo_root):
        if _text(record, "name") == user:
            return record
    raise ValueError(f"no user record is named {user!r}")


def libreoffice_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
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
        users.RegistryError,
        OSError,
    ) as error:
        _error(str(error))
        return 1
    return 0


def git_ssh_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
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
                git_ssh_config.enable_agent(report=report, stage=stage)
    except (
        git_ssh_config.GitSshError,
        user_overlay.ConfigResolveError,
        ValueError,
        users.RegistryError,
        OSError,
    ) as error:
        _error(str(error))
        return 1
    return 0


def hermes_config_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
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
    chain = _chain(parsed, repo_root, report=report, stage=stage)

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
            report=report,
            stage=stage,
        )
    except (
        hermes_config.HermesError,
        config_deploy.ConfigDeployError,
        user_overlay.ConfigResolveError,
        secrets_decrypt.DecryptError,
        TypeError,
        ValueError,
        users.RegistryError,
        OSError,
    ) as error:
        _error(str(error))
        return 1
    return 0


def wallpapers_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Deploy the managed wallpapers and remove every stale one."""
    parsed, repo_root = _jellyfin(argv, "wallpapers", user=True, output=True)
    if parsed is None or repo_root is None:
        return 2
    output = parsed.get("--output-dir")
    user = parsed.get("--user")
    if output is None or user is None:
        _error("wallpapers: --output-dir and --user are required")
        return 2

    chain = _chain(parsed, repo_root, report=report, stage=stage)
    try:
        deployed = wallpapers.sync_inventory(
            repo_root=repo_root,
            users=(user,),
            decrypt=lambda blob: wallpapers.plaintext(blob, decrypt=chain),
            report=report,
            stage=stage,
        )
        wallpapers.remove_stale(Path(output), repo_root=repo_root, user=user)
        if deployed is not None:
            print(deployed)
    except (
        wallpapers.WallpaperError,
        user_overlay.ConfigResolveError,
        secrets_decrypt.DecryptError,
        TypeError,
        ValueError,
    ) as error:
        _error(str(error))
        return 1
    return 0


def user_registry_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Assemble the Windows user registry and print it as JSON."""
    parsed = _parse(argv, ("--repo-root",))
    if parsed is None:
        return 2
    return user_registry.main(("--repo-root", parsed["--repo-root"]))


def paths_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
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


def service_health_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Clear one scoped health store, or report one instance from that scope."""
    parsed = _parse(argv, ("--scope",), optional=("--instance",))
    if parsed is None:
        return 2
    raw_scope = parsed["--scope"]
    if raw_scope == "user":
        scope: health_records.Scope = "user"
    elif raw_scope == "system":
        scope = "system"
    else:
        _error("--scope must be user or system")
        return 2
    instance = parsed.get("--instance")
    if instance is None:
        if scope == "system" and not privilege.is_administrator():
            _error(
                health_cli.elevation_required(
                    ("system/services", "service-health", "--scope", "system")
                )
            )
            return 1
        health_records.reset_scope(scope, report=report, stage=stage)
        return 0
    try:
        row_scope = registry.scope_of_document(context.services_document(), instance)
    except console.SvcError as error:
        _error(str(error))
        return 1
    if row_scope != scope:
        _error(
            f"--scope {scope} contradicts the registry row scope "
            f"'{row_scope}' for {instance}"
        )
        return 2
    store = health_records.HealthStore.for_scope(scope)
    print(store.status(instance))
    return 0


def managed_services_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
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
                    registry_path, host, report=report, stage=stage
                )
                for target in cleared:
                    print(target)
            case "repair":
                declared = parsed.get("--targets", "")
                targets = tuple(part for part in declared.split(",") if part)
                managed_services.repair_managed_service_set(
                    registry_path, host, targets, report=report, stage=stage
                )
            case other:
                _error(f"unknown managed-services step: {other}")
                return 2
    except managed_services.ManagedServiceError as failure:
        _error(str(failure))
        return 1
    return 0


def watchdog_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Run the service watchdog through the shared command entry point."""
    return watchdog_cli.main(argv, report=report, stage=stage)


def setup_misc_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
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
    program: str,
    arguments: tuple[str, ...],
    cwd: str | Path,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> setup_misc._Result:
    """Run one prek invocation from ``cwd`` and answer its status."""
    completed = stream.run(
        (program, *arguments),
        display=stream.Display.LIVE,
        label="prek",
        cwd=Path(cwd),
        check=False,
        report=report,
        stage=stage,
    )
    return setup_misc._Result(ok=completed.ok, returncode=completed.returncode)


def editors_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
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
                report=report,
                stage=stage,
            )
        if _flag(parsed.get("--vscode-extensions", "false")):
            vscode_extension_manifest.sync_vscode_extension_manifest(
                repo_root=repo_root, enabled=enabled, report=report, stage=stage
            )
        if _flag(parsed.get("--cursor-extensions", "false")):
            cursor_manifest.sync_cursor_extension_manifest(
                repo_root=repo_root, enabled=enabled, report=report, stage=stage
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


def setup_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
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
                    user=parsed.get("--user"),
                    repo_root=repo_root,
                    report=report,
                    stage=stage,
                )
            case "scoop":
                setup_scoop.setup_scoop(repo_root=repo_root, report=report, stage=stage)
            case "cargo-binstall":
                setup_cargo_binstall.setup_cargo_binstall(
                    repo_root=repo_root, report=report, stage=stage
                )
            case "bun":
                setup_bun.setup_bun(repo_root=repo_root, report=report, stage=stage)
            case "pi":
                setup_pi.setup_pi(repo_root=repo_root, report=report, stage=stage)
            case "uv":
                setup_uv.setup_uv(repo_root=repo_root, report=report, stage=stage)
            case "harness-python":
                setup_harness_python.setup_harness_python(
                    lockfile_path=Path(lockfile) if lockfile is not None else None,
                    report=report,
                    stage=stage,
                )
            case "pwsh-modules":
                _pwsh_modules(lockfile, report=report, stage=stage)
            case "camilladsp":
                setup_camilla.install_dsp(
                    repo_root=repo_root, report=report, stage=stage
                )
            case "camillagui":
                setup_camilla.install_gui(repo_root=repo_root)
            case "source-builds":
                setup_source_build.setup_source_build(
                    repo_root=repo_root, report=report, stage=stage
                )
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


def _pwsh_modules(
    lockfile: str | None, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> None:
    """Install every PSGallery module the lockfile pins."""
    del lockfile
    pwsh_module_removal.invoke_powershell_module_setup(report=report, stage=stage)


def secrets_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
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
                    report=report,
                    stage=stage,
                )
            case "remove-managed":
                secrets_management.remove_managed_secret(
                    users=tuple(part for part in parsed["--users"].split(",") if part),
                    report=report,
                    stage=stage,
                )
            case "sync-user":
                fallback = parsed.get("--ssh-key-fallback-path", "")
                secrets_management.sync_user_secret(
                    gpg_exe=Path(parsed["--gpg-exe"]),
                    host_key_path=Path(parsed["--host-key-path"]),
                    repo_root=repo_root,
                    run=lambda argv, env: _runner(
                        argv, env, report=report, stage=stage
                    ),
                    sops_exe=Path(parsed["--sops-exe"]),
                    username=parsed["--user"],
                    ssh_key_fallback_path=Path(fallback) if fallback else None,
                    report=report,
                    stage=stage,
                )
            case _:
                secrets_verification.verify_secrets(
                    gpg_exe=Path(parsed["--gpg-exe"]),
                    host_key_path=Path(parsed["--host-key-path"]),
                    repo_root=repo_root,
                    secrets_dir=Path(parsed["--secrets-dir"]),
                    ssh_keygen_exe=Path(parsed["--ssh-keygen-exe"]),
                    username=parsed["--user"],
                    report=report,
                    stage=stage,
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


def misc_main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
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
                    Path(home),
                    dry_run=_flag(parsed.get("--dry-run", "false")),
                    report=report,
                    stage=stage,
                )
            case "archiving":
                if not misc.check_archiving_stack(report=report, stage=stage):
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
    "user-configs": user_configs_main,
    "user-registry": user_registry_main,
    "user-state": user_state_main,
    "watchdog": watchdog_main,
    "managed-services": managed_services_main,
    "misc": misc_main,
    "wifi-mac": wifi_mac_main,
    "wallpapers": wallpapers_main,
    "winget-configuration": winget_configuration_main,
    "winget-dsc": winget_dsc_main,
}
