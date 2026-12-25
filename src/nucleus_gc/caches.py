"""Cache cleanup: tool caches, the compiler cache, models, and journald."""

import os
import shutil
from pathlib import Path

from nucleus.core import stream
from nucleus.core.command import command_argv
from nucleus_gc import console, context, deletion

"""Public API of this module."""
__all__ = ("journald", "ollama", "sccache", "scoop", "tool_caches")

"""The uv directory under the platform cache root."""
_UV = "uv"

"""The cargo-binstall directory under the platform cache root."""
_CARGO_BINSTALL = "cargo-binstall"

"""The sccache cache directory name under the macOS cache root."""
_SCCACHE_MACOS = Path("Mozilla.sccache")


def tool_caches() -> None:
    """Clear the bun, cargo-binstall, rustup, cargo, and uv caches."""
    home = Path.home()
    cargo_home = Path(os.environ.get("CARGO_HOME") or home / ".cargo")
    rustup_home = Path(os.environ.get("RUSTUP_HOME") or home / ".rustup")
    if context.is_darwin():
        platform_root = home / "Library" / "Caches"
    elif context.is_windows():
        local = os.environ.get("LOCALAPPDATA")
        if not bool(local):
            raise console.GcError(
                "LOCALAPPDATA is unset; cannot locate the platform cache root"
            )
        platform_root = Path(local)
    else:
        platform_root = _xdg_cache()
    bun = Path(
        os.environ.get("BUN_INSTALL_CACHE_DIR") or home / ".bun" / "install" / "cache"
    )
    _clear(bun, "bun install cache")
    _clear(platform_root / _CARGO_BINSTALL, "cargo-binstall cache")
    _clear(rustup_home / "tmp", "rustup temporary cache")
    if shutil.which("cargo-cache") is None:
        console.say("cargo-cache unavailable; skipping cargo cache gc")
    elif not cargo_home.is_dir():
        console.say(
            f"cargo cache directory '{cargo_home}' is missing; skipping cargo cache gc"
        )
    elif (
        stream.run(
            ("cargo-cache", "-r", "all"),
            display=stream.Display.LIVE,
            label="gc",
            check=False,
        ).returncode
        != 0
    ):
        console.warn("cargo-cache gc failed; continuing GC workflow")
    _clear(platform_root / _UV, "uv cache")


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


def sccache() -> None:
    """Stop the compiler cache server and clear its directory."""
    if shutil.which("sccache") is None:
        console.warn("sccache unavailable; skipping sccache cache gc")
        return
    console.say("sccache: clearing cache")
    # WHY best effort: sccache has no --clear flag and its server may not run.
    stream.run(
        ("sccache", "--stop-server"),
        display=stream.Display.LIVE,
        label="gc",
        check=False,
    )
    cache = _sccache_dir()
    if not cache.is_dir():
        return
    for entry in cache.iterdir():
        if entry.name.startswith("."):
            continue
        if not deletion.remove(entry, recursive=True):
            console.error(f"failed to clear sccache cache entry '{entry}'")


def ollama(root: Path) -> int:
    """Drop Ollama models the manifest no longer names, through the ai command."""
    if shutil.which("ollama") is None:
        console.say("ollama unavailable; skipping ollama model gc")
        return 0
    return stream.run(
        command_argv(root / "src", "ai", "sync", "--gc-only"),
        display=stream.Display.LIVE,
        label="gc",
        check=False,
    ).returncode


def journald(expiry: str) -> None:
    """Vacuum the journal to ``expiry``, best effort on hosts without a journal."""
    if shutil.which("journalctl") is None:
        console.say("journalctl unavailable; skipping journald vacuum")
        return
    # WHY best effort: a container or a non-systemd host has no journal to vacuum,
    # and that is a skip rather than a GC failure.
    stream.run(
        ("journalctl", f"--vacuum-time={expiry}"),
        display=stream.Display.LIVE,
        label="gc",
        check=False,
    )


def _clear(directory: Path, label: str) -> None:
    """Remove every entry of ``directory``, warning once when any stays."""
    if not directory.is_dir():
        return
    failed = False
    for entry in directory.iterdir():
        if not deletion.remove(entry, recursive=True):
            failed = True
    if failed:
        console.warn(f"failed to gc {label} at '{directory}'")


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
                "LOCALAPPDATA is unset; cannot locate the sccache cache"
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
        raise console.GcError("USERPROFILE is unset; cannot locate the Scoop shims")
    shims = Path(profile) / "scoop" / "shims"
    if not (shims / "scoop.cmd").is_file():
        console.say("scoop not installed; skipping scoop gc")
        return 0
    console.say("running scoop cleanup...")
    completed = stream.run(
        (str(shims / "scoop.cmd"), "cleanup", "*"),
        display=stream.Display.LIVE,
        label="gc",
        check=False,
        env={**os.environ, "PATH": f"{shims}{os.pathsep}{os.environ.get('PATH', '')}"},
    )
    return completed.returncode
