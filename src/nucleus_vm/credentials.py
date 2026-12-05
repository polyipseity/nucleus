"""Resolving the guest credentials the manifest deliberately does not hold.

Guest credentials come from the per-user SOPS secret file named by the user
registry's ``vmGuest`` keys. The shell resolved them at runtime so the
plaintext never reaches the manifest or the flake; the port keeps that boundary
and only ever hands the values to a child's environment.
"""

import hashlib
import os
import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, process
from nucleus_vm import console

"""Public API of this module."""
__all__ = ("Credentials", "FingerprintError", "resolve", "ssh_public_key")

"""The environment variable that names the secret owner explicitly."""
_OWNER_ENV = "NUCLEUS_VM_SECRET_OWNER"


class FingerprintError(Exception):
    """The guest SSH key manifest is missing, so no key can be offered."""


@dataclass(frozen=True, slots=True)
class Credentials:
    """One user's guest username, password, optional key, and drift fingerprint."""

    owner: str
    username: str
    password: str
    ssh_public_key: str | None

    @property
    def fingerprint(self) -> str:
        """Return the drift fingerprint ``vm_guest_credentials_hash`` produced."""
        material = f"{self.username}\n{self.password}".encode()
        return hashlib.sha256(material).hexdigest()


def resolve(repo_root: Path, host: str) -> Credentials:
    """Return the per-user guest credentials from the SOPS secret file.

    Raises:
        VmError: On every failure the shell reported: no owner, no ``sops``, an
            unreadable registry, a missing secret file, missing key references,
            a failed decryption, or missing secret values.
    """
    owner = _owner()
    if not owner:
        console.error(
            "could not determine the per-user VM secret owner "
            "(set NUCLEUS_VM_SECRET_OWNER to override)"
        )
    sops = shutil.which("sops")
    if sops is None:
        console.error(
            "sops not found in PATH; cannot resolve VM guest credentials from SOPS"
        )
    registry = _registry(repo_root, host)
    secret_file = repo_root / "src" / "secrets" / "users" / f"{owner}.yml"
    if not secret_file.is_file():
        console.error(f"per-user VM secret file not found: {secret_file}")
    username_key, password_key = _secret_keys(registry, owner)
    values = _decrypt(repo_root, secret_file, sops)
    username = _value(values, username_key)
    password = _value(values, password_key)
    if not username or not password:
        console.error(
            f"vmGuest secret values are missing in {secret_file} for user {owner}"
        )
    # WHY: a missing key manifest or key is reported and tolerated, because a
    # NixOS guest can still authenticate with the password the secret holds.
    try:
        key = ssh_public_key(username, repo_root)
    except FingerprintError as error:
        console.error_line(str(error))
        key = None
    return Credentials(
        owner=owner,
        username=username,
        password=password,
        ssh_public_key=key,
    )


def ssh_public_key(username: str, repo_root: Path) -> str | None:
    """Return the first readable guest SSH public key, or ``None``.

    ``staticRelativePaths`` win over ``usernameRelativePathTemplates``; every
    path is relative to ``~/.ssh``.

    Raises:
        FingerprintError: When the key manifest itself is missing or malformed.
    """
    manifest = (
        repo_root / "src" / "modules" / "vms" / "vm-guest-ssh-public-key-paths.json"
    )
    if not manifest.is_file():
        raise FingerprintError(f"guest SSH public key manifest not found: {manifest}")
    document = _object(jsonio.read(manifest), str(manifest))
    home = Path.home() / ".ssh"
    for relative in _strings(document.get("staticRelativePaths")):
        key = _readable(home / relative)
        if key is not None:
            return key
    if username:
        for template in _strings(document.get("usernameRelativePathTemplates")):
            key = _readable(home / template.replace("{username}", username))
            if key is not None:
                return key
    return None


def _owner() -> str:
    """Return the explicit owner, then the session user, then ``id -un``."""
    override = os.environ.get(_OWNER_ENV)
    if override:
        return override
    user = os.environ.get("USER")
    if user:
        return user
    if shutil.which("id") is None:
        return ""
    return process.run(("id", "-un"), check=False).stdout.strip()


def _registry(repo_root: Path, host: str) -> Mapping[str, jsonio.JSON]:
    """Return the assembled user registry the loader prints."""
    loader = repo_root / "src" / "scripts" / "lib" / "load-user-registry.sh"
    completed = process.run(
        (str(loader), "--host", host, "--repo-root", str(repo_root)), check=False
    )
    if not completed.ok:
        console.error(f"failed to assemble user registry from {repo_root}/src/users")
    return _object(jsonio.loads(completed.stdout, source=str(loader)), str(loader))


def _secret_keys(registry: Mapping[str, jsonio.JSON], owner: str) -> tuple[str, str]:
    """Return the two ``vmGuest`` secret keys the registry names for ``owner``."""
    entry = _object(registry.get(owner), f"user registry entry '{owner}'")
    guest = _object(entry.get("vmGuest"), f"user registry entry '{owner}'.vmGuest")
    username = _optional_text(guest.get("usernameSecretKey"))
    password = _optional_text(guest.get("passwordSecretKey"))
    if not username or not password:
        console.error(
            "vmGuest secret-key references are missing for user "
            f"{owner} in user registry"
        )
    return username, password


def _decrypt(
    repo_root: Path, secret_file: Path, sops: str
) -> Mapping[str, jsonio.JSON]:
    """Return the plaintext secret document ``decrypt-sops.sh`` prints."""
    decrypt = repo_root / "src" / "scripts" / "secrets" / "decrypt-sops.sh"
    gpg = shutil.which("gpg")
    if gpg is None:
        console.error(f"failed to decrypt per-user VM secret file: {secret_file}")
    completed = process.run(
        (
            str(decrypt),
            "--repo-root",
            str(repo_root),
            "--sops-file",
            str(secret_file),
            "--sops-bin",
            sops,
            "--gpg-bin",
            gpg,
        ),
        check=False,
    )
    if not completed.ok:
        console.error(f"failed to decrypt per-user VM secret file: {secret_file}")
    return _object(
        jsonio.loads(completed.stdout, source=str(secret_file)), str(secret_file)
    )


def _value(values: Mapping[str, jsonio.JSON], key: str) -> str:
    """Return ``values[key]`` when it is a string, else the empty string."""
    value = values.get(key)
    return value if isinstance(value, str) else ""


def _object(value: jsonio.JSON | None, field: str) -> Mapping[str, jsonio.JSON]:
    """Return ``value`` as a string-keyed object, or abandon the run naming ``field``."""
    if not isinstance(value, Mapping):
        raise console.VmError(f"{field} is not a JSON object")
    # WHY the cast: the recursive `JSON` alias loses its type arguments.
    return cast("Mapping[str, jsonio.JSON]", value)


def _strings(value: jsonio.JSON | None) -> tuple[str, ...]:
    """Return ``value`` as a tuple of strings, or the empty tuple."""
    if not isinstance(value, list):
        return ()
    return tuple(item for item in value if isinstance(item, str))


def _optional_text(value: jsonio.JSON | None) -> str:
    """Return ``value`` when it is a string, else the empty string."""
    return value if isinstance(value, str) else ""


def _readable(path: Path) -> str | None:
    """Return the text of ``path`` when it is a readable file, else ``None``."""
    if not path.is_file() or not os.access(path, os.R_OK):
        return None
    return path.read_text(encoding="utf-8")
