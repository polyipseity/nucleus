"""POSIX SOPS decryption through the machine and per-user identity chain.

This module is the one place activation reaches SOPS decryption. :func:`decrypt`
tries the machine SSH host key, the derived machine age key, every user's
materialized SSH private keys, then the GPG keyring, stopping at the first
identity that decrypts, so a key rotation needs no second implementation.

The plaintext is returned and never written here: the caller that materializes a
secret owns its path, ownership, mode, and lifetime.
"""

import os
import shutil
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from nucleus.core import fs, output, platform_, process, roots, stream
from nucleus.core.identity import SOPS
from nucleus.core.progress import Progress

"""Public API of this module."""
__all__ = (
    "RecipientError",
    "Runner",
    "SopsError",
    "decrypt",
    "default_gnupg_home",
    "default_machine_age_key_path",
    "default_user_root",
    "register_machine_age_key",
    "secret_users",
)

"""The label every sops command line carries."""
_LABEL = SOPS.name

"""A child runner: an argv sequence and a whole environment, returning the child."""
type Runner = Callable[[Sequence[str], Mapping[str, str]], process.Completed]

"""The age variable that points sops at an SSH private key."""
_SSH_KEY_ENV = "SOPS_AGE_SSH_PRIVATE_KEY_FILE"

"""The age variable that points sops at an age key file."""
_AGE_KEY_ENV = "SOPS_AGE_KEY_FILE"

"""The GnuPG variable that selects the keyring sops and gpg read."""
_GNUPG_HOME_ENV = "GNUPGHOME"

"""The variable that relocates the derived machine age key."""
_MACHINE_KEY_ENV = "NUCLEUS_MACHINE_AGE_KEY_FILE"

"""The machine SSH host private key this host's age recipient derives from."""
_HOST_KEY = Path("/etc/ssh/ssh_host_ed25519_key")

"""The machine SSH host public key the age recipient is derived from."""
_HOST_PUBLIC_KEY = Path("/etc/ssh/ssh_host_ed25519_key.pub")

"""The .sops.yaml marker the machine recipient is inserted before."""
_RECIPIENT_MARKER = "    # -- machine keys end; personal SSH backup key below --"

"""The wallpaper directory segments that mark an encrypted SOPS blob."""
_WALLPAPER_SOPS = ("wallpapers", "encrypted")

"""The machine age key file below the SYSTEM root."""
_MACHINE_AGE_KEY = ("sops", "age", "machine.txt")

"""The per-user secret directory below the repository root."""
_USER_SECRETS = ("src", "secrets", "users")

"""The extension of a per-user secret file, whose stem names the user."""
_SECRET_SUFFIX = ".yml"

"""The per-user manifest listing that user's managed SSH private key paths."""
_MANAGED_SSH_KEY_PATHS = "managed-ssh-key-paths"

"""The GPG colon-delimited record types that say a secret key exists."""
_GPG_SECRET = ("sec:", "ssb:")

"""The invoking user's login name, resolved once per run."""
_LOGIN: str | None = None


class SopsError(Exception):
    """A decryption no identity in the chain could perform."""


class RecipientError(Exception):
    """A machine age recipient that could not be registered or rewrapped."""


def secret_users(repo_root: Path) -> tuple[str, ...]:
    """Return every user with a secret file, in byte order.

    Only a regular file counts: a directory whose name ends in ``.yml`` is not
    a secret file.
    """
    directory = repo_root.joinpath(*_USER_SECRETS)
    if not directory.is_dir():
        return ()
    names = [
        entry.stem for entry in directory.glob(f"*{_SECRET_SUFFIX}") if entry.is_file()
    ]
    return tuple(sorted(names, key=lambda name: name.encode()))


def decrypt(
    *,
    secret_file: Path,
    repo_root: Path,
    sops: str,
    gpg: str = "gpg",
    host_key_path: Path = _HOST_KEY,
    machine_age_key_path: Path | None = None,
    gnupg_home: Path | None = None,
    run: Runner | None = None,
    report: stream.Report | None = None,
    stage: str = "pre-apply",
    progress: Progress | None = None,
) -> str:
    """Return the plaintext ``secret_file`` decrypts to, or raise :class:`SopsError`.

    The identities are tried in order: the machine SSH host key when it is
    readable, the machine age key when it is a file, every secret user's managed
    SSH private keys, then the GPG keyring when it holds a secret key.
    ``machine_age_key_path`` defaults to :func:`default_machine_age_key_path`,
    ``gnupg_home`` to :func:`default_gnupg_home`, and ``run`` lets a caller
    supply the child runner.
    """
    if run is None:
        runner: Runner = lambda argv, env: _run(
            argv, env, report=report, stage=stage, progress=progress
        )
    else:
        runner = run
    argv = (sops, "--decrypt", "--output-type", "json", str(secret_file))
    if os.access(host_key_path, os.R_OK):
        plaintext = _attempt(argv, _environment(_SSH_KEY_ENV, host_key_path), runner)
        if plaintext is not None:
            return plaintext
    age_key = (
        default_machine_age_key_path()
        if machine_age_key_path is None
        else machine_age_key_path
    )
    if age_key.is_file():
        plaintext = _attempt(argv, _environment(_AGE_KEY_ENV, age_key), runner)
        if plaintext is not None:
            return plaintext
    for user_key in _user_ssh_key_paths(
        repo_root, report=report, stage=stage, progress=progress
    ):
        if not user_key.is_file():
            continue
        plaintext = _attempt(argv, _environment(_SSH_KEY_ENV, user_key), runner)
        if plaintext is not None:
            return plaintext
    keyring = default_gnupg_home() if gnupg_home is None else gnupg_home
    if _has_gpg_secret_key(gpg, keyring, runner):
        plaintext = _attempt(argv, _environment(_GNUPG_HOME_ENV, keyring), runner)
        if plaintext is not None:
            return plaintext
    raise SopsError(
        f"unable to decrypt '{secret_file}' with machine key, user SSH keys, "
        "or GPG keyring"
    )


def _run(
    argv: Sequence[str],
    env: Mapping[str, str],
    *,
    report: stream.Report | None = None,
    stage: str = "pre-apply",
    progress: Progress | None = None,
) -> process.Completed:
    """Run one decryption child hidden, with the environment the chain resolved."""
    return stream.run(
        argv,
        display=stream.Display.HIDDEN,
        label=_LABEL,
        reason=stream.HiddenReason.SECRET,
        env=dict(env),
        unset_env=tuple(name for name in os.environ if name not in env),
        check=False,
        report=report,
        stage=stage,
        progress=progress,
    )


def _run_register(
    argv: Sequence[str],
    env: Mapping[str, str],
    *,
    report: stream.Report | None = None,
    stage: str = "pre-apply",
    progress: Progress | None = None,
) -> process.Completed:
    """Run one registration child hidden, keeping its machine-read output out of the log."""
    return stream.run(
        argv,
        display=stream.Display.HIDDEN,
        label=_LABEL,
        reason=stream.HiddenReason.PROTOCOL,
        env=dict(env),
        unset_env=tuple(name for name in os.environ if name not in env),
        check=False,
        report=report,
        stage=stage,
        progress=progress,
    )


def _attempt(argv: Sequence[str], env: Mapping[str, str], run: Runner) -> str | None:
    """Return the child's stdout when it decrypted, or ``None`` when it failed."""
    try:
        completed = run(argv, env)
    except OSError:
        # WHY: a missing or unexecutable tool fails this identity as a non-zero
        # child does; the exhaustion error below is the report.
        return None
    return completed.stdout if completed.ok else None


def _environment(
    variable: str | None = None, value: Path | None = None
) -> dict[str, str]:
    """Return this process's environment with both age variables cleared.

    A variable left over from the caller's environment could point sops at the
    wrong identity, so each attempt starts from neither and names at most one.
    """
    env = {
        name: item
        for name, item in os.environ.items()
        if name not in (_SSH_KEY_ENV, _AGE_KEY_ENV)
    }
    if variable is not None and value is not None:
        env[variable] = str(value)
    return env


def default_machine_age_key_path() -> Path:
    """Return the machine age key file activation derives from the host SSH key.

    WHY this file and the log dir share a root: both hang off the SYSTEM root, so
    moving a host's root moves both. ``NUCLEUS_MACHINE_AGE_KEY_FILE`` is the CI
    and test override; production never sets it, and an empty value is ignored
    rather than treated as a path.
    """
    override = os.environ.get(_MACHINE_KEY_ENV)
    if bool(override):
        return Path(override)
    return roots.defaults(platform_.current_host()).system.joinpath(*_MACHINE_AGE_KEY)


def default_gnupg_home() -> Path:
    """Return the GnuPG home ``GNUPGHOME`` selects, else ``~/.gnupg``."""
    override = os.environ.get(_GNUPG_HOME_ENV)
    return Path(override) if bool(override) else Path.home() / ".gnupg"


def register_machine_age_key(
    repo_root: Path,
    *,
    host_public_key: Path = _HOST_PUBLIC_KEY,
    ssh_to_age: str = "ssh-to-age",
    sops: str = "sops",
    run: Runner | None = None,
    report: stream.Report | None = None,
    stage: str = "pre-apply",
    progress: Progress | None = None,
) -> None:
    """Add this host's age recipient to ``.sops.yaml`` and rewrap every SOPS file.

    WHY before a rebuild: the machine age key is written only after system
    activation, while sops-nix decrypts during it, so the recipient must already
    be listed. The SSH host public key is created by the OS at install time, and
    an absent one is a skip rather than a failure.

    The recipient is inserted before the machine-key marker, so the personal SSH
    backup key keeps its position below it. Every per-user secret file and every
    encrypted wallpaper blob is rewrapped, because each one names its own
    recipient list.

    Raises:
        RecipientError: When the recipient cannot be derived, inserted, or
            rewrapped into every SOPS file.
    """
    if run is None:
        runner: Runner = lambda argv, env: _run_register(
            argv, env, report=report, stage=stage, progress=progress
        )
    else:
        runner = run
    if not host_public_key.is_file():
        _sops_line(
            f"{host_public_key} not found; skipping machine age key auto-registration.",
            output.Level.WARNING,
        )
        return
    derived = runner((ssh_to_age, "-i", str(host_public_key)), os.environ)
    if not derived.ok:
        raise RecipientError(
            f"ssh-to-age failed to derive age public key from {host_public_key}."
        )
    recipient = derived.stdout.strip()
    if not recipient:
        raise RecipientError(
            f"ssh-to-age returned an empty age public key for {host_public_key}."
        )
    sops_yaml = repo_root / ".sops.yaml"
    text = fs.read_text(sops_yaml)
    if recipient in text:
        _sops_line(
            "machine age key already registered in .sops.yaml; skipping "
            "auto-registration."
        )
        return
    _sops_line("registering machine age key in .sops.yaml and rewrapping SOPS files...")
    fs.write_text_atomic(sops_yaml, _with_recipient(text, recipient))
    if recipient not in fs.read_text(sops_yaml):
        raise RecipientError(
            "failed to insert machine age key into .sops.yaml, is the marker "
            "comment present?"
        )
    secrets_dir = repo_root.joinpath(*_USER_SECRETS)
    for secret in sorted(secrets_dir.glob(f"*{_SECRET_SUFFIX}")):
        if secret.is_file():
            _rewrap(runner, sops, secret)
    users_root = repo_root / "src" / "users"
    if users_root.is_dir():
        for wallpaper in sorted(users_root.rglob("*.sops")):
            if (
                wallpaper.parent.name == _WALLPAPER_SOPS[1]
                and wallpaper.parent.parent.name == _WALLPAPER_SOPS[0]
                and wallpaper.is_file()
            ):
                _rewrap(runner, sops, wallpaper)
    _sops_line("machine age key registered and SOPS files rewrapped.")
    _sops_line("Commit the changes before deploying to other machines:")
    _sops_line("  git add .sops.yaml src/secrets src/users")
    _sops_line('  git commit -m "chore: register <hostname> machine age key"')


def _with_recipient(text: str, recipient: str) -> str:
    """Return ``text`` with ``recipient`` inserted before the machine-key marker."""
    lines: list[str] = []
    for line in text.splitlines(keepends=True):
        if _RECIPIENT_MARKER in line:
            lines.append(f"    - {recipient}\n")
        lines.append(line)
    return "".join(lines)


def _rewrap(runner: Runner, sops: str, secret: Path) -> None:
    """Rewrap one SOPS file for the current recipient list.

    Raises:
        RecipientError: When ``sops updatekeys`` refuses the file.
    """
    completed = runner((sops, "updatekeys", "--yes", str(secret)), os.environ)
    if not completed.ok:
        raise RecipientError(
            f"sops updatekeys failed for {secret}.\n"
            "sops: Ensure the primary GPG key is imported first:\n"
            "sops:   gpg --import <backup-key-file>"
        )


def _sops_line(message: str, level: output.Level | None = None) -> None:
    """Write one ``SOPS``-labelled F1 line."""
    output.emit(
        SOPS.name,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )


def _has_gpg_secret_key(gpg: str, gnupg_home: Path, run: Runner) -> bool:
    """Return whether the keyring of ``gpg`` holds any secret key."""
    try:
        completed = run(
            (gpg, "--with-colons", "--no-autostart", "--list-secret-keys"),
            _environment(_GNUPG_HOME_ENV, gnupg_home),
        )
    except OSError:
        return False
    return any(line.startswith(_GPG_SECRET) for line in completed.stdout.splitlines())


def _user_ssh_key_paths(
    repo_root: Path,
    *,
    report: stream.Report | None = None,
    stage: str = "pre-apply",
    progress: Progress | None = None,
) -> tuple[Path, ...]:
    """Return every manifest entry of every secret user, users in sorted name order.

    ``NUCLEUS_USER_ROOT`` is absolute, and the path is joined under each user's
    home with a plain ``/``. The join stays verbatim, so the fallback identity
    list is the one activation uses; resolving it inside each user's own home
    instead is a separate decision.
    """
    root = default_user_root()
    paths: list[Path] = []
    for username in secret_users(repo_root):
        home = _user_home(username, report=report, stage=stage, progress=progress)
        if home is None:
            continue
        manifest = Path(f"{home}/{root}/{_MANAGED_SSH_KEY_PATHS}")
        if not manifest.is_file():
            continue
        paths.extend(
            Path(line)
            for line in manifest.read_text(encoding="utf-8").splitlines()
            if line
        )
    return tuple(paths)


def default_user_root() -> Path:
    """Return the USER data root, honouring ``NUCLEUS_USER_ROOT``."""
    return roots.user_root(platform_.current_host())


def _user_home(
    username: str,
    *,
    report: stream.Report | None = None,
    stage: str = "pre-apply",
    progress: Progress | None = None,
) -> Path | None:
    """Return ``username``'s home directory, or ``None`` when none resolves.

    ``getent`` answers on Linux, ``dscl`` on macOS, and the conventional profile
    directories cover a host without either. The invoking user falls back to
    ``HOME``.
    """
    if not username:
        _warn("username must be non-empty")
        return None
    home: Path | None = None
    if _which("getent"):
        completed = stream.run(
            ("getent", "passwd", username),
            display=stream.Display.HIDDEN,
            label=_LABEL,
            reason=stream.HiddenReason.PROTOCOL,
            check=False,
            report=report,
            stage=stage,
            progress=progress,
        )
        lines = completed.stdout.splitlines()
        if completed.ok and lines:
            fields = lines[0].split(":")
            if len(fields) > 5:
                home = Path(fields[5])
    elif _which("dscl"):
        completed = stream.run(
            ("dscl", ".", "-read", f"/Users/{username}", "NFSHomeDirectory"),
            display=stream.Display.HIDDEN,
            label=_LABEL,
            reason=stream.HiddenReason.PROTOCOL,
            check=False,
            report=report,
            stage=stage,
            progress=progress,
        )
        words = completed.stdout.split()
        if completed.ok and len(words) > 1:
            home = Path(words[1])
    elif Path(f"/Users/{username}").is_dir():
        home = Path(f"/Users/{username}")
    elif Path(f"/home/{username}").is_dir():
        home = Path(f"/home/{username}")
    if home is not None and home.is_dir():
        return home
    invoking = _current_login(report=report, stage=stage, progress=progress)
    ambient = os.environ.get("HOME")
    if username == invoking and bool(ambient) and Path(ambient).is_dir():
        return Path(ambient)
    _warn(f"could not resolve homedir for user '{username}'")
    return None


def _which(name: str) -> bool:
    """Return whether ``name`` resolves from a directory on ``PATH``."""
    return shutil.which(name) is not None


def _current_login(
    *,
    report: stream.Report | None = None,
    stage: str = "pre-apply",
    progress: Progress | None = None,
) -> str:
    """Return the invoking user's login name, as ``id -un`` reports it.

    The lookup runs at most once per run, because every unresolved user's home
    asks for it and the answer cannot change within one activation.
    """
    global _LOGIN
    if _LOGIN is not None:
        return _LOGIN
    try:
        completed = stream.run(
            ("id", "-un"),
            display=stream.Display.HIDDEN,
            label=_LABEL,
            reason=stream.HiddenReason.PROTOCOL,
            check=False,
            report=report,
            stage=stage,
            progress=progress,
        )
    except OSError:
        _LOGIN = ""
        return _LOGIN
    _LOGIN = completed.stdout.strip()
    return _LOGIN


def _warn(message: str) -> None:
    """Write one ``resolve-user-homedir`` warning to stderr."""
    output.emit(
        "resolve-user-homedir",
        message,
        level=output.Level.WARNING,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
