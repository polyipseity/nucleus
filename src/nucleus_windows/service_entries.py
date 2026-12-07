"""Service convergence entry points for the Windows host apply.

Each function answers the question its PowerShell predecessor answered and takes
the same arguments, so the apply can call one or the other without changing the
surrounding step. The bodies live in :mod:`nucleus_windows.system_services`.
"""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from nucleus.core import output, process
from nucleus_windows import (
    caddy_service,
    jellyfin_accounts,
    system_keys,
    system_misc,
    system_posture,
    system_services,
    winget_configuration,
)
from nucleus_windows.secrets import decrypt as secrets_decrypt

"""Public API of this module."""
__all__ = (
    "agent_host_shell_main",
    "caddy_ca_main",
    "caddy_main",
    "ensure_log_dir_main",
    "litellm_main",
    "openssh_main",
    "postgres_main",
    "power_policy_main",
    "rdp_main",
    "redis_main",
    "replica_task_main",
    "run",
    "ssh_host_key_main",
    "steamcmd_main",
    "terminal_activation_main",
    "wifi_mac_main",
    "winget_configuration_main",
)


"""The command name every line reports under."""
_COMMAND = "system/services"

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
        decrypt=lambda path: _decrypted(path, repo_root=repo_root, parsed=parsed),
    )
    return 0


def _error(message: str) -> None:
    """Report one failing line under this module's command name."""
    jellyfin_accounts.report(_COMMAND, output.Level.ERROR, message)


def _runner(argv: Sequence[str], env: Mapping[str, str]) -> process.Completed:
    """Run one decryption command with the environment the chain resolved."""
    return process.run(argv, env=dict(env), check=False)


def _decrypted(
    path: Path, *, repo_root: Path, parsed: Mapping[str, str]
) -> Mapping[str, object]:
    """Decrypt one SOPS file through the shared secrets module.

    The apply resolves the identity chain once and passes it here, so this keeps
    exactly one decryption implementation in the tree.
    """
    primary = parsed["--primary-ssh-key-path"]
    data = secrets_decrypt.secret(
        file_path=path,
        gpg_exe=Path(parsed["--gpg-exe"]),
        host_key_path=Path(parsed["--host-key-path"]),
        repo_root=repo_root,
        sops_exe=Path(parsed["--sops-exe"]),
        run=_runner,
        primary_ssh_key_path=Path(primary) if primary else None,
    )
    if not isinstance(data, Mapping):
        raise ValueError(f"decrypted {path} is not a mapping")
    return cast("Mapping[str, object]", data)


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


def _parse(argv: Sequence[str], names: tuple[str, ...]) -> dict[str, str] | None:
    """Return ``name -> value`` for ``--name value`` pairs, or ``None`` on misuse."""
    found: dict[str, str] = {}
    index = 0
    while index < len(argv):
        token = argv[index]
        if token not in names:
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


"""The entry points this module exposes, keyed by the name an apply passes."""
_ENTRY_POINTS = {
    "agent-host-shell": agent_host_shell_main,
    "caddy": caddy_main,
    "caddy-ca": caddy_ca_main,
    "ensure-log-dir": ensure_log_dir_main,
    "litellm": litellm_main,
    "openssh": openssh_main,
    "postgres": postgres_main,
    "power-policy": power_policy_main,
    "rdp": rdp_main,
    "redis": redis_main,
    "replica-task": replica_task_main,
    "ssh-host-key": ssh_host_key_main,
    "steamcmd": steamcmd_main,
    "terminal-activation": terminal_activation_main,
    "wifi-mac": wifi_mac_main,
    "winget-configuration": winget_configuration_main,
}
