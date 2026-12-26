"""Per-file SOPS secret materialization for managed SSH and GPG payloads.

:func:`sync_secret_file` decrypts one SOPS file, converges the prefix-driven
payloads inside the configured user's profile, and maintains the managed-key
manifests below ``%LOCALAPPDATA%\\nucleus`` so a later rotation is detected and
the SSH agent is flushed.
"""

import base64
import hashlib
import os
import shutil
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from nucleus.core import output, process, stream
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level
from nucleus_windows.secrets import decrypt

"""Public API of this module."""
__all__ = ("SyncSecretError", "sync_secret_file")

"""The command label every console line of this module carries."""
_COMMAND = "secrets"

"""The per-user directory below the profile that holds every manifest."""
_CONFIG_DIR = ("AppData", "Local", "nucleus")

"""The Git identity payload below :data:`_CONFIG_DIR`."""
_GIT_IDENTITY = "git-identity.env"

"""The manifest naming the managed primary GPG fingerprint."""
_MANAGED_GPG_KEYS = "managed-gpg-keys"

"""The manifest carrying the fingerprint of the managed SSH public key."""
_MANAGED_SSH_KEYS = "managed-ssh-keys"

"""The manifest listing the managed SSH private key paths."""
_MANAGED_SSH_KEY_PATHS = "managed-ssh-key-paths"

"""The rclone config passphrase below :data:`_CONFIG_DIR`, as path parts."""
_RCLONE_PASS = ("secrets", "rclone-config-pass")

"""The directory below the profile that receives the ``ssh_*`` payloads."""
_SSH_DIR = ".ssh"

"""The GPG home below the profile of a user other than the invoking one."""
_GNUPG = ".gnupg"

"""The GPG variable a cross-user materialization points at :data:`_GNUPG`."""
_GNUPG_ENV = "GNUPGHOME"

"""The ownertrust value that marks a fingerprint as ultimately trusted."""
_OWNERTRUST = "6"

"""The suffix that marks an ``ssh_*`` payload as a public key."""
_PUBLIC_SUFFIX = ".pub"

"""The prefix OpenSSH puts in front of every SHA-256 key fingerprint."""
_FINGERPRINT_PREFIX = "SHA256:"

"""The label under which Windows keeps every user profile."""
_PROFILES = "Users"


class SyncSecretError(Exception):
    """A secret file whose payloads cannot be materialized."""


def sync_secret_file(
    *,
    file_path: Path,
    gpg_exe: Path,
    host_key_path: Path,
    repo_root: Path,
    sops_exe: Path,
    username: str,
    run: decrypt.Runner,
    ssh_key_fallback_path: Path | None = None,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Decrypt the SOPS file ``file_path`` and materialize its payloads.

    ``username`` names the profile receiving the payloads: ``gpg_*`` keys are
    imported into its keyring and their fingerprint is recorded, ``ssh_*`` keys
    lose the prefix and land below its ``.ssh``, and ``git_identity`` and
    ``rclone_config_pass`` become the two payload files below its nucleus
    directory. ``ssh_key_fallback_path`` is the optional transition key handed to
    :func:`nucleus_windows.secrets.decrypt.secret` as its last SSH identity.
    """
    home = _home(username, report=report, stage=stage)
    if home is None:
        raise SyncSecretError(
            f"{_COMMAND}: could not resolve home directory for user '{username}'."
        )

    config_dir = home.joinpath(*_CONFIG_DIR)
    git_identity_path = config_dir / _GIT_IDENTITY
    managed_gpg_keys_manifest = config_dir / _MANAGED_GPG_KEYS
    managed_ssh_keys_manifest = config_dir / _MANAGED_SSH_KEYS
    managed_ssh_key_paths_manifest = config_dir / _MANAGED_SSH_KEY_PATHS
    rclone_pass_path = config_dir.joinpath(*_RCLONE_PASS)
    ssh_dir = home / _SSH_DIR

    ssh_dir.mkdir(parents=True, exist_ok=True)
    config_dir.mkdir(parents=True, exist_ok=True)
    rclone_pass_path.parent.mkdir(parents=True, exist_ok=True)

    previous_gnupg_home = os.environ.get(_GNUPG_ENV)
    cross_user = username != os.environ.get("USERNAME")
    if cross_user:
        # WHY the ambient variable: exporting GNUPGHOME before decrypting means
        # the keyring fallback of sops and every gpg child below read the target
        # user's keyring rather than the invoking user's.
        target_gnupg_home = home / _GNUPG
        target_gnupg_home.mkdir(parents=True, exist_ok=True)
        os.environ[_GNUPG_ENV] = str(target_gnupg_home)

    private_key_paths: list[str] = []
    try:
        _emit(f"Processing secrets from: {file_path.name}", None)
        secrets = decrypt.secret(
            file_path=file_path,
            gpg_exe=gpg_exe,
            host_key_path=host_key_path,
            repo_root=repo_root,
            sops_exe=sops_exe,
            run=run,
            primary_ssh_key_path=ssh_key_fallback_path,
            report=report,
            stage=stage,
        )

        for name, raw in cast("Mapping[str, JSON]", secrets).items():
            value = _text(raw)

            if name.startswith("gpg_"):
                if not value.strip():
                    continue
                _sync_gpg_key(
                    gpg_exe=gpg_exe,
                    manifest=managed_gpg_keys_manifest,
                    name=name,
                    value=value,
                    report=report,
                    stage=stage,
                )
                continue

            if name.startswith("ssh_"):
                _sync_ssh_key(
                    relative=name[len("ssh_") :],
                    ssh_dir=ssh_dir,
                    ssh_key_paths=private_key_paths,
                    public_manifest=managed_ssh_keys_manifest,
                    value=value,
                    report=report,
                    stage=stage,
                )
                continue

            if name == "git_identity":
                if _write_ascii(git_identity_path, value):
                    _emit(f"  Updated Git identity payload: {name}", None)
                _restrict_acl(git_identity_path, report=report, stage=stage)
                continue

            if name == "rclone_config_pass":
                if not value.strip():
                    continue
                _sync_rclone_pass(rclone_pass_path, value, report=report, stage=stage)

        if private_key_paths:
            manifest_lines = "".join(
                f"{path}\n" for path in sorted(set(private_key_paths))
            )
            managed_ssh_key_paths_manifest.write_text(
                manifest_lines, encoding="ascii", errors="replace", newline=""
            )
            _restrict_acl(managed_ssh_key_paths_manifest, report=report, stage=stage)
    finally:
        if cross_user:
            if previous_gnupg_home is None:
                del os.environ[_GNUPG_ENV]
            else:
                os.environ[_GNUPG_ENV] = previous_gnupg_home


def _sync_gpg_key(
    *,
    gpg_exe: Path,
    manifest: Path,
    name: str,
    value: str,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Import the GPG material ``value`` and record its primary fingerprint.

    The fingerprint is read from a ``--dry-run`` show-only pass before the real
    import, and the import lands even when no fingerprint was detected, so the
    missing-fingerprint report comes after importing.
    """
    # WHY the newline: gpg reads whole lines from its input, so the trailing
    # newline ends the record.
    shown = stream.run(
        (
            str(gpg_exe),
            "--batch",
            "--import-options",
            "show-only",
            "--dry-run",
            "--with-colons",
            "--import",
            "-",
        ),
        display=stream.Display.HIDDEN,
        label=_COMMAND,
        reason=stream.HiddenReason.SECRET,
        input=f"{value}\n",
        check=False,
        report=report,
        stage=stage,
    )
    fingerprint = _first_fingerprint(shown.stdout)

    imported = stream.run(
        (str(gpg_exe), "--batch", "--import", "-"),
        display=stream.Display.HIDDEN,
        label=_COMMAND,
        reason=stream.HiddenReason.SECRET,
        input=f"{value}\n",
        check=False,
        report=report,
        stage=stage,
    )
    if not imported.ok:
        raise SyncSecretError(
            f"Failed to import GPG material '{name}'. Exit code: {imported.returncode}"
        )

    if not fingerprint:
        raise SyncSecretError(
            "Imported GPG key material but no managed primary fingerprint was "
            "detected for ownertrust enforcement."
        )

    manifest.write_text(fingerprint, encoding="ascii", errors="replace", newline="")
    _restrict_acl(manifest, report=report, stage=stage)

    trusted = stream.run(
        (str(gpg_exe), "--import-ownertrust"),
        display=stream.Display.HIDDEN,
        label=_COMMAND,
        reason=stream.HiddenReason.SECRET,
        input=f"{fingerprint}:{_OWNERTRUST}:\n",
        check=False,
        report=report,
        stage=stage,
    )
    if not trusted.ok:
        message = (
            f"ownertrust enforcement for '{fingerprint}' exited "
            f"{trusted.returncode} — key imported and manifest updated, "
            "ownertrust may need a retry"
        )
        _emit(message, Level.ERROR)
        raise SyncSecretError(message)

    _emit(f"  Imported GPG material: {name}", None)


def _sync_ssh_key(
    *,
    relative: str,
    ssh_dir: Path,
    ssh_key_paths: list[str],
    public_manifest: Path,
    value: str,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Write one ``ssh_*`` payload below ``ssh_dir`` and record what it is.

    A public key also updates the fingerprint manifest, and a changed fingerprint
    flushes the agent so the old key stops being offered.
    """
    ssh_key_path = ssh_dir / relative
    ssh_key_path.parent.mkdir(parents=True, exist_ok=True)

    if _write_ascii(ssh_key_path, value):
        _emit(f"  Updated SSH key: {relative}", None)

    _restrict_acl(ssh_key_path, report=report, stage=stage)

    if not relative.endswith(_PUBLIC_SUFFIX):
        ssh_key_paths.append(str(ssh_key_path))
        return

    try:
        fingerprint = _ssh_fingerprint(value)
        if fingerprint is None:
            return
        previous = (
            public_manifest.read_text(encoding="utf-8").strip()
            if public_manifest.exists()
            else ""
        )
        if previous != fingerprint:
            # WHY unchecked and WHY silent: skip the flush when ssh-add is not
            # installed; a failed flush is ignored.
            ssh_add = shutil.which("ssh-add")
            if ssh_add is not None:
                stream.run(
                    (ssh_add, "-D"),
                    display=stream.Display.LIVE,
                    label=_COMMAND,
                    check=False,
                    report=report,
                    stage=stage,
                )
                _emit(
                    "  Flushed SSH agent due to key rotation "
                    f"({previous} -> {fingerprint})",
                    None,
                )
        public_manifest.write_text(
            fingerprint, encoding="ascii", errors="replace", newline=""
        )
        _restrict_acl(public_manifest, report=report, stage=stage)
    except Exception as error:
        message = f"could not update SSH fingerprint manifest: {error}"
        _emit(message, Level.ERROR)
        raise SyncSecretError(message) from error


def _sync_rclone_pass(
    path: Path,
    value: str,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Write the rclone config passphrase to ``path`` when it differs."""
    existing = path.read_text(encoding="utf-8") if path.is_file() else None
    if existing == value:
        return
    path.write_text(value, encoding="utf-8", newline="")
    _restrict_acl(path, readable_only=True, report=report, stage=stage)
    _emit("  Updated rclone config passphrase", None)


def _first_fingerprint(colons: str) -> str:
    """Return the primary fingerprint in a ``--with-colons`` listing, else ``""``."""
    for line in colons.splitlines():
        if not line.startswith("fpr:"):
            continue
        parts = line.split(":")
        if len(parts) >= 10 and parts[9].strip():
            return parts[9]
    return ""


def _ssh_fingerprint(public_key: str) -> str | None:
    """Return the OpenSSH ``SHA256:`` fingerprint of a public key line, or ``None``."""
    parts = public_key.strip().split()
    if len(parts) < 2:
        return None
    digest = hashlib.sha256(base64.b64decode(parts[1])).digest()
    return _FINGERPRINT_PREFIX + base64.b64encode(digest).decode().rstrip("=")


def _write_ascii(path: Path, value: str) -> bool:
    """Write ``value`` to ``path`` when its current text differs; report a write."""
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    if existing == value:
        return False
    path.write_text(value, encoding="ascii", errors="replace", newline="")
    return True


def _restrict_acl(
    path: Path,
    *,
    readable_only: bool = False,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Restrict the ACL of ``path`` to the invoking user, read-only when asked.

    WHY: ``icacls`` with ``/inheritance:r`` and one grant is an operation on a
    security descriptor only Windows has, so a run on another host performs
    nothing there instead of inventing that privilege.
    """
    if sys.platform != "win32":
        return
    grant = "(R)" if readable_only else "(F)"
    completed = stream.run(
        (
            process.executable("icacls"),
            str(path),
            "/inheritance:r",
            "/grant:r",
            f"{_principal()}:{grant}",
        ),
        display=stream.Display.LIVE,
        label=_COMMAND,
        check=False,
        report=report,
        stage=stage,
    )
    if completed.ok:
        return
    message = f"could not restrict ACL on {path} (icacls exit {completed.returncode})"
    _emit(message, Level.ERROR)
    raise SyncSecretError(message)


def _principal() -> str:
    """Return the invoking user as ``icacls`` names it, ``DOMAIN\\user``."""
    domain = os.environ.get("USERDOMAIN", "")
    name = os.environ.get("USERNAME", "")
    return f"{domain}\\{name}" if domain else name


def _home(
    username: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> Path | None:
    """Return ``username``'s profile directory, or ``None`` when there is none.

    The invoking user answers first, then the conventional profile directory, and
    last the profile record Windows keeps, which is the only answer for a profile
    that lives elsewhere.
    """
    if (
        username == os.environ.get("USERNAME")
        and os.environ.get("USERPROFILE", "").strip()
    ):
        return Path(os.environ["USERPROFILE"])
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
                f"Where-Object {{ $_.LocalPath -match '\\\\{username}$' }} | "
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


def _text(value: JSON) -> str:
    """Return the text form of a decrypted value."""
    return "" if value is None else str(value)


def _emit(message: str, level: Level | None) -> None:
    """Write one console line for ``_COMMAND`` at ``level``."""
    output.emit(
        _COMMAND,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
