"""Cache cleanup: tool caches, the compiler cache, models, and journald."""

import os
import re
import shutil
from pathlib import Path

from nucleus.core import stream
from nucleus.core.command import command_argv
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

"""The header line that opens one cargo-cache summary block."""
_CARGO_BLOCK = re.compile(r"^Cargo cache '.*':$", re.MULTILINE)

"""The total line inside a cargo-cache summary block."""
_CARGO_TOTAL = re.compile(r"^\s*Total:\s+(.+?)\s*$", re.MULTILINE)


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
                "LOCALAPPDATA is unset, cannot locate the platform cache root"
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
        console.say("cargo-cache unavailable, skipping cargo cache gc")
    elif not cargo_home.is_dir():
        console.say(
            f"cargo cache directory '{cargo_home}' is missing, skipping cargo cache gc"
        )
    else:
        completed = context.child(
            ("cargo-cache", "-r", "all"),
            display=stream.Display.HIDDEN,
            reason=stream.HiddenReason.PROTOCOL,
            label="gc",
            check=False,
        )
        if completed.returncode != 0:
            console.warn("cargo-cache gc failed, continuing GC workflow")
        else:
            total = _cargo_total(completed.stdout)
            if total is None:
                console.warn(
                    "cargo-cache reported no cache summary, continuing GC workflow"
                )
            else:
                console.say(f"cargo cache: {total}")
    _clear(platform_root / _UV, "uv cache")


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


def sccache() -> None:
    """Stop the compiler cache server and clear its directory."""
    if shutil.which("sccache") is None:
        console.warn("sccache unavailable, skipping sccache cache gc")
        return
    console.say("sccache: clearing cache")
    # WHY best effort: sccache has no --clear flag and its server may not run.
    context.child(
        ("sccache", "--stop-server"),
        display=stream.Display.LIVE,
        label="gc",
        check=False,
    )
    cache = _sccache_dir()
    if not cache.is_dir():
        return
    entries = tuple(
        entry for entry in cache.iterdir() if not entry.name.startswith(".")
    )
    if deletion.remove_entries(entries) != len(entries):
        console.warn(f"failed to clear sccache cache at '{cache}'")


def ollama(root: Path) -> int:
    """Drop Ollama models the manifest no longer names, through the ai command."""
    if shutil.which("ollama") is None:
        console.say("ollama unavailable, skipping ollama model gc")
        return 0
    return context.child(
        command_argv(root / "src", "ai", "sync", "--gc-only"),
        display=stream.Display.LIVE,
        label="",
        check=False,
    ).returncode


def journald_available() -> bool:
    """Return whether this host has a Linux journal for journalctl to vacuum."""
    return _is_linux() and shutil.which("journalctl") is not None


def journald(expiry: str) -> None:
    """Vacuum the journal to ``expiry``, best effort on hosts without a journal."""
    if not journald_available():
        return
    # WHY best effort: a container or a non-systemd host has no journal to vacuum,
    # and that is a skip rather than a GC failure.
    context.child(
        ("journalctl", f"--vacuum-time={expiry}"),
        display=stream.Display.LIVE,
        label="gc",
        check=False,
    )


def _is_linux() -> bool:
    """Return whether this host is Linux rather than macOS or Windows."""
    return not context.is_darwin() and not context.is_windows()


def _clear(directory: Path, label: str) -> None:
    """Remove every entry of ``directory``, warning once when any stays."""
    if not directory.is_dir():
        return
    entries = tuple(directory.iterdir())
    if not entries:
        return
    if deletion.remove_entries(entries) != len(entries):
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
        raise console.GcError("USERPROFILE is unset, cannot locate the Scoop shims")
    shims = Path(profile) / "scoop" / "shims"
    if not (shims / "scoop.cmd").is_file():
        return 0
    console.say("cleaning scoop cache...")
    completed = context.child(
        (str(shims / "scoop.cmd"), "cleanup", "*"),
        display=stream.Display.LIVE,
        label="gc",
        check=False,
        env={**os.environ, "PATH": f"{shims}{os.pathsep}{os.environ.get('PATH', '')}"},
    )
    return completed.returncode
