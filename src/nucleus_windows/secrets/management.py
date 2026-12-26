"""Per-user secret materialization, JIT materialization, and managed-secret cleanup.

:func:`sync_user_secret` materializes one user's per-user SOPS file through
:func:`nucleus_windows.secrets.sync.sync_secret_file`,
:func:`materialize_jit_secrets` does the same for named files and fails when one
is missing, and :func:`remove_managed_secret` deletes only the
repository-managed key material and manifests so a disable path stays
idempotent and scoped.
"""

import os
import re
import sys
from collections.abc import Sequence
from pathlib import Path

from nucleus.core import output, process, stream
from nucleus_windows.secrets import decrypt, sync

"""Public API of this module."""
__all__ = (
    "SecretManagementError",
    "materialize_jit_secrets",
    "remove_managed_secret",
    "sync_user_secret",
)

"""The command label the completion line of this module carries."""
_COMMAND = "user-secrets"

"""The repository directory holding the per-user SOPS files."""
_USERS_DIR = ("src", "secrets", "users")

"""The extension a per-user SOPS file carries, appended to a bare secret name."""
_SUFFIX = ".yml"

"""The per-user directory below the profile that holds the managed manifests."""
_CONFIG_DIR = ("AppData", "Local", "nucleus")

"""The directory below the profile that receives the ``ssh_*`` payloads."""
_SSH_DIR = ".ssh"

"""The prefix of every managed SSH key file name."""
_SSH_SECRET = "ssh_personal_"

"""The suffix of the RSA variant of the managed SSH key file name."""
_SSH_RSA_SUFFIX = "_rsa"

"""The suffix of a managed public key file name."""
_PUBLIC_SUFFIX = ".pub"

"""The Git identity payload below :data:`_CONFIG_DIR`."""
_GIT_IDENTITY = "git-identity.env"

"""The manifest naming the managed primary GPG fingerprint."""
_MANAGED_GPG_KEYS = "managed-gpg-keys"

"""The manifest carrying the fingerprint of the managed SSH public key."""
_MANAGED_SSH_KEYS = "managed-ssh-keys"

"""The label under which Windows keeps every user profile."""
_PROFILES = "Users"

"""The variable naming the invoking user, whose profile needs no lookup."""
_USER_ENV = "USERNAME"

"""The variable naming the invoking user's profile directory."""
_PROFILE_ENV = "USERPROFILE"


class SecretManagementError(Exception):
    """A requested secret file that no materialization can reach."""


def sync_user_secret(
    *,
    gpg_exe: Path,
    host_key_path: Path,
    repo_root: Path,
    run: decrypt.Runner,
    sops_exe: Path,
    username: str,
    ssh_key_fallback_path: Path | None = None,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Materialize ``username``'s per-user SOPS file and report the completion.

    The file is ``src/secrets/users/<username>.yml``, and only a regular file is
    materialized: an absent one is an answer rather than a fault, so nothing is
    decrypted and no line is written. ``ssh_key_fallback_path`` is the optional
    transition key, handed on only when given.
    """
    user_secret_file = _user_secret_file(repo_root, f"{username}{_SUFFIX}")
    if not user_secret_file.is_file():
        return

    _materialize(
        gpg_exe=gpg_exe,
        host_key_path=host_key_path,
        repo_root=repo_root,
        run=run,
        sops_exe=sops_exe,
        ssh_key_fallback_path=ssh_key_fallback_path,
        user_secret_file=user_secret_file,
        username=username,
        report=report,
        stage=stage,
    )
    output.emit(
        _COMMAND,
        f"per-user secret materialization complete for '{username}'.",
        level=None,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )


def materialize_jit_secrets(
    *,
    gpg_exe: Path,
    host_key_path: Path,
    primary_ssh_key_path: Path | None = None,
    repo_root: Path,
    run: decrypt.Runner,
    secret_names: Sequence[str],
    sops_exe: Path,
    username: str,
) -> None:
    """Materialize each of ``secret_names`` on demand, in the order given.

    A name without the ``.yml`` extension gains it, so ``alpha`` and ``alpha.yml``
    name the same ``src/secrets/users`` file. ``username`` is the profile that
    receives every payload. ``primary_ssh_key_path`` is the optional transition
    key handed to the decryption chain.
    """
    for secret_name in secret_names:
        name = (
            secret_name if secret_name.endswith(_SUFFIX) else f"{secret_name}{_SUFFIX}"
        )
        user_secret_file = _user_secret_file(repo_root, name)
        if not user_secret_file.exists():
            raise SecretManagementError(
                f"Requested JIT secret file was not found: {user_secret_file}"
            )
        _materialize(
            gpg_exe=gpg_exe,
            host_key_path=host_key_path,
            repo_root=repo_root,
            run=run,
            sops_exe=sops_exe,
            ssh_key_fallback_path=primary_ssh_key_path,
            user_secret_file=user_secret_file,
            username=username,
        )


def remove_managed_secret(
    *, users: Sequence[str], report: stream.Report | None = None, stage: str = "rebuild"
) -> None:
    """Delete the repository-managed secret files of each user in ``users``.

    Only the managed SSH key and public key files in the user's ``.ssh``, the Git
    identity payload, and the two key-rotation manifests are removed, so a disable
    path stays idempotent and scoped. A user without a resolvable profile has
    nothing managed to remove and is skipped. GPG keyring cleanup stays out of
    scope, because selective private key deletion is not reliably reversible.
    """
    for username in users:
        home = _home(username, report=report, stage=stage)
        if home is None:
            continue
        for managed_path in _managed_paths(home, username):
            if managed_path.exists() or managed_path.is_symlink():
                managed_path.unlink()


def _user_secret_file(repo_root: Path, name: str) -> Path:
    """Return the per-user SOPS path ``repo_root`` holds under ``name``."""
    return repo_root.joinpath(*_USERS_DIR, name)


def _materialize(
    *,
    gpg_exe: Path,
    host_key_path: Path,
    repo_root: Path,
    run: decrypt.Runner,
    sops_exe: Path,
    ssh_key_fallback_path: Path | None,
    user_secret_file: Path,
    username: str,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Decrypt ``user_secret_file`` into ``username``'s profile, fallback included."""
    sync.sync_secret_file(
        file_path=user_secret_file,
        gpg_exe=gpg_exe,
        host_key_path=host_key_path,
        repo_root=repo_root,
        sops_exe=sops_exe,
        username=username,
        run=run,
        ssh_key_fallback_path=ssh_key_fallback_path,
        report=report,
        stage=stage,
    )


def _managed_paths(home: Path, username: str) -> tuple[Path, ...]:
    """Return every path managed for ``username``."""
    ssh_dir = home / _SSH_DIR
    ssh_secret = f"{_SSH_SECRET}{username}"
    ssh_rsa_secret = f"{ssh_secret}{_SSH_RSA_SUFFIX}"
    config_dir = home.joinpath(*_CONFIG_DIR)
    return (
        ssh_dir / ssh_secret,
        ssh_dir / f"{ssh_secret}{_PUBLIC_SUFFIX}",
        ssh_dir / ssh_rsa_secret,
        ssh_dir / f"{ssh_rsa_secret}{_PUBLIC_SUFFIX}",
        config_dir / _GIT_IDENTITY,
        config_dir / _MANAGED_GPG_KEYS,
        config_dir / _MANAGED_SSH_KEYS,
    )


def _home(
    username: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> Path | None:
    """Return ``username``'s profile directory, or ``None`` when there is none.

    The invoking user answers first, then the conventional profile directory, and
    last the profile record Windows keeps, which is the only answer for a profile
    that lives elsewhere.
    """
    if (
        username == os.environ.get(_USER_ENV)
        and os.environ.get(_PROFILE_ENV, "").strip()
    ):
        return Path(os.environ[_PROFILE_ENV])
    candidate = Path(os.environ["SystemDrive"]).joinpath(_PROFILES, username)
    if candidate.is_dir():
        return candidate
    local_path = _profile_record(username, report=report, stage=stage)
    return Path(local_path) if local_path else None


def _profile_record(
    username: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> str:
    """Return the profile directory in ``username``'s profile record, else ``""``.

    WHY a PowerShell child: the record is a Windows management-instrumentation
    object, and this lookup is the only answer for a profile that lives outside
    the conventional directory, so it is probed without a check and an absent
    record is an expected empty answer.
    """
    completed = stream.run(
        (
            process.executable("powershell"),
            "-NoProfile",
            "-Command",
            (
                "Get-CimInstance -ClassName Win32_UserProfile | "
                f"Where-Object {{ $_.LocalPath -match '\\\\{re.escape(username)}$' }} | "
                "Select-Object -First 1 -ExpandProperty LocalPath"
            ),
        ),
        display=stream.Display.LIVE,
        label=_COMMAND,
        out=sys.stderr,
        err=sys.stderr,
        check=False,
        report=report,
        stage=stage,
    )
    return completed.stdout.strip()
