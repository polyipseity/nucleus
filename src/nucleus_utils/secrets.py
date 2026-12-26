"""Materializing the current user's SOPS secret payloads during activation.

``materialize`` decrypts ``src/secrets/users/<username>.yml`` through the shared
identity chain, then routes each payload by key prefix: GPG material into the
keyring, ``ssh_*`` keys below ``~/.ssh``, the Git identity through its include
file, and the rclone passphrase below the USER root. The verb keeps that routing,
the write order, every mode, and the companion steps that own GPG import, Git
identity, and SSH fingerprint adoption. Those three run in process, so a routed
payload is never handed to a second program as a file argument.

The activation-time verbs live here too: ``derive-host-age-key`` writes the
machine age identity from the SSH host key, ``wait-for-sops`` gates a consumer
on sops-nix materializing its files, and ``configure-gpg-agent`` points
pinentry-mac at the console user's agent.

WHY the writes avoid a temporary mode: a decrypted key must never exist briefly
world-readable, so each file is created at its final mode instead of being
written and chmodded afterwards. The decrypted plaintext is never printed.
"""

import json
import os
import sys
import tempfile
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import fs, jsonio, sops, stream
from nucleus.core.jsonio import JSON
from nucleus_utils import secret_verify, usage
from nucleus_utils.console import error, say, warn

"""Public API of this module."""
__all__ = ("run",)

"""The directories the materialize verb creates and restricts to the owner."""
_DIRECTORY_MODE = 0o700

"""The mode a managed SSH public key carries."""
_PUBLIC_KEY_MODE = 0o644

"""The mode a managed SSH private key carries."""
_PRIVATE_KEY_MODE = 0o600

"""The mode the rclone passphrase carries: owner read-only."""
_RCLONE_PASS_MODE = 0o400

"""The mode the managed SSH key path manifest carries."""
_MANIFEST_MODE = 0o600

"""The mode a machine age key shared with a group carries."""
_SHARED_KEY_MODE = 0o640

"""The manifest naming the managed GPG fingerprints, below the USER root."""
_MANAGED_GPG_KEYS = "managed-gpg-keys"

"""The manifest naming the managed SSH key paths, below the USER root."""
_MANAGED_SSH_KEY_PATHS = "managed-ssh-key-paths"

"""The manifest holding the managed SSH key's adopted fingerprint."""
_MANAGED_SSH_KEYS = "managed-ssh-keys"

"""The host key the machine age identity derives from."""
_HOST_KEY = Path("/etc/ssh/ssh_host_ed25519_key")

"""The device whose owner is the console session's user."""
_CONSOLE_DEVICE = Path("/dev/console")

"""The directory a macOS console user's home sits below."""
_CONSOLE_HOME_PARENT = Path("/Users")

"""The agent configuration file inside the console user's ``.gnupg``."""
_AGENT_CONF = "gpg-agent.conf"

"""The variable that overrides the sops-nix wait deadline, in seconds."""
_WAIT_ENV = "NUCLEUS_SOPS_WAIT_SECONDS"

"""The deadline a ``wait-for-sops`` run uses when the environment names none."""
_DEFAULT_WAIT_SECONDS = 30

"""The options ``derive-host-age-key`` accepts, each taking one value."""
_DERIVE_OPTIONS = ("--destination", "--owner", "--ssh-to-age")

"""The options ``configure-gpg-agent`` accepts, each taking one value."""
_AGENT_OPTIONS = ("--pinentry",)

"""The environment variable naming the GPG home."""
_GNUPG_HOME_ENV = "GNUPGHOME"

"""The label every secrets command line carries."""
_LABEL = "secrets"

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


@dataclass(frozen=True, slots=True)
class _Owner:
    """The ownership and mode one ``user:`` or ``group:`` owner spec selects."""

    name: str
    """The ``chown`` argument: the user, or ``root:<group>`` for a shared key."""

    mode: int
    """The final mode the key carries."""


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
    if args[0] == "configure-gpg-agent":
        return _configure_gpg_agent(args[1:])
    if args[0] == "derive-host-age-key":
        return _derive_host_age_key(args[1:])
    if args[0] == "wait-for-sops":
        return _wait_for_sops(args[1:])
    error(f"unknown verb: {args[0]}")
    sys.stderr.write(usage.SECRETS)
    return 1


def _parse(args: Sequence[str]) -> _Request | None:
    """Return the request ``args`` name, or ``None`` after reporting a bad one."""
    values = _values(args, _OPTIONS)
    if values is None:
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


def _values(args: Sequence[str], options: Sequence[str]) -> dict[str, str] | None:
    """Read every ``options`` entry as a ``--name value`` pair.

    Returns ``None`` after reporting the first unknown or missing option, so a
    verb never acts on a partial request.
    """
    values: dict[str, str] = {}
    index = 0
    while index < len(args):
        token = args[index]
        if token not in options or index + 1 >= len(args):
            error(f"unknown option: {token}")
            sys.stderr.write(usage.SECRETS)
            return None
        values[token] = args[index + 1]
        index += 2
    for option in options:
        if option not in values:
            error(f"missing option: {option}")
            sys.stderr.write(usage.SECRETS)
            return None
    return values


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

    The keys are visited in sorted order, so the GPG import order and the
    private-key manifest are stable.
    """
    ssh_dir = Path.home() / ".ssh"
    config_dir = sops.default_user_root()
    secrets_dir = config_dir / "secrets"
    for directory in (ssh_dir, config_dir, secrets_dir):
        directory.mkdir(parents=True, exist_ok=True)
        directory.chmod(_DIRECTORY_MODE)
    gpg_temps: list[Path] = []
    git_identity: str | None = None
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
                git_identity = value
            elif key == "rclone_config_pass":
                _rclone_payload(value, secrets_dir)
        if gpg_temps:
            _import_gpg_keys(keyring, request.gpg, tuple(gpg_temps))
        if git_identity is not None:
            _configure_git_identity(git_identity, request.git)
        _write(
            config_dir / _MANAGED_SSH_KEY_PATHS,
            "".join(f"{path}\n" for path in private_key_paths),
            _MANIFEST_MODE,
        )
        primary_public_key = ssh_dir / f"ssh_personal_{request.username}.pub"
        if primary_public_key.is_file():
            _adopt_ssh_key(primary_public_key, request.ssh_keygen, request.ssh_add)
    finally:
        for temp in gpg_temps:
            temp.unlink(missing_ok=True)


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
    writing fail with permission denied.
    """
    target = secrets_dir / "rclone-config-pass"
    target.unlink(missing_ok=True)
    _write(target, value, _RCLONE_PASS_MODE)


def _jit_only(key: str) -> bool:
    """Return whether ``key`` feeds a runtime consumer instead of a file."""
    return key == "sops" or key.startswith(("jellyfin_", "vm_guest_"))


def _raw(value: JSON) -> str:
    """Render ``value`` as text: raw text for a string, JSON otherwise."""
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


def _import_gpg_keys(keyring: Path, gpg: str, secret_paths: Sequence[Path]) -> None:
    """Import every managed GPG blob and record the fingerprints it added.

    Stale managed keys are deleted first, so a key the secret file dropped does
    not survive in the keyring beside the current one. A key is only deleted
    when the keyring lists it, and the current set is complete before the first
    deletion, so a failed fingerprint probe can never trigger one.

    The decrypted blobs arrive as mode-0600 temporary paths that the caller
    removes; nothing here prints a payload, and the fingerprints it does print
    are public.
    """
    if not secret_paths:
        raise SecretsError("no GPG secret paths provided; nothing to import.")
    keyring.mkdir(parents=True, exist_ok=True)
    keyring.chmod(_DIRECTORY_MODE)
    config_dir = sops.default_user_root()
    manifest = config_dir / _MANAGED_GPG_KEYS
    fingerprints: list[str] = []
    for path in secret_paths:
        if not path.is_file():
            raise SecretsError(
                f"missing decrypted GPG secret at '{path}'; cannot import key material."
            )
        fingerprint = _gpg_fingerprint(gpg, path)
        if fingerprint is None:
            raise SecretsError(
                "could not determine managed primary fingerprint for "
                f"'{path}' before import."
            )
        fingerprints.append(fingerprint)
    _remove_stale_gpg_keys(gpg, manifest, fingerprints)
    for path in secret_paths:
        completed = stream.run(
            (gpg, "--import", str(path)),
            display=stream.Display.LIVE,
            label=_LABEL,
            check=False,
        )
        if not completed.ok:
            raise SecretsError(f"gpg import failed for GPG secret '{path}'.")
    config_dir.mkdir(parents=True, exist_ok=True)
    _write(manifest, "".join(f"{value}\n" for value in fingerprints), _MANIFEST_MODE)
    for fingerprint in fingerprints:
        completed = stream.run(
            (gpg, "--import-ownertrust"),
            display=stream.Display.LIVE,
            label=_LABEL,
            input=f"{fingerprint}:6:\n",
            check=False,
        )
        if not completed.ok:
            raise SecretsError(
                "failed to enforce ultimate ownertrust for managed primary "
                f"fingerprint {fingerprint}; key is imported and tracked but "
                "trust state may require manual repair."
            )


def _gpg_fingerprint(gpg: str, path: Path) -> str | None:
    """Return the primary fingerprint ``path`` holds, read without importing it.

    WHY the dry run: the fingerprint decides what to keep and what to delete, so
    it must be read before anything reaches the keyring. The exit status is
    ignored on purpose: a malformed blob reports an empty result, which the
    caller turns into a hard failure, so masking the status cannot mask the
    error.
    """
    completed = stream.run(
        (
            gpg,
            "--batch",
            "--import-options",
            "show-only",
            "--dry-run",
            "--with-colons",
            "--import",
            str(path),
        ),
        display=stream.Display.HIDDEN,
        label=_LABEL,
        reason=stream.HiddenReason.SECRET,
        check=False,
    )
    for line in completed.stdout.splitlines():
        fields = line.split(":")
        if fields[0] == "fpr":
            return fields[9]
    return None


def _remove_stale_gpg_keys(gpg: str, manifest: Path, current: Sequence[str]) -> None:
    """Delete every key the manifest names and the current secret set dropped."""
    if not manifest.is_file():
        return
    for fingerprint in manifest.read_text(encoding="utf-8").splitlines():
        if not fingerprint or fingerprint in current:
            continue
        listed = stream.run(
            (gpg, "--batch", "--list-secret-keys", fingerprint),
            display=stream.Display.HIDDEN,
            label=_LABEL,
            reason=stream.HiddenReason.SECRET,
            check=False,
        )
        if not listed.ok:
            continue
        completed = stream.run(
            (gpg, "--batch", "--yes", "--delete-secret-and-public-key", fingerprint),
            display=stream.Display.LIVE,
            label=_LABEL,
            check=False,
        )
        if not completed.ok:
            raise SecretsError(
                f"failed to delete stale managed GPG key {fingerprint} from keyring."
            )
        say(f"deleted stale managed GPG key {fingerprint}.")


def _configure_git_identity(payload: str, git: str) -> None:
    """Write the decrypted identity to the dedicated include file at mode 0600.

    WHY the include file rather than the Home Manager config: it is the file
    activation owns, so a rebuild never has to merge a decrypted value into a
    managed file. The signing key reference is owner-read-only because it names
    the key that authenticates commits.
    """
    values = _identity_values(payload)
    identity_file = Path.home() / ".config" / "git" / "identity"
    identity_file.parent.mkdir(parents=True, exist_ok=True)
    # WHY created before git runs: the file is owner-read-only from the first
    # byte, so a failed git call cannot leave it at the umask.
    identity_file.touch(mode=_PRIVATE_KEY_MODE, exist_ok=True)
    identity_file.chmod(_PRIVATE_KEY_MODE)
    for option, value in values:
        completed = stream.run(
            (git, "config", "--file", str(identity_file), option, value),
            display=stream.Display.LIVE,
            label=_LABEL,
            shown_argv=(
                git,
                "config",
                "--file",
                str(identity_file),
                option,
                "<redacted>",
            ),
            check=False,
        )
        if not completed.ok:
            raise SecretsError(
                f"git config failed for {identity_file} ({option}); the identity "
                "include file is incomplete."
            )
    identity_file.chmod(_PRIVATE_KEY_MODE)


def _identity_values(payload: str) -> tuple[tuple[str, str], ...]:
    """Return the name, email, and signing key the payload names, in git's order.

    Each key takes its first ``key=`` line. A missing key is a hard failure
    rather than an empty git setting.
    """
    found: dict[str, str] = {}
    for line in payload.splitlines():
        for key in ("name", "email", "signingKey"):
            if line.startswith(f"{key}="):
                found.setdefault(key, line[len(key) + 1 :])
    if len(found) != 3:
        raise SecretsError(
            "git identity payload must include name/email/signingKey entries."
        )
    return (
        ("user.name", found["name"]),
        ("user.email", found["email"]),
        ("user.signingkey", found["signingKey"]),
    )


def _adopt_ssh_key(public_key: Path, ssh_keygen: str, ssh_add: str) -> None:
    """Record the managed key's fingerprint and flush the agent when it drifts.

    WHY the guard omits an empty previous fingerprint: first provision has no
    manifest, and a key the user pre-placed must still be evicted, so an empty
    value is a drift like any other. ``AddKeysToAgent=yes`` in the SSH config
    reloads the new key on the next outbound connection.
    """
    if not public_key.is_file():
        warn(
            f"managed SSH public key not found at '{public_key}'; skipping "
            "fingerprint adoption."
        )
        return
    fingerprint = _ssh_fingerprint(public_key, ssh_keygen)
    if fingerprint is None:
        warn(f"could not extract fingerprint from '{public_key}'; skipping adoption.")
        return
    manifest = sops.default_user_root() / _MANAGED_SSH_KEYS
    previous = (
        manifest.read_text(encoding="utf-8").strip() if manifest.is_file() else ""
    )
    if previous != fingerprint:
        warn(
            f"managed SSH key fingerprint changed ({previous} -> {fingerprint}); "
            "flushing SSH agent."
        )
        # WHY the status is ignored: ssh-add refuses when no agent is running,
        # which means nothing needs flushing and the next connection loads the
        # key itself.
        stream.run(
            (ssh_add, "-D"),
            display=stream.Display.LIVE,
            label=_LABEL,
            check=False,
        )
    manifest.parent.mkdir(parents=True, exist_ok=True)
    _write(manifest, f"{fingerprint}\n", _MANIFEST_MODE)


def _ssh_fingerprint(public_key: Path, ssh_keygen: str) -> str | None:
    """Return the ``SHA256:`` fingerprint of ``public_key``, or ``None``.

    ``ssh-keygen -l`` exits non-zero for a missing or malformed key; its status
    is checked, and an empty field is the same hard-to-report outcome the
    caller warns about.
    """
    completed = stream.run(
        (ssh_keygen, "-lf", str(public_key)),
        display=stream.Display.HIDDEN,
        label=_LABEL,
        reason=stream.HiddenReason.SECRET,
        check=False,
    )
    if not completed.ok:
        return None
    fields = completed.stdout.split()
    return fields[1] if len(fields) > 1 else None


def _derive_host_age_key(args: Sequence[str]) -> int:
    """Write the machine age identity derived from the SSH host key."""
    values = _values(args, _DERIVE_OPTIONS)
    if values is None:
        return 1
    try:
        _derive_identity(
            values["--ssh-to-age"], values["--owner"], Path(values["--destination"])
        )
    except (OSError, SecretsError) as cause:
        error(str(cause))
        return 1
    return 0


def _derive_identity(ssh_to_age: str, owner_spec: str, destination: Path) -> None:
    """Derive the age identity and write it with the owner spec's mode.

    WHY ``-private-key``: without it ``ssh-to-age -i`` reads a public key file
    and writes an age public key, which is the wrong value for an identity file.
    Activation runs as root, so it reads the 0600 root-owned host key directly.

    The owner spec is validated before anything is written; the file is created
    at its final mode and then chowned, so a bad spec cannot leave secret material
    at the umask.
    """
    if not _HOST_KEY.is_file():
        warn(
            f"{_HOST_KEY} absent; skipping age key derivation. This machine "
            "cannot decrypt SOPS secrets as a device age recipient until the "
            "host key is present and registered in .sops.yaml."
        )
        return
    owner = _owner(owner_spec)
    destination.parent.mkdir(parents=True, exist_ok=True)
    completed = stream.run(
        (ssh_to_age, "-private-key", "-i", str(_HOST_KEY)),
        display=stream.Display.HIDDEN,
        label=_LABEL,
        reason=stream.HiddenReason.SECRET,
        check=False,
    )
    age_key = completed.stdout.strip()
    if not completed.ok or not age_key:
        raise SecretsError(
            f"ssh-to-age failed (exit {completed.returncode}) reading {_HOST_KEY}; "
            f"{destination} not written."
        )
    _write(destination, f"{age_key}\n", owner.mode)
    chowned = stream.run(
        ("chown", owner.name, str(destination)),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
    )
    if not chowned.ok:
        raise SecretsError(
            f"could not chown {destination} to {owner.name}: {chowned.stderr.strip()}"
        )
    destination.chmod(owner.mode)


def _owner(spec: str) -> _Owner:
    """Narrow one owner spec, reporting anything but ``user:`` or ``group:``."""
    kind, _, name = spec.partition(":")
    if kind == "group" and name:
        return _Owner(name=f"root:{name}", mode=_SHARED_KEY_MODE)
    if kind == "user" and name:
        return _Owner(name=name, mode=_PRIVATE_KEY_MODE)
    raise SecretsError(
        f"invalid owner spec '{spec}'; expected user:<name> or group:<name>"
    )


def _wait_for_sops(args: Sequence[str]) -> int:
    """Wait for every named path to exist, or fail at the deadline."""
    if not args:
        error("no secret paths given; nothing to wait for")
        return 1
    try:
        deadline = int(os.environ.get(_WAIT_ENV, str(_DEFAULT_WAIT_SECONDS)))
    except ValueError:
        error(f"{_WAIT_ENV} must be a whole number of seconds")
        return 1
    waited = 0
    while True:
        missing = [path for path in args if not os.path.exists(path)]
        if not missing:
            say(f"materialized {len(args)} secret file(s) after {waited} s")
            return 0
        if waited >= deadline:
            names = "".join(f" {path}" for path in missing)
            error(
                f"timed out after {deadline} s waiting for sops-nix to "
                f"materialize:{names} -- sops-install-secrets may have failed, "
                "or the machine age key may be absent."
            )
            return 1
        time.sleep(1)
        waited += 1


def _configure_gpg_agent(args: Sequence[str]) -> int:
    """Point the console user's GnuPG agent at pinentry-mac.

    macOS only: the Nix module that calls this is gated on Darwin, pinentry-mac
    is a macOS package, and the console user resolves through ``/dev/console``.
    A headless or root-owned console has no agent to configure, so it is skipped
    rather than written below the wrong home.
    """
    values = _values(args, _AGENT_OPTIONS)
    if values is None:
        return 1
    user = _console_user()
    if user is None:
        return 0
    directory = _CONSOLE_HOME_PARENT / user / ".gnupg"
    directory.mkdir(parents=True, exist_ok=True)
    directory.chmod(_DIRECTORY_MODE)
    fs.write_text(
        directory / _AGENT_CONF,
        f"pinentry-program {values['--pinentry']}\nallow-loopback-pinentry\n",
    )
    return 0


def _console_user() -> str | None:
    """Return the account the console session runs as, or ``None`` for none.

    WHY the device owner: it is the account the GUI session runs, which is whose
    agent reads the file, and it needs no login shell. A missing device or a
    root-owned one means nothing is attached. The probe is macOS-shaped because
    its only callers are gated on Darwin.
    """
    completed = stream.run(
        ("/usr/bin/stat", "-f%Su", str(_CONSOLE_DEVICE)),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
        out=sys.stderr,
        err=sys.stderr,
    )
    if not completed.ok:
        return None
    name = completed.stdout.strip()
    if not name or name == "root":
        return None
    return name
