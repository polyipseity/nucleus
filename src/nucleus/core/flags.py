"""The global flag table and the command that honours each flag.

The data mirrors ``src/modules/completions/nucleus-cli-spec.json``, the single
source of truth for shell completion. That file ships for shells and is not
packaged with the wheel, so the table lives here in code and
``tests/nucleus/core/test_flags.py`` proves the two agree.

The spec describes ``--help``, ``--json``, ``--dry-run`` and ``--list-logs``
with per-command wording, and spells ``--verbose`` with a value for ``check``
and ``test`` but without one for ``svc``. A single table cannot hold two
spellings of one flag, so the first declaration in the spec's app order wins.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

"""Public API of this module."""
__all__ = (
    "COMMAND_FLAGS",
    "COMMAND_SUMMARIES",
    "FLAGS",
    "Flag",
)


@dataclass(frozen=True, slots=True)
class Flag:
    """One global flag: both names, whether it consumes a value, and its help text."""

    long: str
    short: str | None
    takes_value: bool
    description: str
    choices: tuple[str, ...] = ()


"""Every flag the completion spec names, in alphabetical order of its long name."""
_FLAGS: tuple[Flag, ...] = (
    Flag(
        "--accelerator",
        None,
        True,
        "QEMU accelerator override",
        (
            "hvf",
            "kvm",
            "tcg",
        ),
    ),
    Flag(
        "--accept-gsi-license",
        None,
        False,
        "Accept the GSI license for Android GSI downloads",
        (),
    ),
    Flag("--ai-sync", None, False, "Run AI sync", ()),
    Flag("--allow-shrink", None, False, "Allow shrinking during resize", ()),
    Flag("--apply", None, False, "Also run the apply flow", ()),
    Flag("--config", None, True, "Config path", ()),
    Flag("--disable", None, False, "With stop: disable auto-start after stopping", ()),
    Flag("--dry-run", None, False, "Print actions without executing", ()),
    Flag("--duperemove-gc", None, False, "Control btrfs duperemove on /nix/store", ()),
    Flag("--enable", None, False, "With start: enable auto-start before starting", ()),
    Flag("--expiry", None, True, "Master expiry override", ()),
    Flag("--fail-fast", None, False, "Exit immediately on first failure", ()),
    Flag(
        "--force",
        None,
        False,
        "Recreate invalid data disks during setup, and perform pack removals",
        (),
    ),
    Flag("--force-admin", None, False, "Force admin mode", ()),
    Flag("--full", None, False, "Run full checks", ()),
    Flag("--gc", None, False, "Run GC after setup", ()),
    Flag("--gc-data", None, False, "Also GC data/ writable disks during GC", ()),
    Flag("--gc-disabled", None, False, "Also clear disabled VM entries during GC", ()),
    Flag("--generations-keep", None, True, "Master generation-count override", ()),
    Flag(
        "--git-cache-gc",
        None,
        False,
        "Control stale .git cache/state cleanup and git gc --auto",
        (),
    ),
    Flag("--headful", None, False, "Run guest builds with visible GUI", ()),
    Flag("--health-check", None, False, "Run pre-rebuild/pre-build health checks", ()),
    Flag("--help", "-h", False, "Show usage", ()),
    Flag("--hm-expiry", None, True, "Home Manager generation expiry duration", ()),
    Flag("--hm-gc", None, False, "Control home-manager generation expiration", ()),
    Flag("--hm-generations-keep", None, True, "Home Manager generations to keep", ()),
    Flag("--journald-gc", None, False, "Control journald log vacuum", ()),
    Flag("--json", None, False, "Machine-readable JSON output", ()),
    Flag(
        "--list-logs", None, False, "Print known nucleus-logs names, one per line", ()
    ),
    Flag(
        "--list-replicas", None, False, "Print configured replica ids, one per line", ()
    ),
    Flag(
        "--list-services",
        None,
        False,
        "Print host-filtered service instance IDs, one per line",
        (),
    ),
    Flag("--list-steps", None, False, "Print registered step IDs, one per line", ()),
    Flag(
        "--log-compress",
        None,
        True,
        "Compress rotated logs",
        (
            "true",
            "false",
        ),
    ),
    Flag("--log-gc", None, False, "Control log rotation", ()),
    Flag("--log-max-files", None, True, "Number of rotated archives to keep", ()),
    Flag(
        "--log-max-size", None, True, "Log rotation max file size before rotation", ()
    ),
    Flag("--mido-patch-file", None, True, "Override runtime Mido patch file path", ()),
    Flag("--mido-script", None, True, "Override the Mido script path", ()),
    Flag(
        "--min-free-bytes",
        None,
        True,
        "Forward the minimum free-bytes threshold to apply-time health checks",
        (),
    ),
    Flag("--nix-artifacts-gc", None, False, "Control stale result symlink cleanup", ()),
    Flag("--nix-expiry", None, True, "Nix store GC --delete-older-than duration", ()),
    Flag("--nix-gc", None, False, "Control nix-collect-garbage", ()),
    Flag("--no-accept-gsi-license", None, False, "Do not accept the GSI license", ()),
    Flag("--no-ai-sync", None, False, "Skip AI sync", ()),
    Flag("--no-apply", None, False, "Install dependencies only", ()),
    Flag("--no-dry-run", None, False, "Execute actions", ()),
    Flag(
        "--no-duperemove-gc", None, False, "Disable btrfs duperemove on /nix/store", ()
    ),
    Flag("--no-fail-fast", None, False, "Accumulate all failures", ()),
    Flag("--no-gc", None, False, "Do not run GC after setup", ()),
    Flag("--no-gc-data", None, False, "Do not GC data/ writable disks during GC", ()),
    Flag(
        "--no-gc-disabled",
        None,
        False,
        "Do not clear disabled VM entries during GC",
        (),
    ),
    Flag(
        "--no-git-cache-gc",
        None,
        False,
        "Disable stale .git cache/state cleanup and git gc --auto",
        (),
    ),
    Flag("--no-headful", None, False, "Run guest builds headless", ()),
    Flag(
        "--no-health-check", None, False, "Skip pre-rebuild/pre-build health checks", ()
    ),
    Flag("--no-hm-gc", None, False, "Disable home-manager generation expiration", ()),
    Flag("--no-journald-gc", None, False, "Disable journald log vacuum", ()),
    Flag("--no-log-gc", None, False, "Disable log rotation", ()),
    Flag(
        "--no-nix-artifacts-gc", None, False, "Disable stale result symlink cleanup", ()
    ),
    Flag("--no-nix-gc", None, False, "Disable nix-collect-garbage", ()),
    Flag("--no-ollama-gc", None, False, "Disable stale Ollama model removal", ()),
    Flag("--no-replica-sync", None, False, "Skip replica sync", ()),
    Flag("--no-sccache-gc", None, False, "Disable sccache cache clearing", ()),
    Flag("--no-scoop-gc", None, False, "Disable Scoop cache clearing", ()),
    Flag("--no-store-audit", None, False, "Skip store audit", ()),
    Flag(
        "--no-system-gc",
        None,
        False,
        "Disable system profile generation expiration",
        (),
    ),
    Flag("--no-tool-cache-gc", None, False, "Disable bun/cargo/rustc/uv cache gc", ()),
    Flag("--no-verbose", None, False, "Suppress step output streaming", ()),
    Flag(
        "--no-vm-data-gc",
        None,
        False,
        "Do not GC data/ writable disks during VM gc",
        (),
    ),
    Flag("--no-vm-gc", None, False, "Disable stale VM artifact removal", ()),
    Flag("--no-vm-setup", None, False, "Skip VM setup", ()),
    Flag("--no-vm-sync", None, False, "Skip VM sync", ()),
    Flag("--no-wallpaper-gc", None, False, "Disable stale wallpaper gc", ()),
    Flag("--ollama-gc", None, False, "Control stale Ollama model removal", ()),
    Flag("--online", None, False, "Run online checks", ()),
    Flag("--only-steps", None, True, "Run only the specified step IDs", ()),
    Flag("--port", None, True, "Port", ()),
    Flag("--probe", None, False, "Print what device detection sees and exit", ()),
    Flag(
        "--quiet",
        "-q",
        False,
        "Suppress success/progress output across applicable steps",
        (),
    ),
    Flag("--replica-sync", None, False, "Run replica sync", ()),
    Flag("--repo-root", None, True, "Override the repository root path", ()),
    Flag("--sccache-gc", None, False, "Control sccache cache clearing", ()),
    Flag("--scoop-gc", None, False, "Control Scoop cache clearing", ()),
    Flag(
        "--scope",
        None,
        True,
        "Log root to operate on",
        (
            "user",
            "system",
        ),
    ),
    Flag("--scoped", None, False, "Run scoped checks", ()),
    Flag("--store-audit", None, False, "Run store audit", ()),
    Flag("--system", None, False, "Show only system-domain services", ()),
    Flag(
        "--system-gc", None, False, "Control system profile generation expiration", ()
    ),
    Flag(
        "--system-generations-keep",
        None,
        True,
        "System profile generations to keep",
        (),
    ),
    Flag("--target-user", None, True, "Target user", ()),
    Flag("--tool-cache-gc", None, False, "Control bun/cargo/rustc/uv cache gc", ()),
    Flag(
        "--unblock",
        None,
        False,
        "With start/restart: clear blocked state before the action",
        (),
    ),
    Flag("--user", None, False, "Show only user-domain services", ()),
    Flag("--username", None, True, "Username", ()),
    Flag("--verbose", None, True, "Stream step output; optional step ids", ()),
    Flag("--vm-data-gc", None, False, "Also GC data/ writable disks during VM gc", ()),
    Flag(
        "--vm-dir-override",
        None,
        True,
        "Override the default ~/virtual machines path",
        (),
    ),
    Flag("--vm-gc", None, False, "Control stale VM artifact removal", ()),
    Flag("--vm-setup", None, False, "Run VM setup", ()),
    Flag("--vm-sync", None, False, "Run VM sync", ()),
    Flag("--wallpaper-gc", None, False, "Control stale wallpaper gc", ()),
    Flag("--windows-iso", None, True, "Path to the Windows 11 ISO", ()),
    Flag(
        "--windows-iso-retries", None, True, "Retry attempts for network downloads", ()
    ),
    Flag(
        "--windows-iso-source",
        None,
        True,
        "ISO auto-resolution",
        (
            "auto",
            "url",
            "mido",
        ),
    ),
    Flag("--with-check-deps", None, False, "Also install check-only dependencies", ()),
)


"""Every flag the spec names, keyed by its long name without the leading dashes."""
FLAGS: Mapping[str, Flag] = MappingProxyType(
    {flag.long.removeprefix("--"): flag for flag in _FLAGS}
)

"""The commands and the flags each honours, keyed by command name."""
COMMAND_FLAGS: Mapping[str, frozenset[str]] = MappingProxyType(
    {
        "ai": frozenset({"help", "json"}),
        "apply": frozenset(
            {
                "ai-sync",
                "health-check",
                "help",
                "min-free-bytes",
                "no-ai-sync",
                "no-health-check",
                "no-replica-sync",
                "no-store-audit",
                "no-vm-setup",
                "no-vm-sync",
                "replica-sync",
                "store-audit",
                "target-user",
                "username",
                "vm-setup",
                "vm-sync",
            }
        ),
        "bootstrap": frozenset(
            {
                "ai-sync",
                "apply",
                "force-admin",
                "help",
                "no-ai-sync",
                "no-apply",
                "no-replica-sync",
                "replica-sync",
                "target-user",
                "with-check-deps",
            }
        ),
        "check": frozenset(
            {
                "fail-fast",
                "full",
                "help",
                "list-steps",
                "no-fail-fast",
                "no-verbose",
                "online",
                "only-steps",
                "scoped",
                "verbose",
            }
        ),
        "cloud": frozenset({"help", "list-replicas"}),
        "config": frozenset({"help"}),
        "gc": frozenset(
            {
                "dry-run",
                "duperemove-gc",
                "expiry",
                "generations-keep",
                "git-cache-gc",
                "help",
                "hm-expiry",
                "hm-gc",
                "hm-generations-keep",
                "journald-gc",
                "list-logs",
                "log-compress",
                "log-gc",
                "log-max-files",
                "log-max-size",
                "nix-artifacts-gc",
                "nix-expiry",
                "nix-gc",
                "no-dry-run",
                "no-duperemove-gc",
                "no-git-cache-gc",
                "no-hm-gc",
                "no-journald-gc",
                "no-log-gc",
                "no-nix-artifacts-gc",
                "no-nix-gc",
                "no-ollama-gc",
                "no-sccache-gc",
                "no-scoop-gc",
                "no-system-gc",
                "no-tool-cache-gc",
                "no-vm-data-gc",
                "no-vm-gc",
                "no-wallpaper-gc",
                "ollama-gc",
                "sccache-gc",
                "scoop-gc",
                "system-gc",
                "system-generations-keep",
                "tool-cache-gc",
                "vm-data-gc",
                "vm-gc",
                "wallpaper-gc",
            }
        ),
        "logs": frozenset({"help", "list-logs", "scope"}),
        "svc": frozenset(
            {
                "disable",
                "enable",
                "help",
                "json",
                "list-services",
                "system",
                "unblock",
                "user",
                "verbose",
            }
        ),
        "test": frozenset(
            {
                "fail-fast",
                "help",
                "list-steps",
                "no-fail-fast",
                "no-verbose",
                "only-steps",
                "quiet",
                "verbose",
            }
        ),
        "update": frozenset({"help"}),
        "utils": frozenset({"help"}),
        "vm": frozenset(
            {
                "accelerator",
                "accept-gsi-license",
                "allow-shrink",
                "dry-run",
                "force",
                "gc",
                "gc-data",
                "gc-disabled",
                "headful",
                "help",
                "json",
                "mido-patch-file",
                "mido-script",
                "no-accept-gsi-license",
                "no-gc",
                "no-gc-data",
                "no-gc-disabled",
                "no-headful",
                "repo-root",
                "vm-dir-override",
                "windows-iso",
                "windows-iso-retries",
                "windows-iso-source",
            }
        ),
    }
)

"""One-line summaries of the public commands, as ``--help`` prints them."""
COMMAND_SUMMARIES: Mapping[str, str] = MappingProxyType(
    {
        "ai": "Manage AI models and endpoints.",
        "apply": "Apply the nucleus configuration to this host.",
        "bootstrap": "Install Nix and base dependencies on a bare machine.",
        "check": "Run repository validation checks.",
        "cloud": "Manage cloud mounts and replica sync.",
        "config": "Read and write nucleus runtime configuration.",
        "gc": "Clean caches, generations, logs, and stale artifacts.",
        "logs": "Append, rotate, query, and label nucleus logs.",
        "svc": "List and control nucleus services.",
        "test": "Run the repository test suite.",
        "update": "Update flake inputs and managed lock state.",
        "utils": "Run nucleus utility subcommands and harness bridge/guard entry points.",
        "vm": "Provision and manage virtual machines.",
    }
)
