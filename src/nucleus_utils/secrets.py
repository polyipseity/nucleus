"""Materializing the current user's SOPS secret payloads during activation.

``materialize-user-secrets.sh`` decrypted ``src/secrets/users/<username>.yml``
through the shared identity chain, then routed each payload by key prefix: GPG
material into the keyring, ``ssh_*`` keys below ``~/.ssh``, the Git identity
through its include file, and the rclone passphrase below the USER root. This
module keeps that routing, the write order, every mode, and the companion
scripts that own GPG import, Git identity, and SSH fingerprint adoption.

WHY the writes avoid a temporary mode: a decrypted key must never exist briefly
world-readable, so each file is created at its final mode instead of being
written and chmodded afterwards. The decrypted plaintext is never printed.
"""

import json
import os
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, process, sops
from nucleus.core.jsonio import JSON
from nucleus_utils import secret_verify, usage
from nucleus_utils.console import error

"""Public API of this module."""
__all__ = ("run",)

"""The source root beneath the checkout and the Nix application tree.

``nucleus_utils`` sits beside ``scripts``, so the companion scripts keep
resolving from a source checkout and from the store alike.
"""
_SCRIPT_ROOT = Path(__file__).resolve().parents[1]

"""The directory holding the companion scripts this verb calls."""
_SECRETS_SCRIPTS = _SCRIPT_ROOT / "scripts" / "secrets"

"""The directories the shell created and restricted to the owner."""
_DIRECTORY_MODE = 0o700

"""The mode a managed SSH public key carries."""
_PUBLIC_KEY_MODE = 0o644

"""The mode a managed SSH private key carries."""
_PRIVATE_KEY_MODE = 0o600

"""The mode the rclone passphrase carries: owner read-only."""
_RCLONE_PASS_MODE = 0o400

"""The mode the managed SSH key path manifest carries."""
_MANIFEST_MODE = 0o600

"""The GPG home the shell resolved when ``GNUPGHOME`` was unset."""
_GNUPG_HOME_ENV = "GNUPGHOME"

"""The variable that relocates the USER data root."""
_USER_ROOT_ENV = "NUCLEUS_USER_ROOT"

"""The options :func:`_parse` accepts, each taking one value."""
_OPTIONS = (
    "--git",
    "--gpg",
    "--host-key-path",
    "--machine-age-key-path",
    "--repo-root",
    "--sops",
    "--ssh-add",
    "--ssh-keygen",
    "--username",
)


class SecretsError(Exception):
    """A payload that cannot be routed or a companion that failed."""


@dataclass(frozen=True, slots=True)
class _Request:
    """Everything one materialize pass needs, already narrowed."""

    repo_root: Path
    username: str
    gpg: str
    git: str
    ssh_keygen: str
    ssh_add: str
    sops: str
    host_key_path: Path
    machine_age_key_path: Path


def run(args: tuple[str, ...]) -> int:
    """Dispatch one ``secrets`` verb and return its exit code."""
    if not args or args[0] in ("-h", "--help"):
        sys.stdout.write(usage.SECRETS)
        return 0
    if args[0] == "materialize":
        request = _parse(args[1:])
        if request is None:
            return 1
        return _materialize(request)
    if args[0] == "verify":
        return secret_verify.run(args[1:])
    error(f"unknown verb: {args[0]}")
    sys.stderr.write(usage.SECRETS)
    return 1


def _parse(args: Sequence[str]) -> _Request | None:
    """Return the request ``args`` name, or ``None`` after reporting a bad one."""
    values: dict[str, str] = {}
    index = 0
    while index < len(args):
        token = args[index]
        if token not in _OPTIONS or index + 1 >= len(args):
            error(f"unknown option: {token}")
            sys.stderr.write(usage.SECRETS)
            return None
        values[token] = args[index + 1]
        index += 2
    for option in _OPTIONS:
        if option not in values:
            error(f"missing option: {option}")
            sys.stderr.write(usage.SECRETS)
            return None
    return _Request(
        repo_root=Path(values["--repo-root"]),
        username=values["--username"],
        gpg=values["--gpg"],
        git=values["--git"],
        ssh_keygen=values["--ssh-keygen"],
        ssh_add=values["--ssh-add"],
        sops=values["--sops"],
        host_key_path=Path(values["--host-key-path"]),
        machine_age_key_path=Path(values["--machine-age-key-path"]),
    )


def _materialize(request: _Request) -> int:
    """Decrypt the user's secret file and route every payload, reporting failures."""
    secret_file = request.repo_root.joinpath(
        "src", "secrets", "users", f"{request.username}.yml"
    )
    if not secret_file.is_file():
        return 0
    keyring = sops.default_gnupg_home()
    try:
        plaintext = sops.decrypt(
            secret_file=secret_file,
            repo_root=request.repo_root,
            sops=request.sops,
            gpg=request.gpg,
            host_key_path=request.host_key_path,
            machine_age_key_path=request.machine_age_key_path,
            gnupg_home=keyring,
        )
        document = jsonio.loads(plaintext, source=str(secret_file))
        if not isinstance(document, Mapping):
            raise SecretsError(f"{secret_file} does not hold a JSON object")
        _payloads(cast("Mapping[str, JSON]", document), request, keyring)
    except (SecretsError, OSError, sops.SopsError, ValueError) as cause:
        error(str(cause))
        return 1
    return 0


def _payloads(document: Mapping[str, JSON], request: _Request, keyring: Path) -> None:
    """Route every payload to its managed path and run the companions that own it.

    The keys are visited in sorted order, as the shell's ``jq 'keys[]'`` visited
    them, so the GPG import order and the private-key manifest are unchanged.
    """
    ssh_dir = Path.home() / ".ssh"
    config_dir = sops.default_user_root()
    secrets_dir = config_dir / "secrets"
    for directory in (ssh_dir, config_dir, secrets_dir):
        directory.mkdir(parents=True, exist_ok=True)
        directory.chmod(_DIRECTORY_MODE)
    gpg_temps: list[Path] = []
    git_identity_temp: Path | None = None
    private_key_paths: list[str] = []
    try:
        for key in sorted(document):
            if _jit_only(key):
                continue
            value = _raw(document[key])
            if key.startswith("gpg_"):
                gpg_temps.append(_temp_file(value))
            elif key.startswith("ssh_"):
                private_key_paths.extend(_ssh_payload(key, value, ssh_dir))
            elif key == "git_identity":
                git_identity_temp = _temp_file(value)
            elif key == "rclone_config_pass":
                _rclone_payload(value, secrets_dir)
        if gpg_temps:
            _run_script(
                _SECRETS_SCRIPTS / "import-gpg-key.sh",
                (str(keyring), request.gpg, *(str(path) for path in gpg_temps)),
            )
        if git_identity_temp is not None:
            _run_script(
                _SECRETS_SCRIPTS / "configure-git-identity.sh",
                (str(git_identity_temp), request.git),
            )
            git_identity_temp.unlink(missing_ok=True)
            git_identity_temp = None
        _write(
            config_dir / "managed-ssh-key-paths",
            "".join(f"{path}\n" for path in private_key_paths),
            _MANIFEST_MODE,
        )
        primary_public_key = ssh_dir / f"ssh_personal_{request.username}.pub"
        if primary_public_key.is_file():
            _run_script(
                _SECRETS_SCRIPTS / "adopt-ssh-key.sh",
                (
                    str(primary_public_key),
                    request.ssh_keygen,
                    request.ssh_add,
                ),
            )
    finally:
        for temp in gpg_temps:
            temp.unlink(missing_ok=True)
        if git_identity_temp is not None:
            git_identity_temp.unlink(missing_ok=True)


def _ssh_payload(key: str, value: str, ssh_dir: Path) -> tuple[str, ...]:
    """Write one ``ssh_*`` payload and return its private path when it is one.

    The target is removed first so a stale sops-nix symlink from an older
    generation is replaced rather than written through.
    """
    relative = key[len("ssh_") :]
    target = ssh_dir / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.unlink(missing_ok=True)
    if relative.endswith(".pub"):
        _write(target, f"{value}\n", _PUBLIC_KEY_MODE)
        return ()
    _write(target, f"{value}\n", _PRIVATE_KEY_MODE)
    return (str(target),)


def _rclone_payload(value: str, secrets_dir: Path) -> None:
    """Write the rclone passphrase, replacing a read-only file from a prior run.

    WHY the removal: the 0400 mode would otherwise make opening the path for
    writing fail with permission denied, exactly as the shell's redirect did.
    """
    target = secrets_dir / "rclone-config-pass"
    target.unlink(missing_ok=True)
    _write(target, value, _RCLONE_PASS_MODE)


def _jit_only(key: str) -> bool:
    """Return whether ``key`` feeds a runtime consumer instead of a file."""
    return key == "sops" or key.startswith("jellyfin_") or key.startswith("vm_guest_")


def _raw(value: JSON) -> str:
    """Render ``value`` as ``jq -r`` rendered it: raw text for a string."""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, indent=2)


def _write(path: Path, text: str, mode: int) -> None:
    """Write ``text`` to ``path`` created at ``mode``, never wider first."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        os.fchmod(descriptor, mode)
        with os.fdopen(descriptor, "wb", closefd=False) as handle:
            handle.write(text.encode("utf-8"))
    finally:
        os.close(descriptor)


def _temp_file(text: str) -> Path:
    """Write ``text`` to a private temporary file and return its path."""
    descriptor, name = tempfile.mkstemp()
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "wb", closefd=False) as handle:
            handle.write(text.encode("utf-8"))
    finally:
        os.close(descriptor)
    return Path(name)


def _run_script(script: Path, arguments: Sequence[str]) -> None:
    """Run one companion script, forwarding its output, and fail on its status."""
    completed = process.run((str(script), *arguments), check=False)
    sys.stdout.write(completed.stdout)
    sys.stderr.write(completed.stderr)
    if not completed.ok:
        raise SecretsError(f"{script.name} exited with status {completed.returncode}")
