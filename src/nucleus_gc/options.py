"""The ``nucleus gc`` flags, their defaults, and the resolved retention values."""

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from types import MappingProxyType

from nucleus_gc import console

"""Public API of this module."""
__all__ = ("Options", "Schedule", "parse", "schedule")

"""The default expiry when no flag and no variable names one."""
_DEFAULT_EXPIRY = "7d"

"""The default generation count when no flag and no variable names one."""
_DEFAULT_GENERATIONS = "7"

"""Every boolean flag, the field it writes, and the value it sets."""
_BOOLEAN_FLAGS: tuple[tuple[str, str, bool], ...] = (
    ("--tool-cache-gc", "tool_cache_gc", True),
    ("--no-tool-cache-gc", "tool_cache_gc", False),
    ("--git-cache-gc", "git_cache_gc", True),
    ("--no-git-cache-gc", "git_cache_gc", False),
    ("--hm-gc", "hm_gc", True),
    ("--no-hm-gc", "hm_gc", False),
    ("--system-gc", "system_gc", True),
    ("--no-system-gc", "system_gc", False),
    ("--nix-artifacts-gc", "nix_artifacts_gc", True),
    ("--no-nix-artifacts-gc", "nix_artifacts_gc", False),
    ("--nix-gc", "nix_gc", True),
    ("--no-nix-gc", "nix_gc", False),
    ("--duperemove-gc", "duperemove_gc", True),
    ("--no-duperemove-gc", "duperemove_gc", False),
    ("--ollama-gc", "ollama_gc", True),
    ("--no-ollama-gc", "ollama_gc", False),
    ("--sccache-gc", "sccache_gc", True),
    ("--no-sccache-gc", "sccache_gc", False),
    ("--wallpaper-gc", "wallpaper_gc", True),
    ("--no-wallpaper-gc", "wallpaper_gc", False),
    ("--vm-gc", "vm_gc", True),
    ("--no-vm-gc", "vm_gc", False),
    ("--vm-data-gc", "vm_data_gc", True),
    ("--no-vm-data-gc", "vm_data_gc", False),
    ("--log-gc", "log_gc", True),
    ("--no-log-gc", "log_gc", False),
    ("--journald-gc", "journald_gc", True),
    ("--no-journald-gc", "journald_gc", False),
    ("--scoop-gc", "scoop_gc", True),
    ("--no-scoop-gc", "scoop_gc", False),
    ("--dry-run", "dry_run", True),
    ("--no-dry-run", "dry_run", False),
)

"""The boolean flags keyed by their spelling, mapped to ``(field, value)``."""
_BOOLEANS: Mapping[str, tuple[str, bool]] = MappingProxyType(
    {token: (field, value) for token, field, value in _BOOLEAN_FLAGS}
)

"""Every value-taking flag and the field that carries its value."""
_VALUES: Mapping[str, str] = MappingProxyType(
    {
        "--expiry": "expiry",
        "--generations-keep": "generations_keep",
        "--hm-expiry": "hm_expiry",
        "--hm-generations-keep": "hm_generations_keep",
        "--log-compress": "log_compress",
        "--log-max-files": "log_max_files",
        "--log-max-size": "log_max_size",
        "--nix-expiry": "nix_expiry",
        "--system-generations-keep": "system_generations_keep",
    }
)


@dataclass(frozen=True, slots=True)
class Options:
    """The gc flags, with the shell's defaults."""

    tool_cache_gc: bool = True
    git_cache_gc: bool = True
    hm_gc: bool = True
    system_gc: bool = True
    nix_artifacts_gc: bool = True
    nix_gc: bool = True
    duperemove_gc: bool = True
    ollama_gc: bool = True
    sccache_gc: bool = True
    wallpaper_gc: bool = True
    vm_gc: bool = True
    vm_data_gc: bool = False
    scoop_gc: bool = True
    log_gc: bool = True
    journald_gc: bool = True
    dry_run: bool = False
    log_max_size: str = ""
    log_max_files: str = ""
    log_compress: str = ""
    expiry: str = ""
    generations_keep: str = ""
    hm_expiry: str = ""
    hm_generations_keep: str = ""
    nix_expiry: str = ""
    system_generations_keep: str = ""
    help: bool = False


@dataclass(frozen=True, slots=True)
class Schedule:
    """The retention values every step reads, after flags and variables resolve."""

    hm_expiry: str
    hm_generations_keep: str
    nix_expiry: str
    system_expiry: str
    system_generations_keep: str


def parse(arguments: Sequence[str]) -> Options:
    """Return the options ``arguments`` name, refusing what the shell refused."""
    options = replace(
        Options(),
        git_cache_gc=os.environ.get("NUCLEUS_GC_GIT_CACHE_GC", "true") == "true",
    )
    index = 0
    while index < len(arguments):
        token = arguments[index]
        if token in ("-h", "--help"):
            options = replace(options, help=True)
        elif token in _BOOLEANS:
            field, value = _BOOLEANS[token]
            options = replace(options, **{field: value})
        elif token in _VALUES:
            if index + 1 >= len(arguments):
                console.error(f"{token} requires a value")
            index += 1
            options = replace(options, **{_VALUES[token]: arguments[index]})
        else:
            console.error(f"unsupported argument '{token}'")
        index += 1
    return options


def schedule(options: Options) -> Schedule:
    """Return the retention values the shell resolved after its flag parse.

    The precedence is the shell's: the per-scope flag, then its per-scope
    variable, then the master ``--expiry`` flag, then ``NUCLEUS_GC_EXPIRY``.
    """
    master_expiry = options.expiry or os.environ.get(
        "NUCLEUS_GC_EXPIRY", _DEFAULT_EXPIRY
    )
    generations = options.generations_keep or os.environ.get(
        "NUCLEUS_GC_GENERATIONS_KEEP", _DEFAULT_GENERATIONS
    )
    return Schedule(
        hm_expiry=options.hm_expiry
        or os.environ.get("NUCLEUS_GC_HM_EXPIRY")
        or master_expiry,
        hm_generations_keep=options.hm_generations_keep
        or os.environ.get("NUCLEUS_GC_HM_GENERATIONS_KEEP")
        or generations,
        nix_expiry=options.nix_expiry
        or os.environ.get("NUCLEUS_GC_NIX_EXPIRY")
        or master_expiry,
        system_expiry=master_expiry,
        system_generations_keep=options.system_generations_keep
        or os.environ.get("NUCLEUS_GC_SYSTEM_GENERATIONS_KEEP")
        or generations,
    )
