"""Verifying that this host can decrypt every registered SOPS file.

``verify`` runs after the materialization pass and checks five things in order:
every managed artefact exists, every managed SSH private key is a key OpenSSH can
parse, every managed GPG key is in the keyring, every SOPS file names that
keyring's recipient, and every SOPS file names this host's personal SSH age
recipient. The machine age key is a warning because bootstrap registers it on a
later run. The probe reads a private key through a sibling-free symlink.

No secret is read for its content: a probe proves the file parses, and no
decrypted value is printed or written.
"""

import os
import re
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import cli as core_cli
from nucleus.core import jsonio, sops, stream
from nucleus.core.cli import Parsed, UsageError
from nucleus.core.jsonio import JSON
from nucleus_utils.console import error, warn
from nucleus_utils.spec import COMMAND_SPEC

"""Public API of this module."""
__all__ = ("VerifyError", "run")

"""The PEM header line an OpenSSH private key carries."""
_PEM_HEADER = re.compile(r"^-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----$")

"""The `dump` field markers a SOPS file puts its GPG recipient fingerprint after."""
_FINGERPRINT_MARKER = re.compile(r"\sfp: |\"fp\": ")

"""The GPG recipient fingerprint a SOPS file names."""
_FINGERPRINT = re.compile(r"[0-9A-Fa-f]{40,}")

"""The label every secrets command line carries."""
_LABEL = "secrets"

"""The options :func:`run` accepts, each taking one value."""
_OPTIONS = (
    "--git-identity",
    "--gpg",
    "--gnupg-home",
    "--managed-gpg-keys",
    "--managed-ssh-key-paths",
    "--managed-ssh-keys",
    "--sops-files",
    "--ssh-keygen",
    "--ssh-private-key",
    "--ssh-public-key",
    "--ssh-to-age",
)


class VerifyError(Exception):
    """A check that proves this host cannot decrypt a registered SOPS file."""


@dataclass(frozen=True, slots=True)
class _SopsFile:
    """One registered SOPS file and the name a failure reports it under."""

    path: Path
    """The file whose recipient list is checked."""

    display_name: str
    """The name the failure line names, as Nix labelled it."""


@dataclass(frozen=True, slots=True)
class _Request:
    """Everything one verify pass needs, already narrowed."""

    gpg: str
    ssh_to_age: str
    ssh_keygen: str
    gnupg_home: Path
    sops_files: tuple[_SopsFile, ...]
    git_identity: Path
    ssh_private_key: Path
    ssh_public_key: Path
    managed_gpg_keys: Path
    managed_ssh_key_paths: Path
    managed_ssh_keys: Path


def run(parsed: Parsed) -> int:
    """Verify the secret materialization from the parsed invocation."""
    values = parsed.values
    missing = [
        option
        for option in _OPTIONS
        if option.removeprefix("--").replace("-", "_") not in values
    ]
    if missing:
        raise UsageError(
            f"missing required option: {missing[0]}",
            core_cli.render_usage(COMMAND_SPEC, command=parsed.command),
        )
    request = _Request(
        gpg=core_cli.value(parsed, "gpg"),
        ssh_to_age=core_cli.value(parsed, "ssh_to_age"),
        ssh_keygen=core_cli.value(parsed, "ssh_keygen"),
        gnupg_home=Path(core_cli.value(parsed, "gnupg_home")),
        sops_files=_require_files(parsed, core_cli.value(parsed, "sops_files")),
        git_identity=Path(core_cli.value(parsed, "git_identity")),
        ssh_private_key=Path(core_cli.value(parsed, "ssh_private_key")),
        ssh_public_key=Path(core_cli.value(parsed, "ssh_public_key")),
        managed_gpg_keys=Path(core_cli.value(parsed, "managed_gpg_keys")),
        managed_ssh_key_paths=Path(core_cli.value(parsed, "managed_ssh_key_paths")),
        managed_ssh_keys=Path(core_cli.value(parsed, "managed_ssh_keys")),
    )
    try:
        _verify(request)
    except (VerifyError, OSError) as cause:
        error(str(cause))
        return 1
    return 0


def _require_files(parsed: Parsed, document: str) -> tuple[_SopsFile, ...]:
    """Return the parsed SOPS file table or raise a usage error."""
    files = _sops_files(document)
    if files is None:
        raise UsageError(
            "--sops-files: invalid JSON array",
            core_cli.render_usage(COMMAND_SPEC, command=parsed.command),
        )
    return files


def _sops_files(document: str) -> tuple[_SopsFile, ...] | None:
    """Narrow the JSON array Nix emits, reporting anything else."""
    try:
        parsed: JSON = jsonio.loads(document, source="--sops-files")
    except ValueError as cause:
        error(str(cause))
        return None
    if not isinstance(parsed, list):
        error("--sops-files: expected a JSON array of objects")
        return None
    files: list[_SopsFile] = []
    for item in parsed:
        if not isinstance(item, dict):
            error("--sops-files: expected a JSON array of objects")
            return None
        # WHY the cast: isinstance proves the object is a dict, but the `JSON`
        # alias loses the key and value types through its other union members.
        row = cast("Mapping[str, JSON]", item)
        path = row.get("path")
        display_name = row.get("displayName")
        if not isinstance(path, str) or not isinstance(display_name, str):
            error("--sops-files: each entry needs a string 'path' and 'displayName'")
            return None
        files.append(_SopsFile(path=Path(path), display_name=display_name))
    return tuple(files)


def _verify(request: _Request) -> None:
    """Run every check in order, raising on the first failure."""
    for path in (
        request.git_identity,
        request.ssh_private_key,
        request.ssh_public_key,
        request.managed_gpg_keys,
        request.managed_ssh_key_paths,
        request.managed_ssh_keys,
    ):
        if not _non_empty(path):
            raise VerifyError(f"managed secret artefact missing or empty at '{path}'.")
    keyring = _secret_keyring(request)
    for private_key in _lines(request.managed_ssh_key_paths):
        _probe_private_key(Path(private_key), request.ssh_keygen)
    _managed_gpg_keys(request, keyring)
    _gpg_recipients(request, keyring)
    age_recipient = _ssh_age_recipient(request)
    _ssh_recipients(request, age_recipient)
    machine_key = sops.default_machine_age_key_path()
    if not machine_key.is_file():
        warn(
            f"{machine_key} missing; this machine cannot be a SOPS age device "
            "recipient until the host key is registered in .sops.yaml and "
            "nucleus utils secrets derive-host-age-key has run successfully."
        )


def _non_empty(path: Path) -> bool:
    """Return whether ``path`` resolves to a file with content."""
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def _lines(path: Path) -> tuple[str, ...]:
    """Return the non-empty lines of a manifest."""
    return tuple(line for line in path.read_text(encoding="utf-8").splitlines() if line)


def _probe_private_key(private_key: Path, ssh_keygen: str) -> None:
    """Prove ``ssh_keygen`` can read ``private_key`` without its passphrase.

    WHY the symlink: ``ssh-keygen -l -f <key>`` prefers the sibling ``<key>.pub``
    and reports that key's fingerprint without ever reading the private key.
    Every managed key has its ``.pub`` beside it, so probing in place would pass
    a corrupt private key. A symlink has no sibling to pick up, and unlike a copy
    it never puts key material in a second place.

    The header check rejects a bare ``.pub`` file, which ``ssh-keygen -l``
    happily fingerprints. The ``-l`` check then proves the container parses: it
    reads the cleartext public-key blob out of the openssh-key-v1 format, so it
    works on a protected key without the passphrase and never prompts.
    """
    if not _non_empty(private_key):
        raise VerifyError(
            f"managed SSH private key missing or empty at '{private_key}'."
        )
    with tempfile.TemporaryDirectory() as directory:
        probe = Path(directory) / "key"
        probe.symlink_to(private_key)
        try:
            text = private_key.read_bytes().decode("utf-8", errors="replace")
        except OSError:
            text = ""
        if not any(_PEM_HEADER.match(line) for line in text.splitlines()):
            raise VerifyError(
                f"managed SSH private key at '{private_key}' is not a valid "
                "OpenSSH private key (no private-key PEM header); fix the SOPS "
                "value or re-run the secret materialization."
            )
        completed = stream.run(
            (ssh_keygen, "-l", "-f", str(probe)),
            display=stream.Display.HIDDEN,
            label=_LABEL,
            reason=stream.HiddenReason.SECRET,
            input="",
            check=False,
        )
        if not completed.ok or not completed.stdout.strip():
            raise VerifyError(
                f"managed SSH private key at '{private_key}' is not a valid "
                "OpenSSH private key (ssh-keygen -l could not read it); fix the "
                "SOPS value or re-run the secret materialization."
            )


def _secret_keyring(request: _Request) -> str:
    """Return the colon listing of the secret keys in this request's keyring.

    A keyring that does not exist yet is empty rather than fatal, because the
    fingerprint check below reports the key it could not find.
    """
    completed = stream.run(
        (request.gpg, "--with-colons", "--no-autostart", "--list-secret-keys"),
        display=stream.Display.HIDDEN,
        label=_LABEL,
        reason=stream.HiddenReason.SECRET,
        env={**os.environ, "GNUPGHOME": str(request.gnupg_home)},
        check=False,
    )
    return completed.stdout


def _managed_gpg_keys(request: _Request, keyring: str) -> None:
    """Require every managed GPG key to be in the keyring."""
    for fingerprint in _lines(request.managed_gpg_keys):
        if fingerprint not in keyring:
            raise VerifyError(
                f"managed GPG key {fingerprint} not in keyring after the secret "
                "materialization."
            )


def _gpg_recipients(request: _Request, keyring: str) -> None:
    """Require every SOPS file to name a secret key of this host's keyring."""
    failures: list[str] = []
    for entry in request.sops_files:
        fingerprint = _recipient_fingerprint(entry.path)
        if fingerprint is None or fingerprint not in keyring:
            failures.append(entry.display_name)
    if failures:
        raise VerifyError(
            "GPG SOPS decryption check failed for: "
            + " ".join(failures)
            + "; managed GPG key may not be registered in .sops.yaml."
        )


def _recipient_fingerprint(path: Path) -> str | None:
    """Return the first GPG recipient fingerprint ``path`` names, or ``None``."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        if _FINGERPRINT_MARKER.search(line) is None:
            continue
        match = _FINGERPRINT.search(line)
        return match.group(0) if match is not None else None
    return None


def _ssh_age_recipient(request: _Request) -> str:
    """Return the age recipient this host's personal SSH public key derives."""
    completed = stream.run(
        (request.ssh_to_age, "-i", str(request.ssh_public_key)),
        display=stream.Display.HIDDEN,
        label=_LABEL,
        reason=stream.HiddenReason.SECRET,
        input="",
        check=False,
    )
    recipient = completed.stdout.strip()
    if not recipient:
        raise VerifyError(
            "personal SSH key age-backend SOPS decryption check failed for: "
            "<ssh-to-age pubkey derivation failed>; ensure "
            f"{request.ssh_public_key} is a valid Ed25519 public key."
        )
    return recipient


def _ssh_recipients(request: _Request, recipient: str) -> None:
    """Require every SOPS file to name this host's personal SSH age recipient."""
    failures = [
        entry.display_name
        for entry in request.sops_files
        if recipient not in _text(entry.path)
    ]
    if failures:
        raise VerifyError(
            "personal SSH key age-backend SOPS decryption check failed for: "
            + " ".join(failures)
            + "; SSH key may not be registered in .sops.yaml as an age recipient."
        )


def _text(path: Path) -> str:
    """Return ``path`` as text, or the empty string when it cannot be read."""
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
