"""The ``rip`` shims that route every deletion command on Windows.

The deploy copies ``rip.exe`` to every deletion-command name in two directories,
records the copies and the SHA256 of the binary they came from in a manifest,
and wires cmd.exe and Git Bash to call them.

The manifest is the part that matters: the copies are identical files, so the
deletion filter cannot tell a deployed shim from any other binary on PATH by its
target. Recording each copy beside the hash of its source is what lets the filter
prove a shim is the one this step deployed.
"""

import hashlib
import os
import shutil
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import fs, jsonio, output, process, stream
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level
from nucleus_windows import managed_paths

"""Public API of this module."""
__all__ = ("SafeDeleteError", "converge", "manifest", "manifest_path")

"""The command every reported line carries."""
_LABEL = "safe-delete shims"

"""The deletion-command names, as the Windows union spells them."""
SHIM_NAMES: tuple[str, ...] = (
    "del.exe",
    "erase.exe",
    "rd.exe",
    "ri.exe",
    "rm.exe",
    "rmdir.exe",
)

"""The manifest version the deletion filter reads."""
_MANIFEST_VERSION = 1

"""The doskey aliases vanilla cmd.exe gets, one CRLF-terminated line each."""
_DOSKEY = "@echo off\r\n" + "".join(
    f"doskey {command[:-4]}=rip.exe $*\r\n" for command in SHIM_NAMES
)

"""The Git Bash snippet, which only applies to an interactive shell."""
_BASHRC_MARKER = "Nucleus safe-delete"

"""The Git Bash snippet that routes the whole deletion union at ``rip``."""
_BASHRC = (
    f"# {_BASHRC_MARKER}: deletion union -> rip (graveyard)\n"
    "if [[ $- == *i* ]]; then "
    "alias rm='rip'; alias del='rip'; alias rd='rip'; alias rmdir='rip'; "
    "alias erase='rip'; alias ri='rip'; alias unlink='rip'; alias shred='rip'; "
    "echo '[SafeDelete] deletion commands -> rip. Use rip -u to undo.'; fi\n"
)

"""The Clink filter deployed beside the shims."""
_CLINK_LUA = Path("src", "nucleus_windows", "platform", "user", "clink", "safedel.lua")


class SafeDeleteError(RuntimeError):
    """A shim or its manifest could not be converged."""


@dataclass(frozen=True, slots=True)
class Shim:
    """One deployed shim copy and the name it answers."""

    name: str
    """The copied file's name, such as ``rm.exe``."""

    path: Path
    """The absolute path of the copy."""


def manifest_path(user_root: Path) -> Path:
    """Return ``state\\safe-delete\\shims.json`` below ``user_root``."""
    return user_root / "state" / "safe-delete" / "shims.json"


def manifest(
    rip_exe: Path, bin_dir: Path, shim_dir: Path, *, digest: str
) -> Mapping[str, JSON]:
    """Return the manifest document the filter reads.

    The shims are ordered by name then path, so repeated runs write identical
    bytes and the manifest never churns.

    Raises:
        SafeDeleteError: When ``rip_exe`` is missing, because a manifest without
            the hash of the binary that backed it proves nothing.
    """
    if not rip_exe.is_file():
        raise SafeDeleteError(
            f"rip.exe not found at {rip_exe!r}, refusing to write a manifest without its hash"
        )
    shims = sorted(
        (
            Shim(name=name, path=directory / name)
            for directory in (bin_dir, shim_dir)
            for name in SHIM_NAMES
        ),
        key=lambda shim: (shim.name, str(shim.path)),
    )
    return {
        "version": _MANIFEST_VERSION,
        "ripHash": digest,
        "shims": [{"name": shim.name, "path": str(shim.path)} for shim in shims],
    }


def converge(
    repo_root: Path,
    user_root: Path,
    user_profile: Path,
    *,
    enabled: bool,
    environ: Mapping[str, str] | None = None,
    effects: _Effects | None = None,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Deploy or remove the shims, their manifest, and the two shell hooks.

    ``enabled`` false removes the shims, the Clink filter, and the manifest, and
    leaves the shell hooks alone: they are harmless without the binaries.

    Raises:
        SafeDeleteError: When ``rip.exe`` is missing while enabled, so a manifest
            never outlives the binary whose hash it records.
    """
    applied = (
        _default_effects(report=report, stage=stage) if effects is None else effects
    )
    bin_dir = user_root / "bin"
    shim_dir = user_profile / ".local" / "bin"
    clink_dir = _clink_dir(environ)
    clink_lua = clink_dir / "safedel.lua"
    record = manifest_path(user_root)
    if not enabled:
        for directory in (bin_dir, shim_dir):
            for name in SHIM_NAMES:
                applied.remove(directory / name)
        applied.remove(clink_lua)
        applied.remove(record)
        return

    resolved = os.environ if environ is None else environ
    rip_exe = (
        managed_paths.host_path(managed_paths.scoop_shims_dir(resolved)) / "rip.exe"
    )
    if not rip_exe.is_file():
        applied.remove(record)
        _report(
            Level.WARNING,
            f"rip.exe not found at {rip_exe}, run the scoop setup first",
        )
        return

    (user_root / "state" / "rip" / "graveyard").mkdir(parents=True, exist_ok=True)
    bin_dir.mkdir(parents=True, exist_ok=True)
    shim_dir.mkdir(parents=True, exist_ok=True)
    for directory in (bin_dir, shim_dir):
        for name in SHIM_NAMES:
            applied.copy(rip_exe, directory / name)

    record.parent.mkdir(parents=True, exist_ok=True)
    fs.write_text_atomic(
        record,
        jsonio.dumps(
            manifest(rip_exe, bin_dir, shim_dir, digest=applied.digest(rip_exe))
        ),
    )

    clink_dir.mkdir(parents=True, exist_ok=True)
    source = repo_root / _CLINK_LUA
    if source.is_file():
        applied.copy(source, clink_lua)
    applied.note_autorun(bin_dir / "cmd_aliases.cmd")
    applied.note_bashrc(user_profile / ".bashrc")


@dataclass(frozen=True, slots=True)
class _Effects:
    """Every side effect the convergence needs, named once."""

    copy: Callable[[Path, Path], None]
    """Copy the first path to the second, replacing it."""

    digest: Callable[[Path], str]
    """Return the lower-case SHA256 of a file."""

    note_autorun: Callable[[Path], None]
    """Register the doskey aliases in cmd.exe's AutoRun."""

    note_bashrc: Callable[[Path], None]
    """Append the deletion-union snippet to the user's Git Bash rc when absent."""

    remove: Callable[[Path], None]
    """Remove the path when it is there, and do nothing when it is not."""


def _copy(source: Path, target: Path) -> None:
    """Copy ``source`` to ``target``, replacing it."""
    shutil.copy2(source, target)


def _default_effects(
    *, report: stream.Report | None = None, stage: str = "rebuild"
) -> _Effects:
    """Return the effects bound to the real filesystem."""
    return _Effects(
        copy=_copy,
        digest=_sha256,
        note_autorun=lambda *args, **kwargs: _note_autorun(
            *args, **kwargs, report=report, stage=stage
        ),
        note_bashrc=_note_bashrc,
        remove=_remove,
    )


def _sha256(path: Path) -> str:
    """Return the lower-case SHA256 of ``path``."""
    digest = hashlib.sha256()
    digest.update(path.read_bytes())
    return digest.hexdigest()


def _remove(path: Path) -> None:
    """Remove ``path`` when it is there, which every removal here tolerates."""
    if path.is_symlink() or path.is_file():
        path.unlink()


def _note_autorun(
    doskey: Path, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> None:
    """Write the doskey aliases and register them in cmd.exe's AutoRun.

    The file is written and registered unconditionally rather than only when
    ``clink`` is absent: a clink that is present may still not load the Lua
    filter, so cmd.exe needs the mapping either way.
    """
    fs.write_text(doskey, _DOSKEY)
    _append_autorun(f'"{doskey}"', "cmd_aliases", report=report, stage=stage)


def _note_bashrc(bashrc: Path) -> None:
    """Append the Git Bash snippet when ``bashrc`` does not already carry it."""
    existing = fs.read_text(bashrc) if bashrc.is_file() else ""
    if _BASHRC_MARKER in existing:
        return
    fs.write_text(bashrc, existing + _BASHRC)


def _append_autorun(
    entry: str,
    marker: str,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Append ``entry`` to ``HKCU``'s AutoRun value unless ``marker`` is there.

    The value is read and written through ``powershell``, which is how the rest of
    this package reaches the registry, so a missing value is simply an empty one.
    """
    script = (
        "$key = 'HKCU:\\Software\\Microsoft\\Command Processor'; "
        "$current = (Get-ItemProperty -Path $key -Name AutoRun "
        "-ErrorAction SilentlyContinue).AutoRun; "
        f"if ($current -notlike '*{marker}*') {{ "
        f"$next = if ($current) {{ \"$current & {entry}\" }} else {{ '{entry}' }}; "
        "Set-ItemProperty -Path $key -Name AutoRun -Value $next -Type String }"
    )
    completed = stream.run(
        (process.executable("powershell"), "-NoProfile", "-Command", script),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
        report=report,
        stage=stage,
    )
    if not completed.ok:
        raise SafeDeleteError(
            f"could not register the cmd.exe AutoRun entry, exit {completed.returncode}"
        )


def _clink_dir(environ: Mapping[str, str] | None) -> Path:
    """Return Clink's config directory below ``LOCALAPPDATA``."""
    resolved = os.environ if environ is None else environ
    local = resolved.get("LOCALAPPDATA")
    if not bool(local):
        raise SafeDeleteError(
            "LOCALAPPDATA is not set, so Clink's directory is unknown"
        )
    return Path(local) / "clink"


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
