"""Cache cleanup: tool caches, the compiler cache, models, and journald."""

import os
import re
import shutil
from pathlib import Path

from nucleus.core import process, stream
from nucleus.core.command import command_argv
from nucleus.core.identity import GC
from nucleus_gc import console, context, deletion

"""Public API of this module."""
__all__ = (
    "journald",
    "journald_available",
    "ollama",
    "sccache",
    "scoop",
    "tool_caches",
)

"""The uv directory under the platform cache root."""
_UV = "uv"

"""The cargo-binstall directory under the platform cache root."""
_CARGO_BINSTALL = "cargo-binstall"

"""The sccache cache directory name under the macOS cache root."""
_SCCACHE_MACOS = Path("Mozilla.sccache")

"""Cache entry names that are Finder metadata and stay in place."""
_IGNORED_CACHE_ENTRIES = frozenset({".DS_Store"})

"""The header line that opens one cargo-cache summary block."""
_CARGO_BLOCK = re.compile(r"^Cargo cache '.*':$", re.MULTILINE)

"""The total line inside a cargo-cache summary block."""
_CARGO_TOTAL = re.compile(r"^\s*Total:\s+(.+?)\s*$", re.MULTILINE)

"""The stderr text sccache prints when --stop-server cannot reach a server.

WHY upstream source: sccache v0.18.0 and v0.19.0 ``src/commands.rs``
``Command::StopServer`` calls
``connect_to_server(&get_addr()).context("couldn't connect to server")?``,
and ``src/lib.rs`` prints ``sccache: error: {e}`` plus each cause on stderr and
exits 2 for any ``run_command`` error. That status is not unique to an absent
server, so the message identifies the no-server case, not the status.
"""
_NO_SERVER_STDERR = "couldn't connect to server"


def tool_caches() -> int:
    """Clear the bun, cargo-binstall, rustup, cargo, and uv caches.

    Returns how many cache entries and commands failed, zero when every cache
    cleared.
    """
    home = Path.home()
    cargo_home = Path(os.environ.get("CARGO_HOME") or home / ".cargo")
    rustup_home = Path(os.environ.get("RUSTUP_HOME") or home / ".rustup")
    failures = 0
    platform_root: Path | None
    if context.is_darwin():
        platform_root = home / "Library" / "Caches"
    elif context.is_windows():
        local = os.environ.get("LOCALAPPDATA")
        if bool(local):
            platform_root = Path(local)
        else:
            console.error_line(
                "LOCALAPPDATA is unset, cannot locate the platform cache root"
            )
            platform_root = None
            failures += 1
    else:
        platform_root = _xdg_cache()
    bun = Path(
        os.environ.get("BUN_INSTALL_CACHE_DIR") or home / ".bun" / "install" / "cache"
    )
    failures += _clear(bun, "bun install cache")
    if platform_root is not None:
        failures += _clear(platform_root / _CARGO_BINSTALL, "cargo-binstall cache")
    failures += _clear(rustup_home / "tmp", "rustup temporary cache")
    if shutil.which("cargo-cache") is None:
        console.say("cargo-cache unavailable, cargo cache gc is a no-op")
    elif not cargo_home.is_dir():
        console.say(
            f"cargo cache directory '{cargo_home}' is missing, "
            "cargo cache gc is a no-op"
        )
    else:
        completed = context.child(
            ("cargo-cache", "-r", "all"),
            display=stream.Display.HIDDEN,
            reason=stream.HiddenReason.PROTOCOL,
            label=GC.name,
            check=False,
        )
        if completed.returncode != 0:
            console.error_line(f"cargo-cache gc exited {completed.returncode}")
            failures += 1
        else:
            total = _cargo_total(completed.stdout)
            if total is None:
                console.error_line(
                    "cargo-cache reported no cache summary, cache state unknown"
                )
                failures += 1
            else:
                console.say(f"cargo cache cleared, {total} remains")
    if platform_root is not None:
        failures += _clear(platform_root / _UV, "uv cache")
    return failures


def _cargo_total(output: str) -> str | None:
    """Return the total line of the last cargo-cache summary block."""
    starts = tuple(match.start() for match in _CARGO_BLOCK.finditer(output))
    if not starts:
        return None
    total = _CARGO_TOTAL.search(output[starts[-1] :])
    return " ".join(total.group(1).split()) if total is not None else None


def ds_store() -> int:
    """Remove every ``.DS_Store`` under ``~/dev`` and report how many went.

    The dev root is created when missing, so the maintenance timer stays safe on
    a host that has not checked a repository out yet.
    """
    root = Path.home() / "dev"
    root.mkdir(parents=True, exist_ok=True)
    removed = 0
    for candidate in root.rglob(".DS_Store"):
        if not candidate.is_file():
            continue
        candidate.unlink()
        removed += 1
    if removed:
        console.say(f"removed {removed} .DS_Store files from ~/dev")
    return removed


def sccache() -> int:
    """Stop the compiler cache server and clear its directory.

    Returns the stop or clear failure status, zero when the cache cleared. The
    stop runs captured and hidden because sccache has no --clear flag and its
    no-server answer is machine-read.
    """
    if shutil.which("sccache") is None:
        console.say("sccache unavailable, sccache cache gc is a no-op")
        return 0
    console.say("sccache: clearing cache")
    stopped = context.child(
        ("sccache", "--stop-server"),
        display=stream.Display.HIDDEN,
        reason=stream.HiddenReason.PROTOCOL,
        label=GC.name,
        check=False,
    )
    if stopped.returncode != 0 and not _server_absent(stopped):
        message = f"sccache --stop-server exited {stopped.returncode}"
        detail = _last_line(stopped.stderr)
        if detail:
            message += f", {detail}"
        console.error_line(message)
        return stopped.returncode
    try:
        cache = _sccache_dir()
    except console.GcError as error:
        if not error.reported:
            console.error_line(str(error))
        return error.code
    if not cache.is_dir():
        return 0
    entries = tuple(cache.iterdir())
    if not entries:
        return 0
    return 1 if _clear_entries(cache, entries, "sccache cache") else 0


def _server_absent(completed: process.Completed) -> bool:
    """Return whether ``sccache --stop-server`` found no running server.

    WHY the message and any nonzero status: sccache v0.18.0 and v0.19.0
    ``src/commands.rs`` ``Command::StopServer`` runs
    ``connect_to_server(&get_addr()).context("couldn't connect to server")?``,
    and ``src/lib.rs`` reports any ``run_command`` error on stderr as
    ``sccache: error: <message>`` and exits 2. Because that status covers every
    command error, the upstream text is the no-server signal and any nonzero
    status carrying it is the already-stopped outcome; a nonzero status without
    that text stays a failure.
    """
    return completed.returncode != 0 and _NO_SERVER_STDERR in completed.stderr


def _last_line(text: str) -> str:
    """Return the last non-empty line of ``text``, or an empty string."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else ""


def ollama(root: Path) -> int:
    """Drop Ollama models the manifest no longer names, through the ai command."""
    if shutil.which("ollama") is None:
        console.say("ollama unavailable, ollama model gc is a no-op")
        return 0
    completed = context.child(
        command_argv(root / "src", "ai", "sync", "--gc-only"),
        display=stream.Display.LIVE,
        label="",
        check=False,
    )
    if completed.returncode != 0:
        return completed.returncode
    return 0


def journald_available() -> bool:
    """Return whether this host has a Linux journal for journalctl to vacuum."""
    return _is_linux() and shutil.which("journalctl") is not None


def journald(expiry: str) -> int:
    """Vacuum the journal to ``expiry``, returning journalctl's status.

    A container or a non-systemd host has no journal to vacuum, so a host
    without journalctl is a no-op instead of failing.
    """
    if not journald_available():
        return 0
    completed = context.child(
        ("journalctl", f"--vacuum-time={expiry}"),
        display=stream.Display.LIVE,
        label=GC.name,
        check=False,
    )
    if completed.returncode != 0:
        return completed.returncode
    return 0


def _is_linux() -> bool:
    """Return whether this host is Linux rather than macOS or Windows."""
    return not context.is_darwin() and not context.is_windows()


def _clear(directory: Path, label: str) -> int:
    """Remove every non-ignored entry of ``directory`` and return failures.

    WHY one rule: every cache directory holds only regenerable entries, so the
    same bulk removal clears every entry that is not ignored metadata,
    dot-prefixed ones included.
    """
    if not directory.is_dir():
        return 0
    entries = tuple(directory.iterdir())
    if not entries:
        return 0
    return _clear_entries(directory, entries, label)


def _clear_entries(directory: Path, entries: tuple[Path, ...], label: str) -> int:
    """Clear non-ignored ``entries`` in one bulk call and report the failed count."""
    real = tuple(path for path in entries if path.name not in _IGNORED_CACHE_ENTRIES)
    if not real:
        return 0
    removed, remaining = deletion.remove_entries(real)
    failed = len(real) - removed
    if not failed and not remaining:
        return 0
    names = ", ".join(sorted(path.name for path in remaining))
    detail = f"{failed} of {len(real)} entries not confirmed removed"
    if names:
        detail += f", remaining: {names}"
    console.error_line(f"failed to clear {label} at '{directory}', {detail}")
    return failed or 1


def _xdg_cache() -> Path:
    """Return the XDG cache root, defaulting to ``~/.cache``."""
    override = os.environ.get("XDG_CACHE_HOME")
    return Path(override) if bool(override) else Path.home() / ".cache"


def _sccache_dir() -> Path:
    """Return the compiler cache directory."""
    override = os.environ.get("SCCACHE_DIR")
    if bool(override):
        return Path(override)
    if context.is_darwin():
        return Path.home() / "Library" / "Caches" / _SCCACHE_MACOS
    if context.is_windows():
        local = os.environ.get("LOCALAPPDATA")
        if not bool(local):
            raise console.GcError(
                "LOCALAPPDATA is unset, cannot locate the sccache cache"
            )
        return Path(local) / "Mozilla" / "sccache"
    return _xdg_cache() / "sccache"


def scoop() -> int:
    """Clean every Scoop cache, returning the command's exit status.

    WHY the shim path instead of a PATH lookup: the shim directory is where a
    per-user install lands, and a scheduled or elevated session does not always
    carry it. An absent Scoop is reported as unavailable rather than as empty.
    """
    if not context.is_windows():
        return 0
    profile = os.environ.get("USERPROFILE")
    if not bool(profile):
        console.error_line("USERPROFILE is unset, cannot locate the Scoop shims")
        return 1
    shims = Path(profile) / "scoop" / "shims"
    if not (shims / "scoop.cmd").is_file():
        return 0
    console.say("cleaning scoop cache...")
    completed = context.child(
        (str(shims / "scoop.cmd"), "cleanup", "*"),
        display=stream.Display.LIVE,
        label=GC.name,
        check=False,
        env={**os.environ, "PATH": f"{shims}{os.pathsep}{os.environ.get('PATH', '')}"},
    )
    return completed.returncode
