"""Service convergence entry points for the Windows host apply.

Each function answers the question its PowerShell predecessor answered and takes
the same arguments, so the apply can call one or the other without changing the
surrounding step. The bodies live in :mod:`nucleus_windows.system_services`.
"""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from nucleus.core import output, process
from nucleus_windows import jellyfin_accounts, system_services
from nucleus_windows.secrets import decrypt as secrets_decrypt

"""Public API of this module."""
__all__ = (
    "litellm_main",
    "postgres_main",
    "redis_main",
    "run",
)


"""The command name every line reports under."""
_COMMAND = "system/services"

"""Where Windows keeps machine-wide program data."""
_PROGRAM_DATA = Path("C:/ProgramData")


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


"""The entry points this module exposes, keyed by the name an apply passes."""
_ENTRY_POINTS = {
    "litellm": litellm_main,
    "postgres": postgres_main,
    "redis": redis_main,
}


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
