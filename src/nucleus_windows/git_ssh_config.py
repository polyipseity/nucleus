"""Per-user Git and SSH config: links, identity keys, and the managed SSH block.

The step symlinks each managed profile's ``.gitconfig`` and ``.git/config/ignore``
into the repo, writes the identity keys to the file that ``[include]`` names (never
to the symlinked config, which is read-only source), and splices one managed
``Host github.com`` block into ``~/.ssh/config``.

That splice is the part with real reasoning, so it is pure here: a section runs
from its ``Host`` line to the next ``Host`` directive, and blank lines belong to
the separator rather than the body. Replacing the section while preserving the
user's other hosts is what keeps this a merge instead of an overwrite.
"""

import re
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import output, process, stream, user_overlay
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = (
    "GitSshError",
    "Identity",
    "converge_ssh_block",
    "enable_agent",
    "identity",
    "managed_block",
    "restore",
)

"""The command every reported line carries."""
_LABEL = "git-ssh"

"""A ``Host`` directive, which opens every section."""
_HOST = re.compile(r"^\s*Host\s+")

"""The section this step owns."""
_MANAGED_HOST = re.compile(r"^Host\s+github\.com(\s|$)")

"""The directives the managed block must carry."""
_REQUIRED = ("HostName", "IdentityFile", "AddKeysToAgent")

"""The user-scope config the managed tree symlinks, below the profile."""
_GITCONFIG = Path(".gitconfig")

"""The directory holding the user-scope git config, below the profile."""
_GIT_DIR = Path(".config", "git")

"""The ignore file, which only a user-scope ``core.excludesFile`` can name."""
_IGNORE = _GIT_DIR / "ignore"

"""The file the symlinked config includes, and the only one this step writes."""
_IDENTITY = _GIT_DIR / "identity"

"""An empty directory, which suppresses the sample hooks Git would copy."""
_EMPTY_TEMPLATE = _GIT_DIR / "empty_template"

"""The SSH client config whose managed block this step splices."""
_SSH_CONFIG = Path(".ssh", "config")

"""The SOPS-managed identity payload, below the profile."""
_IDENTITY_PAYLOAD = Path("AppData", "Local", "nucleus", "git-identity.env")

"""The identity keys the payload must carry before it is applied."""
_IDENTITY_KEYS = ("name", "email", "signingKey")


class GitSshError(RuntimeError):
    """The convergence cannot proceed without losing state."""


@dataclass(frozen=True, slots=True)
class Identity:
    """One user's Git identity, as the SOPS payload declares it."""

    name: str
    """The ``user.name`` value."""

    email: str
    """The ``user.email`` value."""

    signing_key: str
    """The ``user.signingkey`` value."""


def identity(text: str) -> Identity | None:
    """Return the identity ``text`` declares, or ``None`` when incomplete.

    An incomplete payload is not an error: the managed baseline still applies, and
    the caller warns.
    """
    values: dict[str, str] = {}
    for line in text.splitlines():
        if not line.strip() or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        # A payload written on Windows carries a trailing CR that is not part of the value.
        values[key] = value.rstrip("\r")
    if any(not values.get(key, "").strip() for key in _IDENTITY_KEYS):
        return None
    return Identity(
        name=values["name"],
        email=values["email"],
        signing_key=values["signingKey"],
    )


def managed_block(user: str) -> tuple[str, ...]:
    """Return the managed block for ``user``, whose identity file is per user."""
    return (
        "Host github.com",
        "  HostName github.com",
        f"  IdentityFile ~/.ssh/ssh_personal_{user}",
        "  AddKeysToAgent yes",
    )


def converge_ssh_block(
    lines: Sequence[str], user: str, *, enabled: bool
) -> tuple[str, ...]:
    """Return the SSH config with the managed block replaced, added, or removed."""
    start, end = _section(lines)
    if enabled:
        block = managed_block(user)
        if start < 0:
            kept = list(lines)
            if kept and kept[-1].strip():
                kept.append("")
            return (*kept, *block)
        head = _without_trailing_blanks(lines[:start])
        if head:
            head.append("")
        tail = _without_leading_blanks(lines[end:])
        # The tail keeps exactly one blank separator, matching the head.
        separator: tuple[str, ...] = ("",) if tail else ()
        return (*head, *block, *separator, *tail)
    if start < 0:
        return tuple(lines)
    joined = (*lines[:start], *lines[end:])
    return tuple(_collapse_blanks(joined))


def _section(lines: Sequence[str]) -> tuple[int, int]:
    """Return the managed section's ``(start, end)``, or ``(-1, -1)`` when absent."""
    for index, line in enumerate(lines):
        if _MANAGED_HOST.match(line) is None:
            continue
        end = index + 1
        for offset in range(index + 1, len(lines)):
            if _HOST.match(lines[offset]):
                break
            # Blank lines before the next section belong to the separator.
            if not lines[offset].strip():
                continue
            end = offset + 1
        # Trailing blanks belong to the separator, so the tail starts at content.
        while end > index + 1 and not lines[end - 1].strip():
            end -= 1
        return index, end
    return -1, -1


def _without_trailing_blanks(lines: Sequence[str]) -> list[str]:
    """Return ``lines`` with trailing blank lines dropped."""
    kept = list(lines)
    while kept and not kept[-1].strip():
        kept.pop()
    return kept


def _without_leading_blanks(lines: Sequence[str]) -> list[str]:
    """Return ``lines`` with leading blank lines dropped."""
    kept = list(lines)
    while kept and not kept[0].strip():
        kept.pop(0)
    return kept


def _collapse_blanks(lines: Iterable[str]) -> list[str]:
    """Return ``lines`` with runs of blank lines reduced to one."""
    collapsed: list[str] = []
    previous_blank = False
    for line in lines:
        blank = not line.strip()
        if blank and previous_blank:
            continue
        collapsed.append(line)
        previous_blank = blank
    return collapsed


def _back_up(path: Path) -> bool:
    """Move a regular file at ``path`` to ``path.bak``, reporting whether it did.

    Backup-once: the first original wins, so a stale ``.bak`` is never overwritten.
    A symlink is not a regular file here, so it is simply replaced.
    """
    target = Path(f"{path}.bak")
    if target.exists() or not path.is_file() or path.is_symlink():
        return False
    path.rename(target)
    return True


def restore(path: Path) -> bool:
    """Remove the managed link at ``path`` and put back any backup.

    A missing ``.bak`` means the path was managed with nothing to restore, so the
    link is simply removed.
    """
    target = Path(f"{path}.bak")
    removed = False
    if path.is_symlink() or path.is_file():
        path.unlink()
        removed = True
    if target.is_file():
        target.rename(path)
        removed = True
    return removed


def converge(
    users: Iterable[str],
    system_drive: Path,
    repo_root: Path,
    host: str,
    *,
    enabled: bool,
    effects: _Effects | None = None,
) -> None:
    """Converge each managed profile's Git and SSH config.

    Raises:
        GitSshError: When ``host`` is blank, because a missing host would silently
            target the wrong repo file.
    """
    if not host.strip():
        raise GitSshError("NUCLEUS_HOST must be set to select the managed gitconfig")
    applied = _default_effects() if effects is None else effects
    for user in users:
        home = system_drive / "Users" / user
        if not home.is_dir():
            _report(
                Level.WARNING,
                f"User profile path for {user!r} does not exist; skipping.",
            )
            continue
        _converge_user(user, home, repo_root, host, enabled=enabled, effects=applied)


def _converge_user(
    user: str,
    home: Path,
    repo_root: Path,
    host: str,
    *,
    enabled: bool,
    effects: _Effects,
) -> None:
    """Converge one profile."""
    identity_file = home / _IDENTITY
    declared = identity(effects.read(home / _IDENTITY_PAYLOAD))
    if declared is None:
        _report(
            Level.WARNING,
            f"Git identity payload for user {user!r} is missing or incomplete; "
            "applying managed Git baseline only.",
        )
    ssh = home / _SSH_CONFIG
    if enabled:
        ssh.parent.mkdir(parents=True, exist_ok=True)
    existing = effects.read(ssh).splitlines() if effects.exists(ssh) else []
    updated = converge_ssh_block(existing, user, enabled=enabled)
    if enabled:
        for directive in _REQUIRED:
            if not any(line.strip().startswith(directive) for line in updated):
                _report(
                    Level.WARNING,
                    f"managed Host github.com block missing required directive {directive!r}",
                )
    if any(line.strip() for line in updated):
        effects.write(ssh, "\n".join(updated) + "\n")
    elif effects.exists(ssh):
        effects.remove(ssh)
    if enabled:
        _link_configs(user, home, repo_root, host, declared, identity_file, effects)
        return
    for managed in (home / _GITCONFIG, home / _IGNORE):
        restore(managed)
    if effects.exists(identity_file):
        effects.remove(identity_file)


def _link_configs(
    user: str,
    home: Path,
    repo_root: Path,
    host: str,
    declared: Identity | None,
    identity_file: Path,
    effects: _Effects,
) -> None:
    """Symlink the two configs and write the identity keys."""
    home.joinpath(_GIT_DIR).mkdir(parents=True, exist_ok=True)
    effects.link(
        home / _GITCONFIG,
        user_overlay.resolve_user_config_source(
            user, "git", "gitconfig", host, repo_root
        ),
        backup=True,
    )
    effects.link(
        home / _IGNORE,
        user_overlay.resolve_user_config_source(
            user, "git", "gitignore", host, repo_root
        ),
        backup=True,
    )
    # An existing empty directory suppresses the sample hooks Git copies into new repos.
    home.joinpath(_EMPTY_TEMPLATE).mkdir(parents=True, exist_ok=True)
    if declared is None:
        _report(
            Level.WARNING,
            f"Applied managed Git baseline for user {user!r} without identity keys.",
        )
        return
    effects.write_identity(
        identity_file,
        {
            "user.name": declared.name,
            "user.email": declared.email,
            "user.signingkey": declared.signing_key,
        },
    )


def system_link(
    git_executable: Path, repo_root: Path, host: str, *, enabled: bool
) -> None:
    """Converge Git's system scope, which is ``<install>/etc/gitconfig``.

    Git for Windows never reads ``%ProgramData%\\Git\\config``, so the install's own
    file is the only system config and the original is backed up beside it.

    Raises:
        GitSshError: When the managed source is missing, since a silent skip would
            leave the system scope unmanaged.
    """
    source = repo_root / "src" / "nucleus" / "config" / "git" / f"{host}.gitconfig"
    if not source.is_file():
        raise GitSshError(f"{host}.gitconfig source not found at {source}")
    target = git_executable.parent.parent / "etc" / "gitconfig"
    if enabled:
        _back_up(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_symlink() or target.exists():
            target.unlink()
        target.symlink_to(source)
        return
    # Only a managed symlink is removed; a regular file is unmanaged installer state.
    restore(target)


@dataclass(frozen=True, slots=True)
class _Effects:
    """Every side effect the convergence needs, named once."""

    exists: Callable[[Path], bool]
    """Answer whether a path exists."""

    link: Callable[..., None]
    """Symlink the second path at the first, backing a regular file up first."""

    read: Callable[[Path], str]
    """Read one file, answering an empty string when it is absent."""

    remove: Callable[[Path], None]
    """Remove one file."""

    write: Callable[[Path, str], None]
    """Write one file."""

    write_identity: Callable[[Path, Mapping[str, str]], None]
    """Write the identity keys to the included file."""


def _default_effects() -> _Effects:
    """Return the effects bound to the real filesystem and to ``git``."""
    return _Effects(
        exists=lambda path: path.exists() or path.is_symlink(),
        link=_link,
        read=lambda path: path.read_text() if path.is_file() else "",
        remove=lambda path: path.unlink(),
        write=_write,
        write_identity=_write_identity,
    )


def _link(target: Path, source: Path, *, backup: bool) -> None:
    """Symlink ``source`` at ``target``, keeping any regular file's backup."""
    if backup:
        _back_up(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_symlink() or target.exists():
        target.unlink()
    target.symlink_to(source)


def _write(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` without a byte-order mark."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _write_identity(path: Path, values: Mapping[str, str]) -> None:
    """Write the identity keys to the file the managed config includes."""
    lines = ["[user]"]
    lines.extend(
        f"\t{key.removeprefix('user.')} = {value}" for key, value in values.items()
    )
    _write(path, "\n".join(lines) + "\n")


def _report(level: Level | None, message: str) -> None:
    """Write one console line for ``message``."""
    output.emit(
        _LABEL,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )


def enable_agent(
    *, report: stream.Report | None = None, stage: str = "rebuild"
) -> None:
    """Start the SSH agent at logon, when the service exists.

    The agent is absent on some installs, so its absence is not an error; a failure
    to configure a service that does exist is.

    Raises:
        GitSshError: When the service exists but cannot be configured.
    """
    completed = stream.run(
        (
            process.executable("powershell"),
            "-NoProfile",
            "-Command",
            (
                "$s = Get-Service -Name 'ssh-agent' -ErrorAction SilentlyContinue; "
                "if ($s) { Set-Service -Name 'ssh-agent' -StartupType Automatic; "
                "if ($s.Status -ne 'Running') { Start-Service -Name 'ssh-agent' } }"
            ),
        ),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
        report=report,
        stage=stage,
    )
    if not completed.ok:
        raise GitSshError(
            f"failed to enable the ssh-agent service (exit {completed.returncode}): "
            f"{completed.stderr}"
        )
