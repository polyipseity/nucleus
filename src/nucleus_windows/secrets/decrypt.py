"""SOPS decryption behind the Windows identity fallback chain.

:func:`secret` and :func:`decrypted_blob` share one decryption chain. The chain
tries the machine SSH key, the machine age key, the user SSH keys, the primary
SSH key, and the GPG keyring, falling back from each failed attempt to the next.
Every decryption attempt is the caller's injected child runner, so the chain is
testable without a key.
"""

import os
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from nucleus.core import jsonio, output, process, stream
from nucleus.core.jsonio import JSON

"""Public API of this module."""
__all__ = ("DecryptError", "Runner", "decrypted_blob", "secret")

"""The command label every chain line carries."""
_COMMAND = "secret decryption"

"""The age variable that points sops at an SSH private key."""
_SSH_KEY_ENV = "SOPS_AGE_SSH_PRIVATE_KEY_FILE"

"""The age variable that points sops at an age key file."""
_AGE_KEY_ENV = "SOPS_AGE_KEY_FILE"

"""The machine age key file below the SYSTEM root, relative to ``%ProgramData%``."""
_MACHINE_AGE_KEY = ("nucleus", "sops", "age", "machine.txt")

"""The per-user manifest listing that user's managed SSH private key paths."""
_MANIFEST = ("AppData", "Local", "nucleus", "managed-ssh-key-paths")

"""The per-user secret directory below the repository root."""
_USER_SECRETS = ("src", "secrets", "users")

"""The extension of a per-user secret file, whose stem names the user."""
_SECRET_SUFFIX = ".yml"

"""The label under which Windows keeps every user profile."""
_PROFILES = "Users"

"""The GPG colon-delimited record types that say a secret key exists."""
_GPG_SECRET = ("sec:", "ssb:")

"""A child runner: an argv sequence and a whole environment, returning the child."""
type Runner = Callable[[Sequence[str], Mapping[str, str]], process.Completed]


class DecryptError(Exception):
    """A decryption no identity in the chain could perform."""


def secret(
    *,
    file_path: Path,
    gpg_exe: Path,
    host_key_path: Path,
    repo_root: Path,
    sops_exe: Path,
    run: Runner,
    primary_ssh_key_path: Path | None = None,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> JSON:
    """Decrypt the SOPS-encrypted file ``file_path`` and return its data.

    ``host_key_path`` is this machine's SSH host private key backing its age
    recipient, ``repo_root`` holds the per-user manifests whose keys are tried
    next, and ``primary_ssh_key_path`` is the optional transition key tried after
    those and before the GPG keyring of ``gpg_exe``. The result is the decrypted
    payload parsed from JSON.
    """
    decrypted = _decrypt(
        argv=(str(sops_exe), "--decrypt", "--output-type", "json", str(file_path)),
        gpg_exe=gpg_exe,
        host_key_path=host_key_path,
        primary_ssh_key_path=primary_ssh_key_path,
        repo_root=repo_root,
        run=run,
        report=report,
        stage=stage,
    )
    if decrypted is None:
        raise DecryptError(
            f"Unable to decrypt '{file_path}'. Machine SSH key, machine age key, "
            "user SSH keys, and GPG keyring were unavailable or failed."
        )
    return jsonio.loads(decrypted, source=str(file_path))


def decrypted_blob(
    *,
    file_path: Path,
    gpg_exe: Path,
    host_key_path: Path,
    output_path: Path,
    repo_root: Path,
    sops_exe: Path,
    run: Runner,
    primary_ssh_key_path: Path | None = None,
) -> None:
    """Decrypt the SOPS-encrypted blob ``file_path`` into ``output_path``.

    The identity chain is :func:`secret`'s, but sops writes the decrypted bytes
    itself, because a binary asset such as a wallpaper image does not survive a
    round trip through text.
    """
    decrypted = _decrypt(
        argv=(
            str(sops_exe),
            "--decrypt",
            "--output",
            str(output_path),
            str(file_path),
        ),
        gpg_exe=gpg_exe,
        host_key_path=host_key_path,
        primary_ssh_key_path=primary_ssh_key_path,
        repo_root=repo_root,
        run=run,
    )
    if decrypted is None:
        raise DecryptError(
            f"Failed to decrypt blob '{file_path}'. Machine SSH key, machine age "
            "key, user SSH keys, and GPG keyring were unavailable or failed."
        )


def _decrypt(
    *,
    argv: Sequence[str],
    gpg_exe: Path,
    host_key_path: Path,
    primary_ssh_key_path: Path | None,
    repo_root: Path,
    run: Runner,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> str | None:
    """Return the stdout of the first identity that decrypts ``argv``, else ``None``.

    A source that is absent is skipped silently; a source that is present but
    fails falls through to the next one. The GPG keyring is entered only when it
    holds a secret key.
    """
    if host_key_path.exists():
        _emit("Found machine SSH key. Trying machine-key decryption first...")
        decrypted = _attempt(argv, _environment(_SSH_KEY_ENV, host_key_path), run)
        if decrypted is not None:
            return decrypted
        _emit("Machine-key decryption failed. Trying machine age key file...")

    machine_age_key_path = _machine_age_key_path()
    if machine_age_key_path.is_file():
        _emit("Found machine age key file. Trying machine-age decryption...")
        decrypted = _attempt(
            argv, _environment(_AGE_KEY_ENV, machine_age_key_path), run
        )
        if decrypted is not None:
            return decrypted
        _emit("Machine-age decryption failed. Trying user SSH keys...")

    for user_key_path in _user_ssh_key_paths(repo_root, report=report, stage=stage):
        if not user_key_path.is_file():
            continue
        _emit(f"Trying user SSH key: {user_key_path}")
        decrypted = _attempt(argv, _environment(_SSH_KEY_ENV, user_key_path), run)
        if decrypted is not None:
            return decrypted

    if primary_ssh_key_path is not None and primary_ssh_key_path.exists():
        _emit("Found primary SSH key. Trying primary-ssh decryption...")
        decrypted = _attempt(
            argv, _environment(_SSH_KEY_ENV, primary_ssh_key_path), run
        )
        if decrypted is not None:
            return decrypted
        _emit("Primary-ssh decryption failed. Falling back to GPG keyring...")

    if _has_gpg_secret_key(gpg_exe, run):
        _emit("Decrypting with GPG keyring...")
        return _attempt(argv, _environment(), run)

    _emit("No GPG secret keys detected.")
    return None


def _attempt(argv: Sequence[str], env: Mapping[str, str], run: Runner) -> str | None:
    """Return the child's stdout when it decrypted, or ``None`` when it failed."""
    completed = run(argv, env)
    return completed.stdout if completed.ok else None


def _environment(
    variable: str | None = None, path: Path | None = None
) -> dict[str, str]:
    """Return this process's environment with both age variables cleared.

    A variable left over from the caller's environment could point sops at the
    wrong identity, so each attempt starts from neither and names at most one.
    """
    env = {
        name: value
        for name, value in os.environ.items()
        if name not in (_SSH_KEY_ENV, _AGE_KEY_ENV)
    }
    if variable is not None and path is not None:
        env[variable] = str(path)
    return env


def _machine_age_key_path() -> Path:
    """Return the machine age key file the SYSTEM root holds."""
    return Path(os.environ["PROGRAMDATA"]).joinpath(*_MACHINE_AGE_KEY)


def _has_gpg_secret_key(gpg_exe: Path, run: Runner) -> bool:
    """Return whether the keyring of ``gpg_exe`` holds any secret key."""
    completed = run(
        (str(gpg_exe), "--list-secret-keys", "--with-colons"), _environment()
    )
    return any(line.startswith(_GPG_SECRET) for line in completed.stdout.splitlines())


def _user_ssh_key_paths(
    repo_root: Path, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> tuple[Path, ...]:
    """Return every manifest entry of every user, users in sorted name order."""
    users_secrets = repo_root.joinpath(*_USER_SECRETS)
    if not users_secrets.is_dir():
        return ()
    paths: list[Path] = []
    for entry in sorted(users_secrets.glob(f"*{_SECRET_SUFFIX}")):
        if not entry.is_file():
            continue
        home = _home(entry.stem, report=report, stage=stage)
        if home is None:
            continue
        manifest = home.joinpath(*_MANIFEST)
        if not manifest.is_file():
            continue
        # One path per line, blank lines skipped.
        paths.extend(
            Path(line.strip())
            for line in manifest.read_text(encoding="utf-8").splitlines()
            if line.strip()
        )
    return tuple(paths)


def _home(
    username: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> Path | None:
    """Return ``username``'s profile directory, or ``None`` when there is none.

    The invoking user answers first, then the conventional profile directory, and
    last the profile record Windows keeps, which is the only answer for a profile
    that lives elsewhere.
    """
    if username == os.environ.get("USERNAME"):
        return Path.home()
    candidate = Path(os.environ["SystemDrive"]).joinpath(_PROFILES, username)
    if candidate.is_dir():
        return candidate
    # WHY unchecked: a username without a profile record is an expected answer
    # here, so the child failure is not raised.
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
    local_path = completed.stdout.strip()
    return Path(local_path) if local_path else None


def _emit(message: str) -> None:
    """Write one console line of the identity chain for ``_COMMAND``."""
    output.emit(
        _COMMAND,
        message,
        level=None,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
