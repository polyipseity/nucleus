"""The ``nucleus gc`` entry point: dispatch, the step pipeline, and the exit code.

The shell entry point owned all of this. Each step lives in its own module now,
and this one keeps the ordering, the failure summary, and the exit status that
``nucleus-gc`` callers and the two scheduled GC runs observe.
"""

import os
import sys
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from nucleus import Invocation
from nucleus_bootstrap.posix import merge_nix_config
from nucleus_gc import (
    artifacts,
    caches,
    console,
    context,
    gitcache,
    graveyard,
    logs,
    nixgc,
    options,
    runner,
    wallpapers,
)
from nucleus_gc.options import Options, Schedule
from nucleus_macos import purge_preferences, services_menu

"""Public API of this module."""
__all__ = ("main",)

"""The usage text, byte-identical to the text the shell entry point printed."""
_USAGE = """usage: gc.sh [options] | --list-logs [--scope <user|system>]
  -h|--help                           Show usage.
  --list-logs                         Print known nucleus-logs names, one per line.
  --tool-cache-gc|--no-tool-cache-gc  Control bun/cargo/rustc/uv cache gc (default: --tool-cache-gc).
  --git-cache-gc|--no-git-cache-gc  Control stale .git cache/state cleanup and git gc --auto (default: --git-cache-gc).
  --hm-gc|--no-hm-gc                        Control home-manager generation expiration (default: --hm-gc).
  --system-gc|--no-system-gc                Control system profile generation expiration (default: --system-gc).
  --nix-artifacts-gc|--no-nix-artifacts-gc  Control stale result symlink cleanup (default: --nix-artifacts-gc).
  --nix-gc|--no-nix-gc                      Control nix-collect-garbage (default: --nix-gc).
  --duperemove-gc|--no-duperemove-gc        Control btrfs duperemove on /nix/store (default: --duperemove-gc; root weekly GC only).
  --ollama-gc|--no-ollama-gc          Control stale Ollama model removal (default: --ollama-gc).
  --sccache-gc|--no-sccache-gc        Control sccache cache clearing (default: --sccache-gc).
  --wallpaper-gc|--no-wallpaper-gc    Control stale wallpaper gc (default: --wallpaper-gc).
  --vm-gc|--no-vm-gc                  Control stale VM artifact removal (default: --vm-gc).
  --vm-data-gc|--no-vm-data-gc        Also GC data/ writable disks during VM gc (default: --no-vm-data-gc).
  --log-gc|--no-log-gc                Control log rotation (default: --log-gc).
  cleanup-nix [--dry-run]             Remove stale Nix build result symlinks.
  ds-store                            Remove every .DS_Store file under ~/dev.
  nix-store                           Prune system generations, then collect the Nix store.
  graveyard                           Report the rip2 graveyard path, entry count, total bytes, and oldest entry; deletes nothing.
  logs [<subcommand>] [options]       Rotate and expire managed logs via nucleus-logs; defaults to 'gc'.
  --compress <true|false>             logs: compress rotated archives (forwarded).
  --harness <name>                    logs: filter show by harness (forwarded).
  --json                              logs: emit JSON where supported (forwarded).
  --kind <kind>                       logs: filter show by kind (forwarded).
  sccache                             Stop the compiler cache server and clear its directory.
  --lines <count>                     logs: tail line count (forwarded).
  --log <name>                        logs: label/stats log name (forwarded).
  --max-files <count>                 logs: rotated archives to keep (forwarded).
  --max-size <bytes>                  logs: rotation threshold (forwarded).
  --note <text>                       logs: label note (forwarded).
  --scope <user|system>               logs: log root scope (forwarded).
  --since <iso>                       logs: filter show since timestamp (forwarded).
  --journald-gc|--no-journald-gc        Control journald log vacuum (default: --journald-gc).
  --scoop-gc|--no-scoop-gc            Control Scoop cache clearing (default: --scoop-gc; ignored on POSIX, Scoop is Windows-only).
  --log-max-size <bytes>              Log rotation max file size before rotation (default: 10000000).
  --log-max-files <count>             Number of rotated archives to keep (default: 4).
  --log-compress <true|false>         Compress rotated logs (default: true).
  --expiry <duration>                       Master expiry override (e.g. "14d"). Per-tool flags win (default: "7d").
  --generations-keep <count>                Master generation-count override (default: 7). Per-scope flags win.
  --hm-expiry <duration>                    Home Manager generation expiry duration in nix format (e.g. "7d").
  --hm-generations-keep <count>             Home Manager generations to keep (intersection with --hm-expiry).
  --nix-expiry <duration>                   Nix store GC --delete-older-than duration (e.g. "7d", "30d").
  --system-generations-keep <count>         System profile generations to keep (intersection with expiry).
  --dry-run|--no-dry-run                    Print actions without executing (default: --no-dry-run).
"""

"""The system profile a NixOS host exposes, in the order the shell checked them."""
_SYSTEM_PROFILES = (
    Path("/nix/var/nix/profiles/system"),
    Path("/run/current-system"),
)

"""The subcommand words the shell dispatched before parsing any flag."""
_SUBCOMMANDS = frozenset(
    {
        "cleanup-nix",
        "ds-store",
        "graveyard",
        "logs",
        "nix-store",
        "preferences",
        "sccache",
    }
)


def main(invocation: Invocation) -> int:
    """Run ``nucleus gc`` and return its exit code, never raising for a caller mistake."""
    try:
        context.export_environment()
        return _dispatch(invocation.args)
    except console.GcError as error:
        if not error.reported:
            console.error_line(str(error))
        return error.code


def _dispatch(arguments: Sequence[str]) -> int:
    """Route the leading subcommand word, or run the default pipeline."""
    action = arguments[0] if arguments else ""
    rest = arguments[1:]
    match action:
        case "--list-logs":
            return _delegate_logs(("--list-logs", *rest))
        case "graveyard":
            graveyard.report()
            return 0
        case "logs":
            if not rest or rest[0].startswith("-"):
                return _delegate_logs(("gc", *rest))
            return _delegate_logs(rest)
        case "cleanup-nix":
            return _cleanup_nix(rest)
        case "ds-store":
            caches.ds_store()
            console.done()
            return 0
        case "nix-store":
            return _nix_store()
        case "sccache":
            caches.sccache()
            console.done()
            return 0
        case "preferences":
            return _preferences(rest)
        case _:
            return _pipeline(options.parse(arguments), arguments)


def _delegate_logs(arguments: Sequence[str]) -> int:
    """Hand ``arguments`` to the logs command and return its status."""
    root = context.repository_root()
    entry = os.environ.get("NUCLEUS_LOGS_BIN") or str(root / "scripts" / "logs.sh")
    return runner.forward((entry, *arguments))


def _nix_store() -> int:
    """Prune system profile generations, then collect the store with a bound.

    ``min-free = 0`` keeps Nix from starting its own collection on a full disk,
    which would hold the store lock and stall every other Nix command.
    """
    os.environ.setdefault("NIX_CONFIG", merge_nix_config())
    expiry = os.environ.get("NUCLEUS_GC_EXPIRY") or "7d"
    store_expiry = os.environ.get("NUCLEUS_GC_NIX_EXPIRY") or expiry
    keep = os.environ.get("NUCLEUS_GC_GENERATIONS_KEEP") or "7"
    system_keep = os.environ.get("NUCLEUS_GC_SYSTEM_GENERATIONS_KEEP") or keep
    profile = next(
        (candidate for candidate in _SYSTEM_PROFILES if candidate.exists()), None
    )
    if profile is None:
        console.say("no system profile found; skipping system generation expiry")
    else:
        status = nixgc.expire_generations(
            profile, system_keep, expiry, dry_run=False
        )
        if status:
            return status
    return nixgc.collect_garbage(store_expiry)


def _cleanup_nix(arguments: Sequence[str]) -> int:
    """Remove stale Nix build result symlinks, honouring ``--dry-run``."""
    dry_run = False
    for token in arguments:
        match token:
            case "-h" | "--help":
                sys.stdout.write(_USAGE)
                return 0
            case "--dry-run":
                dry_run = True
            case _:
                console.error(f"unsupported argument '{token}'")
    root = context.repository_root()
    artifacts.nix_build_symlinks(root, dry_run=dry_run)
    console.done()
    return 0


def _preferences(arguments: Sequence[str]) -> int:
    """Purge stale managed preference domains through the macOS-only helper."""
    if not context.is_darwin():
        console.error("preferences subcommand is macOS-only")
    domains = os.environ.get("MANAGED_PREF_DOMAINS") or (
        arguments[0] if arguments else ""
    )
    if not domains:
        console.error("MANAGED_PREF_DOMAINS is required and no argument supplied one")
    os.environ["MANAGED_PREF_DOMAINS"] = domains
    os.environ["NIX_STORE_BIN"] = os.environ.get("NIX_STORE_BIN") or "nix"

    status = purge_preferences.run(())
    services_menu.refresh()
    return status


def _pipeline(flags: Options, arguments: Sequence[str]) -> int:
    """Run the ordered GC steps and report the steps that failed.

    ``arguments`` are the flags as typed, forwarded unchanged to the user pass
    a root scheduler dispatches.
    """
    if flags.help:
        sys.stdout.write(_USAGE)
        return 0
    root = context.repository_root()
    schedule = options.schedule(flags)
    user_only = os.environ.get("NUCLEUS_GC_USER_ONLY") == "true"
    if user_only:
        flags = replace(
            flags,
            system_gc=False,
            hm_gc=False,
            nix_artifacts_gc=False,
            nix_gc=False,
            duperemove_gc=False,
            journald_gc=False,
        )
    root_scheduler = (
        not user_only and context.is_root() and bool(os.environ.get("NUCLEUS_USERNAME"))
    )
    failures: list[str] = []
    if flags.system_gc:
        status = _expire_system(schedule, dry_run=flags.dry_run)
        if status:
            return status
    if flags.hm_gc:
        status = _expire_home_manager(
            schedule, dry_run=flags.dry_run, root_scheduler=root_scheduler
        )
        if status:
            return status
    if flags.nix_artifacts_gc:
        if flags.dry_run:
            console.dry_run("would remove stale Nix build result symlinks")
        else:
            artifacts.nix_build_symlinks(root, dry_run=False)
    if flags.nix_gc:
        if flags.dry_run:
            console.dry_run(
                f"would run nix-collect-garbage --delete-older-than {schedule.nix_expiry}"
            )
        else:
            status = nixgc.collect_garbage(schedule.nix_expiry)
            if status:
                console.warn(
                    f"nix-collect-garbage exited {status} (expiry={schedule.nix_expiry})"
                )
                failures.append(f"nix-collect-garbage (expiry={schedule.nix_expiry})")
    if root_scheduler and flags.duperemove_gc:
        status = nixgc.duperemove(root, dry_run=flags.dry_run)
        if status:
            console.warn(f"duperemove-store exited {status}")
            failures.append("duperemove-store")
    skip_user = root_scheduler
    if root_scheduler:
        status = _dispatch_user(root, arguments)
        if status:
            return status
    if not skip_user and flags.wallpaper_gc:
        if flags.dry_run:
            console.dry_run("would remove stale wallpapers")
        else:
            wallpapers.stale(root)
    if not skip_user and flags.tool_cache_gc:
        if flags.dry_run:
            console.dry_run("would clear tool caches")
        else:
            caches.tool_caches()
    if not skip_user and flags.git_cache_gc:
        if flags.dry_run:
            console.dry_run("would remove stale .git cache/state files in ~/dev")
        else:
            gitcache.sweep(Path.home(), dry_run=False)
    if not skip_user and flags.ollama_gc:
        if flags.dry_run:
            console.dry_run("would gc stale Ollama models")
        else:
            status = caches.ollama(root)
            if status:
                return status
    if not skip_user and flags.sccache_gc:
        if flags.dry_run:
            console.dry_run("would clear sccache cache")
        else:
            caches.sccache()
    if not skip_user and flags.vm_gc:
        status = artifacts.vm_artifacts(
            root, dry_run=flags.dry_run, data=flags.vm_data_gc
        )
        if status:
            console.warn(f"vm-artifacts exited {status}")
            failures.append("vm-artifacts")
    if not skip_user and flags.log_gc:
        if flags.dry_run:
            console.dry_run("would rotate managed logs")
        else:
            status = logs.rotate_and_expire(root, flags)
            if status:
                console.warn(f"logs exited {status}")
                failures.append("logs")
    if flags.journald_gc:
        if flags.dry_run:
            console.dry_run(
                f"would vacuum journald logs older than {schedule.system_expiry}"
            )
        else:
            caches.journald(schedule.system_expiry)
    if not skip_user and flags.scoop_gc:
        if context.is_windows():
            if flags.dry_run:
                console.dry_run("would run 'scoop cleanup *'")
            else:
                status = caches.scoop()
                if status:
                    console.warn(f"scoop cleanup exited with code {status}")
        elif not flags.dry_run:
            # WHY: a flag set shared across hosts should learn it did nothing here.
            console.say("scoop unavailable; skipping scoop gc")
    if failures:
        console.die(f"failed steps: {', '.join(failures)}")
    console.done()
    return 0


def _expire_system(schedule: Schedule, *, dry_run: bool) -> int:
    """Expire system generations, escalating through sudo on macOS."""
    profile = next(
        (candidate for candidate in _SYSTEM_PROFILES if candidate.exists()), None
    )
    if profile is None:
        console.say("no system profile found; skipping system generation expiry")
        return 0
    return nixgc.expire_generations(
        profile,
        schedule.system_generations_keep,
        schedule.system_expiry,
        dry_run=dry_run,
        sudo=context.is_darwin() and not context.is_root(),
    )


def _expire_home_manager(
    schedule: Schedule, *, dry_run: bool, root_scheduler: bool
) -> int:
    """Expire Home Manager generations, as the invoking user unless root schedules."""
    target = os.environ.get("NUCLEUS_USERNAME") if root_scheduler else None
    if target is None:
        home = Path.home()
        username = context.login_name()
    else:
        home = context.target_home(target)
        username = target
    profile = _hm_profile(home, username)
    if profile is None:
        console.say("no Home Manager profile found; skipping HM generation expiry")
        return 0
    # WHY this status ends the run: the shell called the expiry body unguarded
    # under ``set -e``, so a failing nix-env stopped it there too.
    return nixgc.expire_generations(
        profile,
        schedule.hm_generations_keep,
        schedule.hm_expiry,
        dry_run=dry_run,
        as_user=target,
    )


def _hm_profile(home: Path, username: str) -> Path | None:
    """Return the Home Manager profile the checkout can reach, if any."""
    candidates = (
        home / ".local" / "state" / "nix" / "profiles" / "home-manager",
        Path("/nix/var/nix/profiles/per-user") / username / "home-manager",
    )
    return next((candidate for candidate in candidates if candidate.exists()), None)


def _dispatch_user(root: Path, arguments: Sequence[str]) -> int:
    """Run the user-scope pass as the recorded user after the root-only steps."""
    username = os.environ["NUCLEUS_USERNAME"]
    return runner.forward(
        (
            "sudo",
            "-u",
            username,
            "-H",
            "env",
            "NUCLEUS_GC_USER_ONLY=true",
            f"NUCLEUS_REPO_ROOT={root}",
            f"REPO_ROOT={root}",
            f"NIX_CONFIG={os.environ.get('NIX_CONFIG', '')}",
            str(root / "scripts" / "gc.sh"),
            *arguments,
        )
    )
