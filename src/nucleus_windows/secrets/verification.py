"""Post-apply secret health check for SOPS file recipient verification.

The five checks run in order, reporting every console line and failure message
under :data:`_COMMAND`. SOPS recipient checks read unencrypted metadata, but a
managed private SSH key is probed directly, so an unparsable key fails here as it
does on POSIX.
"""

import contextlib
import os
import re
import shutil
import sys
import tempfile
from collections.abc import Generator
from pathlib import Path

from nucleus.core import output, process, stream
from nucleus.core.output import Level
from nucleus_windows.secrets import ssh_age

"""Public API of this module."""
__all__ = ("SecretVerificationError", "check_managed_ssh_private_key", "verify_secrets")

"""The command label every console line of this module carries."""
_COMMAND = "verification"

"""Prefix of every failure message, naming the command that reports it."""
_ERROR = f"{_COMMAND}: ERROR — "

"""The per-user directory below the profile that holds every manifest."""
_CONFIG_DIR = ("AppData", "Local", "nucleus")

"""The manifest naming the managed primary GPG fingerprint."""
_MANAGED_GPG_KEYS = "managed-gpg-keys"

"""The manifest carrying the fingerprint of the managed SSH public key."""
_MANAGED_SSH_KEYS = "managed-ssh-keys"

"""The manifest listing the managed SSH private key paths."""
_MANAGED_SSH_KEY_PATHS = "managed-ssh-key-paths"

"""The Git identity payload below :data:`_CONFIG_DIR`."""
_GIT_IDENTITY = "git-identity.env"

"""The directory below the profile that holds the ``ssh_*`` payloads."""
_SSH_DIR = ".ssh"

"""The prefix the materialized personal SSH key pair carries."""
_PERSONAL_SSH_KEY = "ssh_personal_"

"""The suffix that marks an ``ssh_*`` payload as a public key."""
_PUBLIC_SUFFIX = ".pub"

"""The system-wide SOPS file directly below the secrets directory."""
_SYSTEM_YML = "system.yml"

"""The per-user SOPS directory below the secrets directory, holding ``*.yml``."""
_USERS_SECRETS = "users"

"""The secret YAML extension the per-user directory is checked for."""
_SECRET_SUFFIX = ".yml"

"""The overlay tree below the repository root that may hold encrypted wallpapers."""
_USERS_ROOT = ("src", "users")

"""The overlay entry holding SOPS-encrypted wallpaper blobs."""
_ENCRYPTED = ("wallpapers", "encrypted")

"""The extension an encrypted wallpaper blob carries."""
_BLOB_SUFFIX = ".sops"

"""The header line that separates a private key from a bare ``.pub`` file."""
_PRIVATE_KEY_HEADER = re.compile(r"^-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----$")

"""The metadata line SOPS writes a recipient fingerprint to, in either encoding."""
_FP_LINE = re.compile(r'(?:\s+fp:|\s*"fp":)\s', re.IGNORECASE)

"""The fingerprint inside such a line."""
_FP = re.compile(r"[0-9A-Fa-f]{40,}")

"""The directory separator either host may spell, for the wallpaper path match."""
_SEPARATOR = re.compile(r"[\\/]")

"""The label under which Windows keeps every user profile."""
_PROFILES = "Users"

"""The variable PowerShell sets to the invoking user's profile directory."""
_HOME_ENV = "HOME"

"""The name the probe gives its symlink inside the private temp directory."""
_PROBE_LINK = "key"

"""The diagnostic reported when ssh-keygen failed without writing to stderr."""
_NO_DIAGNOSTIC = "ssh-keygen wrote no diagnostic to stderr"


class SecretVerificationError(Exception):
    """A check that found managed secret material missing, invalid, or unregistered."""


def check_managed_ssh_private_key(
    *,
    private_key_path: Path,
    ssh_keygen_exe: Path,
    timeout_seconds: int = 15,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Probe one managed SSH private key for validity, raising when it is unusable.

    A file that exists is not a key that works: an unparsable private key makes
    ssh report "invalid format" and fall back to no authentication, and a running
    agent hides that by answering first. ``ssh_keygen_exe -l`` reads the
    cleartext public-key blob out of the openssh-key-v1 container, so a
    passphrase-protected key passes, nothing prompts, and stdin is never read.
    ``timeout_seconds`` bounds the probe: an unbounded wait would stall apply.
    """
    # A double quote in the path would parse as an argument separator, probing
    # some other file. Refuse it loudly.
    if '"' in str(private_key_path):
        raise SecretVerificationError(
            f"{_ERROR}managed SSH private key path '{private_key_path}' contains a "
            "double quote, which cannot be passed to ssh-keygen safely."
        )

    # WHY the header first: -l accepts a bare .pub file as readily as a private
    # key, and an absent or unreadable file has to be rejected by name either way,
    # which a plain existence probe would not do for a directory.
    if not private_key_path.is_file():
        raise SecretVerificationError(
            f"{_ERROR}managed SSH private key at '{private_key_path}' does not exist "
            "or is not a regular file; fix the SOPS value or re-run the secret "
            "materialization."
        )
    header_line = _first_line(private_key_path)
    if not _PRIVATE_KEY_HEADER.fullmatch(header_line):
        raise SecretVerificationError(
            f"{_ERROR}managed SSH private key at '{private_key_path}' does not start "
            f"with an OpenSSH private key header (found: '{header_line}'); "
            "ssh-keygen -l would accept a public key file here, so this is rejected "
            "before the probe. Fix the SOPS value or re-run the secret "
            "materialization."
        )

    with _staged_probe_link(private_key_path) as probe_link:
        completed = _run_probe(
            probe_link,
            private_key_path,
            ssh_keygen_exe,
            timeout_seconds,
            report=report,
            stage=stage,
        )

    # WHY stdout only: the exit code is not the signal, an empty fingerprint line
    # is, exactly as the POSIX probe does.
    if completed.stdout.strip():
        return
    diagnostic = completed.stderr.strip() or _NO_DIAGNOSTIC
    raise SecretVerificationError(
        f"{_ERROR}managed SSH private key at '{private_key_path}' is not a valid "
        "OpenSSH private key (ssh-keygen -l reported no fingerprint, so OpenSSH "
        f"cannot read it): {diagnostic}; fix the SOPS value or re-run the secret "
        "materialization."
    )


def verify_secrets(
    *,
    gpg_exe: Path,
    host_key_path: Path,
    repo_root: Path,
    secrets_dir: Path,
    ssh_keygen_exe: Path,
    username: str,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Run the five post-apply checks over the managed material of ``username``.

    In order: materialization sanity with a validity probe per managed private
    key, GPG key presence, the GPG recipient of every SOPS file, the personal SSH
    age recipient of every SOPS file, and machine SSH host key existence.
    ``secrets_dir`` and ``repo_root`` locate the SOPS files. Only the last check
    is advisory, because a first bootstrap may not have registered the host key.
    """
    _emit("running post-apply secret verification...", None)

    home = _home(username, report=report, stage=stage)
    if home is None:
        raise SecretVerificationError(
            f"{_ERROR}could not resolve home directory for user '{username}'."
        )

    config_dir = home.joinpath(*_CONFIG_DIR)
    managed_gpg_keys_manifest = config_dir / _MANAGED_GPG_KEYS
    managed_ssh_keys_manifest = config_dir / _MANAGED_SSH_KEYS
    managed_ssh_key_paths_manifest = config_dir / _MANAGED_SSH_KEY_PATHS
    git_identity_path = config_dir / _GIT_IDENTITY
    ssh_dir = home / _SSH_DIR
    ssh_key_path = ssh_dir / f"{_PERSONAL_SSH_KEY}{username}"
    ssh_public_key_path = ssh_dir / f"{_PERSONAL_SSH_KEY}{username}{_PUBLIC_SUFFIX}"

    sops_test_files = _sops_files(secrets_dir=secrets_dir, repo_root=repo_root)

    # 1. Materialization sanity.
    _emit("[1/5] checking secret materialization...", None)
    for sanity_path in (
        ssh_key_path,
        ssh_public_key_path,
        managed_gpg_keys_manifest,
        managed_ssh_keys_manifest,
        managed_ssh_key_paths_manifest,
        git_identity_path,
    ):
        if not sanity_path.exists() or sanity_path.stat().st_size == 0:
            raise SecretVerificationError(
                f"{_ERROR}managed secret artefact missing or empty: {sanity_path}"
            )

    # WHY probe each key: existence is not validity, and probing names the
    # offending key file instead of the manifest as a whole.
    for managed_key_line in _lines(managed_ssh_key_paths_manifest):
        if not managed_key_line.strip():
            continue
        managed_key_path = Path(managed_key_line.strip())
        if not managed_key_path.is_file() or managed_key_path.stat().st_size == 0:
            raise SecretVerificationError(
                f"{_ERROR}managed SSH private key missing or empty: {managed_key_path}"
            )
        check_managed_ssh_private_key(
            private_key_path=managed_key_path,
            ssh_keygen_exe=ssh_keygen_exe,
            report=report,
            stage=stage,
        )
    _emit("[1/5] materialization sanity: OK", None)

    # 2. GPG key presence.
    _emit("[2/5] checking GPG key presence...", None)
    managed_fingerprint = _read(managed_gpg_keys_manifest).strip()
    if not managed_fingerprint:
        raise SecretVerificationError(
            f"{_ERROR}managed-gpg-keys manifest is empty; gpg-import may have failed."
        )
    all_secret_key_fingerprints = _secret_key_listing(
        gpg_exe, report=report, stage=stage
    )
    if not _mentions(all_secret_key_fingerprints, managed_fingerprint):
        raise SecretVerificationError(
            f"{_ERROR}managed GPG key {managed_fingerprint} not in keyring after "
            "materialization."
        )
    _emit(f"[2/5] GPG key presence: OK ({managed_fingerprint})", None)

    # 3. GPG SOPS recipient check for all SOPS files.
    #
    # WHY the subkey: SOPS records the encryption subkey fingerprint in fp:, and
    # comparing the primary fingerprint directly gives false failures when SOPS
    # chose a subkey. Together with check 2 this confirms GPG holds the private
    # key material.
    # WHY two formats: YAML SOPS files store fp unquoted and whitespace-prefixed,
    # binary blobs (wallpapers) store it JSON-quoted.
    _emit("[3/5] checking GPG recipient registration in all SOPS files...", None)
    gpg_failures: list[str] = []
    for sops_file in sops_test_files:
        # WHY one pattern: it matches both YAML (\s+fp:) and JSON ("fp":), and the
        # hex match extracts the fingerprint without a quote-stripping step.
        fp_line = next(
            (line for line in _lines(sops_file) if _FP_LINE.search(line)), ""
        )
        found = _FP.search(fp_line)
        sops_gpg_fingerprint = found.group() if found is not None else ""
        if not sops_gpg_fingerprint or not _mentions(
            all_secret_key_fingerprints, sops_gpg_fingerprint
        ):
            gpg_failures.append(sops_file.name)
    if gpg_failures:
        raise SecretVerificationError(
            f"{_ERROR}GPG SOPS decryption check failed for: "
            f"{', '.join(gpg_failures)}; managed GPG key may not be registered in "
            ".sops.yaml."
        )
    _emit("[3/5] GPG SOPS recipient check: OK", None)

    # 4. Personal SSH age recipient check for all SOPS files.
    #
    # The age key is derived from the public key, so no passphrase is needed, and
    # searching for the bare value covers both the YAML and JSON encodings.
    _emit(
        "[4/5] checking personal SSH age recipient registration in all SOPS files...",
        None,
    )
    if not ssh_public_key_path.exists():
        raise SecretVerificationError(
            f"{_ERROR}managed personal SSH public key not found at "
            f"{ssh_public_key_path}; cannot derive age public key for recipient "
            "check."
        )
    ssh_age_public_key = ssh_age.age_recipient(_read(ssh_public_key_path).strip())
    ssh_failures = [
        sops_file.name
        for sops_file in sops_test_files
        if not _mentions(_read(sops_file), ssh_age_public_key)
    ]
    if ssh_failures:
        raise SecretVerificationError(
            f"{_ERROR}personal SSH key age-backend SOPS decryption check failed "
            f"for: {', '.join(ssh_failures)}; SSH key may not be registered in "
            ".sops.yaml as an age recipient."
        )
    _emit(f"[4/5] SSH age SOPS recipient check: OK ({ssh_age_public_key})", None)

    # 5. Machine SSH host key existence, advisory only.
    _emit("[5/5] checking machine SSH host key...", None)
    if not host_key_path.exists():
        _emit(
            f"{host_key_path} missing; this machine cannot be the primary SOPS age "
            "recipient until the host key is registered in .sops.yaml.",
            Level.WARNING,
        )
    else:
        _emit(f"[5/5] machine SSH host key: present ({host_key_path})", None)

    _emit("post-apply secret verification passed.", None)


@contextlib.contextmanager
def _staged_probe_link(private_key_path: Path) -> Generator[Path]:
    """Yield a symlink to ``private_key_path`` inside a private temp directory.

    WHY the symlink: given the managed key path directly, ``ssh-keygen -l``
    prefers the sibling ``<key>.pub`` and reports THAT fingerprint without opening
    the private key, so a corrupt private key beside a valid ``.pub`` would read
    as fine. A symlink has no sibling to be picked up, and unlike a copy it never
    puts key material in a second place. The directory is removed afterwards.
    """
    # WHY one function for this side effect: the staged link is the probe's only
    # filesystem write, and on Windows creating it needs symlink privilege.
    probe_dir = Path(tempfile.mkdtemp(prefix="nucleus-key-probe-"))
    probe_link = probe_dir / _PROBE_LINK
    try:
        probe_link.symlink_to(private_key_path)
    except OSError as error:
        # WHY silent about the removal: staging already failed and the raise
        # below names it; a failed removal leaks an empty temp directory.
        shutil.rmtree(probe_dir, ignore_errors=True)
        raise SecretVerificationError(
            f"{_ERROR}could not stage managed SSH private key "
            f"'{private_key_path}' for probing: {error}"
        ) from error
    try:
        yield probe_link
    finally:
        # The temp directory holds only the symlink, never key material.
        shutil.rmtree(probe_dir, ignore_errors=True)


def _run_probe(
    probe_link: Path,
    private_key_path: Path,
    ssh_keygen_exe: Path,
    timeout_seconds: int,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> process.Completed:
    """Return the bounded ``ssh-keygen -l`` run over ``probe_link``.

    WHY the empty stdin: closing it before waiting keeps nothing the probe writes
    from stalling on an unanswered read. A run past ``timeout_seconds`` is ended
    and reported rather than allowed to hang activation.
    """
    try:
        return stream.run(
            (str(ssh_keygen_exe), "-l", "-f", str(probe_link)),
            display=stream.Display.HIDDEN,
            label=_COMMAND,
            reason=stream.HiddenReason.SECRET,
            input="",
            timeout=timeout_seconds,
            check=False,
            report=report,
            stage=stage,
        )
    except TimeoutError as error:
        raise SecretVerificationError(
            f"{_ERROR}ssh-keygen did not exit within {timeout_seconds} s while "
            f"probing managed SSH private key '{private_key_path}'; refusing to "
            "continue, because an unbounded wait would stall apply."
        ) from error


def _sops_files(*, secrets_dir: Path, repo_root: Path) -> tuple[Path, ...]:
    """Return the SOPS files to check: system, per-user YAMLs, then wallpaper blobs."""
    files: list[Path] = []
    system_yml = secrets_dir / _SYSTEM_YML
    if system_yml.is_file():
        files.append(system_yml)
    users_secrets = secrets_dir / _USERS_SECRETS
    if users_secrets.exists():
        files.extend(
            sorted(
                entry
                for entry in users_secrets.glob(f"*{_SECRET_SUFFIX}")
                if entry.is_file()
            )
        )
    users_root = repo_root.joinpath(*_USERS_ROOT)
    if users_root.exists():
        files.extend(
            sorted(
                entry
                for entry in users_root.rglob(f"*{_BLOB_SUFFIX}")
                if entry.is_file() and _encrypted_blob(entry)
            )
        )
    return tuple(files)


def _encrypted_blob(path: Path) -> bool:
    """Return whether ``path`` sits below the overlay's ``wallpapers/encrypted``."""
    parts = _SEPARATOR.split(str(path))
    return any(
        tuple(parts[index : index + 2]) == _ENCRYPTED for index in range(len(parts) - 1)
    )


def _secret_key_listing(
    gpg_exe: Path, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> str:
    """Return the merged stdout and stderr of the keyring's secret-key listing."""
    completed = stream.run(
        (str(gpg_exe), "--with-colons", "--no-autostart", "--list-secret-keys"),
        display=stream.Display.HIDDEN,
        label=_COMMAND,
        reason=stream.HiddenReason.SECRET,
        check=False,
        report=report,
        stage=stage,
    )
    return "\n".join(part for part in (completed.stdout, completed.stderr) if part)


def _mentions(text: str, needle: str) -> bool:
    """Return whether ``text`` carries ``needle``, ignoring case."""
    return needle.casefold() in text.casefold()


def _first_line(path: Path) -> str:
    """Return the first line of ``path`` without its line ending, ``""`` when empty."""
    with path.open(encoding="utf-8", errors="replace") as stream:
        return stream.readline().rstrip("\r\n")


def _lines(path: Path) -> list[str]:
    """Return the lines of ``path``."""
    return _read(path).splitlines()


def _read(path: Path) -> str:
    """Return the text of ``path``, replacing bytes no encoding can carry."""
    return path.read_text(encoding="utf-8", errors="replace")


def _home(
    username: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> Path | None:
    """Return ``username``'s profile directory, or ``None`` when there is none.

    The invoking user answers first, then the conventional profile directory, and
    last the profile record Windows keeps, which is the only answer for a profile
    that lives elsewhere.
    """
    if username == os.environ.get("USERNAME") and os.environ.get(_HOME_ENV, "").strip():
        return Path(os.environ[_HOME_ENV])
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
