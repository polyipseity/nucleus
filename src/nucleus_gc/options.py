"""The ``nucleus gc`` flags, their defaults, and the resolved retention values."""

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from types import MappingProxyType

from nucleus.core import cli as core_cli
from nucleus.core import logs_settings
from nucleus.core.cli import CommandSpec, Option, Parsed, Positional, Subcommand
from nucleus_logs import cli as logs_cli

"""Public API of this module."""
__all__ = ("COMMAND_SPEC", "Options", "Schedule", "disabling_flag", "parse", "schedule")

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

"""The ``--no-*`` spelling that disables each boolean field."""
_DISABLING_FLAGS: Mapping[str, str] = MappingProxyType(
    {field: token for token, field, value in _BOOLEAN_FLAGS if not value}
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
    """The gc flags, with the defaults."""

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


"""The shared ``--help`` option."""
_HELP_OPTION = Option(
    long="--help",
    short="-h",
    dest="help",
    takes_value=False,
    help="Show help.",
)

"""Help text for each boolean GC flag."""
_BOOLEAN_HELP: Mapping[str, tuple[str, str]] = MappingProxyType(
    {
        "tool_cache_gc": (
            "Control bun/cargo/rustc/uv cache gc.",
            "Disable bun/cargo/rustc/uv cache gc.",
        ),
        "git_cache_gc": (
            "Control stale .git cache/state cleanup and git gc --auto.",
            "Disable stale .git cache/state cleanup and git gc --auto.",
        ),
        "hm_gc": (
            "Control Home Manager generation expiration.",
            "Disable Home Manager generation expiration.",
        ),
        "system_gc": (
            "Control system profile generation expiration.",
            "Disable system profile generation expiration.",
        ),
        "nix_artifacts_gc": (
            "Control stale result symlink cleanup.",
            "Disable stale result symlink cleanup.",
        ),
        "nix_gc": (
            "Control nix-collect-garbage.",
            "Disable nix-collect-garbage.",
        ),
        "duperemove_gc": (
            "Control btrfs duperemove on /nix/store.",
            "Disable btrfs duperemove on /nix/store.",
        ),
        "ollama_gc": (
            "Control stale Ollama model removal.",
            "Disable stale Ollama model removal.",
        ),
        "sccache_gc": (
            "Control sccache cache clearing.",
            "Disable sccache cache clearing.",
        ),
        "wallpaper_gc": (
            "Control stale wallpaper gc.",
            "Disable stale wallpaper gc.",
        ),
        "vm_gc": (
            "Control stale VM artifact removal.",
            "Disable stale VM artifact removal.",
        ),
        "vm_data_gc": (
            "Also GC data/ writable disks during VM gc.",
            "Do not GC data/ writable disks during VM gc.",
        ),
        "log_gc": (
            "Control log rotation.",
            "Disable log rotation.",
        ),
        "journald_gc": (
            "Control journald log vacuum.",
            "Disable journald log vacuum.",
        ),
        "scoop_gc": (
            "Control Scoop cache clearing.",
            "Disable Scoop cache clearing.",
        ),
        "dry_run": (
            "Print actions without executing.",
            "Execute actions.",
        ),
    }
)

"""GC fields available only on POSIX hosts."""
_POSIX_FIELDS = frozenset(
    {
        "hm_gc",
        "system_gc",
        "nix_artifacts_gc",
        "nix_gc",
        "duperemove_gc",
        "journald_gc",
    }
)

"""Boolean GC options generated from the shared flag table."""
_BOOLEAN_OPTIONS = tuple(
    option
    for token, field, value in _BOOLEAN_FLAGS
    for option in (
        Option(
            long=token,
            short=None,
            dest=token.removeprefix("--no-").replace("-", "_")
            if token.startswith("--no-")
            else token.removeprefix("--").replace("-", "_"),
            takes_value=False,
            negates=(
                token.removeprefix("--no-").replace("-", "_")
                if token.startswith("--no-")
                else None
            ),
            help=_BOOLEAN_HELP[field][0 if value else 1],
            platforms=("posix",) if field in _POSIX_FIELDS else None,
        )
        for token in (token,)
    )
)

"""Help text for each value-bearing GC flag."""
_VALUE_HELP: Mapping[
    str, tuple[str, str | None, str | None, tuple[str, ...] | None]
] = MappingProxyType(
    {
        "--log-max-size": (
            (
                "Log rotation max file size before rotation"
                f" (built-in fallback: {logs_settings.ROTATION_MAX_SIZE})."
            ),
            "BYTES",
            "bytes",
            None,
        ),
        "--log-max-files": (
            "Number of rotated archives to keep (default: 4).",
            "COUNT",
            "count",
            None,
        ),
        "--log-compress": (
            "Compress rotated logs (default: true).",
            "true|false",
            "enum",
            ("true", "false"),
        ),
        "--expiry": (
            'Master expiry override, such as "14d"; per-tool flags win (default: "7d").',
            "DURATION",
            "string",
            ("posix",),
        ),
        "--generations-keep": (
            "Master generation-count override (default: 7); per-scope flags win.",
            "COUNT",
            "count",
            ("posix",),
        ),
        "--hm-expiry": (
            'Home Manager generation expiry duration in nix format, such as "7d".',
            "DURATION",
            "string",
            ("posix",),
        ),
        "--hm-generations-keep": (
            "Home Manager generations to keep (intersection with --hm-expiry).",
            "COUNT",
            "count",
            ("posix",),
        ),
        "--nix-expiry": (
            'Nix store GC --delete-older-than duration, such as "7d" or "30d".',
            "DURATION",
            "string",
            ("posix",),
        ),
        "--system-generations-keep": (
            "System profile generations to keep (intersection with expiry).",
            "COUNT",
            "count",
            ("posix",),
        ),
    }
)

"""Value-bearing GC options generated from the shared flag table."""
_VALUE_OPTIONS = tuple(
    Option(
        long=token,
        short=None,
        dest=field.replace("-", "_"),
        takes_value=True,
        help=_VALUE_HELP[token][0],
        metavar=_VALUE_HELP[token][1],
        value_type=_VALUE_HELP[token][2],
        choices=((_VALUE_HELP[token][3] or ()) if token == "--log-compress" else ()),
        platforms=(_VALUE_HELP[token][3] if token != "--log-compress" else None),
    )
    for token, field in _VALUES.items()
)

"""The ``--scope`` option selecting user or system scope."""
_SCOPE_OPTION = Option(
    long="--scope",
    short=None,
    dest="scope",
    takes_value=True,
    choices=("user", "system"),
    help="Log root to operate on.",
    metavar="SCOPE",
    value_type="enum",
)

"""The ``--list-logs`` option listing retained log names."""
_LIST_LOGS_OPTION = Option(
    long="--list-logs",
    short=None,
    dest="list_logs",
    takes_value=False,
    help="Print known log names, one per line.",
)

"""The declarative grammar of ``nucleus gc``."""
COMMAND_SPEC = CommandSpec(
    name="gc",
    summary="Clean caches, generations, logs, and stale artifacts.",
    description=(
        "Clean caches, generations, logs, and stale artifacts. Without a "
        "subcommand, run the ordered GC pipeline."
    ),
    options=(
        _LIST_LOGS_OPTION,
        _SCOPE_OPTION,
        *_BOOLEAN_OPTIONS,
        *_VALUE_OPTIONS,
        _HELP_OPTION,
    ),
    subcommands=(
        Subcommand(
            name="cleanup-nix",
            summary="Remove stale Nix build result symlinks.",
            handler="cleanup-nix",
            options=(
                Option(
                    long="--dry-run",
                    short=None,
                    dest="dry_run",
                    takes_value=False,
                    help="Print actions without executing.",
                ),
            ),
        ),
        Subcommand(
            name="ds-store",
            summary="Remove every .DS_Store file under ~/dev.",
            handler="ds-store",
        ),
        Subcommand(
            name="graveyard",
            summary=(
                "Report the rip2 graveyard path, entry count, total bytes, and "
                "oldest entry; deletes nothing."
            ),
            handler="graveyard",
        ),
        Subcommand(
            name="logs",
            summary="Rotate and expire managed logs via nucleus logs; defaults to gc.",
            handler="logs",
            options=logs_cli.COMMAND_SPEC.options,
            subcommands=logs_cli.COMMAND_SPEC.subcommands,
            default_action="gc",
        ),
        Subcommand(
            name="nix-store",
            summary="Prune system generations, then collect the Nix store.",
            handler="nix-store",
        ),
        Subcommand(
            name="preferences",
            summary="Run macOS preferences garbage collection.",
            handler="preferences",
            positionals=(
                Positional(
                    name="domains",
                    required=False,
                    help="Managed preference domains (default: MANAGED_PREF_DOMAINS).",
                ),
            ),
        ),
        Subcommand(
            name="sccache",
            summary="Stop the compiler cache server and clear its directory.",
            handler="sccache",
        ),
    ),
    default_action="pipeline",
)


def disabling_flag(field: str) -> str:
    """Return the ``--no-*`` spelling that disables the boolean ``field``."""
    return _DISABLING_FLAGS[field]


def from_parsed(parsed: Parsed) -> Options:
    """Translate a parsed gc invocation into the flag options structure."""
    options = Options(help=parsed.help)
    fields = (
        "tool_cache_gc",
        "git_cache_gc",
        "hm_gc",
        "system_gc",
        "nix_artifacts_gc",
        "nix_gc",
        "duperemove_gc",
        "ollama_gc",
        "sccache_gc",
        "wallpaper_gc",
        "vm_gc",
        "vm_data_gc",
        "scoop_gc",
        "log_gc",
        "journald_gc",
        "dry_run",
    )
    for field in fields:
        if field in parsed.values:
            options = replace(options, **{field: core_cli.flag(parsed, field)})
    if "git_cache_gc" not in parsed.values:
        options = replace(
            options,
            git_cache_gc=os.environ.get("NUCLEUS_GC_GIT_CACHE_GC", "true") == "true",
        )
    for field in _VALUES.values():
        dest = field.replace("-", "_")
        if dest in parsed.values:
            options = replace(options, **{dest: core_cli.value(parsed, dest)})
    return options


def parse(arguments: Sequence[str]) -> Options:
    """Return the options ``arguments`` name through the shared parser."""
    return from_parsed(core_cli.parse(COMMAND_SPEC, arguments))


def schedule(options: Options) -> Schedule:
    """Return the retention values resolved after the flag parse.

    The precedence: the per-scope flag, then its per-scope variable, then the
    master ``--expiry`` flag, then ``NUCLEUS_GC_EXPIRY``.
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
