"""Machine age key auto-registration for SOPS decryption on this host.

:func:`register_host_age_key` derives this machine's age public key from its SSH
host public key, inserts it into ``.sops.yaml`` when missing, and rewraps every
SOPS-encrypted file. Idempotent, because a registered key returns immediately.

Insertion preserves the line-ending style found in ``.sops.yaml`` and lands above
the machine-key marker; a missing marker fails fast. ``sops updatekeys`` needs
the primary GPG key in the keyring to re-encrypt data keys for all recipients.
"""

import socket
import sys
from pathlib import Path

from nucleus.core import output, stream
from nucleus.core.identity import SOPS
from nucleus.core.output import Level
from nucleus_windows.secrets import ssh_age

"""Public API of this module."""
__all__ = ("HostAgeKeyError", "register_host_age_key")

"""The command label every line of this module carries."""
_COMMAND = SOPS.name

"""The comment that separates machine recipients from the personal SSH backup key."""
_MARKER = "    # -- machine keys end; personal SSH backup key below --"

"""The prefix of the recipient line the insertion writes above the marker."""
_KEY_LINE_PREFIX = "    - "

"""The per-user secret directory below the secrets directory, holding ``*.yml``."""
_USERS_SECRETS = "users"

"""The secret YAML extension the rewrap accepts inside the per-user directory."""
_SECRET_SUFFIX = ".yml"

"""The overlay tree below the repository root that may hold encrypted wallpapers."""
_USERS_ROOT = ("src", "users")

"""The overlay entry holding SOPS-encrypted wallpaper blobs."""
_ENCRYPTED = ("wallpapers", "encrypted")

"""The extension an encrypted wallpaper blob carries."""
_BLOB_SUFFIX = ".sops"


class HostAgeKeyError(Exception):
    """A registration that cannot complete: a missing marker or a failed rewrap."""


def register_host_age_key(
    *,
    machine_ssh_host_key_pub_path: Path,
    sops_exe: Path,
    sops_yaml_path: Path,
    secrets_dir: Path,
    repo_root: Path,
    report: stream.Report | None = None,
    stage: str = "apply",
) -> None:
    """Register this machine's age recipient in ``sops_yaml_path`` and rewrap.

    ``machine_ssh_host_key_pub_path`` is the SSH host public key whose age
    recipient is registered; a missing file only warns, because a freshly
    installed system may not have its host key yet. An already registered key
    returns immediately. Otherwise the recipient is inserted above the marker
    comment, every ``*.yml`` below ``secrets_dir/users`` and every encrypted
    wallpaper blob below ``repo_root/src/users`` is rewrapped with
    ``sops_exe updatekeys --yes``, and the reminder to commit is printed.
    """
    if not machine_ssh_host_key_pub_path.is_file():
        _emit(
            f"{machine_ssh_host_key_pub_path} not found, "
            "skipping machine age key auto-registration.",
            Level.WARNING,
        )
        return

    # Conversion is passphrase-free: only the public key is read.
    age_public_key = ssh_age.age_recipient(_read(machine_ssh_host_key_pub_path).strip())

    # Idempotency: skip insertion and rewrap when this machine is registered.
    raw_content = _read(sops_yaml_path)
    if age_public_key in raw_content:
        _emit(
            "machine age key already registered in .sops.yaml, "
            "skipping auto-registration.",
            None,
        )
        return

    _emit(
        "registering machine age key in .sops.yaml and rewrapping SOPS files...", None
    )

    # .sops.yaml is committed from POSIX with LF, so write back the style found
    # rather than producing a CRLF diff that needs a manual fixup.
    eol = "\r\n" if "\r\n" in raw_content else "\n"

    if _MARKER not in raw_content:
        # WHY local binding: the marker sentinel is data that legitimately carries
        # a semicolon, so the wording rule must not treat it as message text.
        expected_marker = _MARKER
        raise HostAgeKeyError(
            "sops: ERROR — .sops.yaml marker comment not found, "
            "cannot insert machine age key.  "
            f"Expected: '{expected_marker}'.  "
            "Ensure the marker is present in .sops.yaml."
        )
    inserted = f"{_KEY_LINE_PREFIX}{age_public_key}{eol}{_MARKER}"
    _write(sops_yaml_path, raw_content.replace(_MARKER, inserted))

    # Verify the insertion: replace can silently do nothing on an encoding
    # mismatch or unexpected whitespace in the marker.
    if age_public_key not in _read(sops_yaml_path):
        raise HostAgeKeyError(
            "sops: ERROR — failed to insert machine age key into .sops.yaml, "
            "verify the marker comment is present and the file encoding is UTF-8."
        )

    # Rewrap per-user secret YAMLs, and the current wallpaper blobs, which are
    # dynamic, so the new machine recipient can decrypt them.
    for sops_file in _sops_files(secrets_dir=secrets_dir, repo_root=repo_root):
        _emit(f"sops updatekeys {sops_file}", None)
        completed = stream.run(
            (str(sops_exe), "updatekeys", "--yes", str(sops_file)),
            display=stream.Display.LIVE,
            label=_COMMAND,
            check=False,
            report=report,
            stage=stage,
        )
        if not completed.ok:
            # Surface sops stderr so the operator can diagnose GPG import failures.
            _emit(f"{completed.stdout}{completed.stderr}", Level.ERROR)
            raise HostAgeKeyError(
                f"sops: ERROR — sops updatekeys failed for {sops_file}.  "
                "Ensure the primary GPG key is imported first: "
                "gpg --import <backup-key-file>"
            )

    _emit("machine age key registered and SOPS files rewrapped.", None)
    _emit("Commit the changes before deploying to other machines:", None)
    _emit("  git add .sops.yaml src/secrets src/users", None)
    _emit(
        f'  git commit -m "chore: register {socket.gethostname()} machine age key"',
        None,
    )


def _sops_files(*, secrets_dir: Path, repo_root: Path) -> tuple[Path, ...]:
    """Return the files to rewrap: per-user secret YAMLs, then wallpaper blobs."""
    files: list[Path] = []
    users_secrets = secrets_dir / _USERS_SECRETS
    if users_secrets.is_dir():
        files.extend(
            sorted(
                entry
                for entry in users_secrets.glob(f"*{_SECRET_SUFFIX}")
                if entry.is_file()
            )
        )
    users_root = repo_root.joinpath(*_USERS_ROOT)
    if users_root.is_dir():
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
    parts = path.parts
    return any(
        parts[index : index + 2] == _ENCRYPTED for index in range(len(parts) - 1)
    )


def _read(path: Path) -> str:
    """Return UTF-8 text of ``path`` with its line endings left as written."""
    return path.read_text(encoding="utf-8", newline="")


def _write(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` as UTF-8 with the line endings it already carries."""
    # WHY: Python's text mode translates every ``\n`` to the platform newline,
    # which on Windows would rewrite the committed file as CRLF, so writing with
    # ``newline=""`` keeps the style found in the file.
    path.write_text(text, encoding="utf-8", newline="")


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
