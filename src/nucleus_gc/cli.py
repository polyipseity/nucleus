"""The ``nucleus gc`` entry point: dispatch, the step pipeline, and the exit code.

Each step lives in its own module; this entry point keeps the ordering, the
failure summary, and the exit status that ``nucleus gc`` callers and the two
scheduled GC runs observe.
"""

import os
import shutil
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from nucleus import Invocation
from nucleus.core import cli as core_cli
from nucleus.core import stream, sudo
from nucleus.core.cli import CommandSpec, OptionValue, Parsed
from nucleus.core.command import command_argv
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
    wallpapers,
)
from nucleus_gc.options import Options, Schedule
from nucleus_logs import cli as logs_cli
from nucleus_macos import purge_preferences, services_menu

"""Public API of this module."""
__all__ = ("COMMAND_SPEC", "main")

"""The declarative grammar of ``nucleus gc``."""
COMMAND_SPEC: CommandSpec = options.COMMAND_SPEC

"""The system profile a NixOS host exposes, in checked order."""
_SYSTEM_PROFILES = (
    Path("/nix/var/nix/profiles/system"),
    Path("/run/current-system"),
)


def main(invocation: Invocation) -> int:
    """Run ``nucleus gc`` and return its exit code, never raising for a caller mistake."""
    try:
        try:
            parsed = core_cli.parse_invocation(COMMAND_SPEC, invocation)
            if parsed.help:
                return core_cli.write_help(COMMAND_SPEC, parsed.command)
            context.export_environment()
            if core_cli.flag(parsed, "list_logs") and parsed.command == ():
                list_values: dict[str, OptionValue] = {"list_logs": True}
                if "scope" in parsed.values:
                    list_values["scope"] = core_cli.value(parsed, "scope")
                return logs_cli.run(Parsed(command=(), values=list_values))
            if (
                parsed.command == ()
                and "scope" in parsed.values
                and not core_cli.flag(parsed, "list_logs")
            ):
                raise core_cli.UsageError(
                    "--scope is only valid with --list-logs",
                    core_cli.render_usage(COMMAND_SPEC, command=parsed.command),
                )
        except core_cli.UsageError as error:
            return core_cli.fail_usage(COMMAND_SPEC, error)
        arguments = core_cli.replay_arguments(COMMAND_SPEC, invocation)
        session: sudo.SudoSession | None = None
        privilege = context.DEFAULT_PRIVILEGE
        try:
            if _needs_sudo_session(parsed):
                session = sudo.SudoSession(interactive=True)
                session.start()
                privilege = context.Privilege(sudo_prefix=session.prefix)
            return _dispatch(parsed, arguments, privilege.sudo_prefix)
        finally:
            if session is not None:
                session.stop()
    except sudo.SudoAuthError as error:
        console.error_line(str(error))
        return 1
    except OSError as error:
        console.error_line(str(error))
        return 1
    except console.GcError as error:
        if not error.reported:
            console.error_line(str(error))
        return error.code


def _needs_sudo_session(parsed: Parsed) -> bool:
    """Return whether this interactive invocation actually needs a sudo session.

    Only an interactive, non-root caller on POSIX with a sudo binary starts a
    prompt, and only for a selected command/option path that can escalate. Dry
    runs, remote Windows, nonprivileged subcommands, and absent system profiles
    never prompt.
    """
    if context.is_windows():
        return False
    if not (sudo.is_interactive() and not context.is_root()):
        return False
    if shutil.which("sudo") is None:
        return False
    match parsed.command:
        case ("nix-store",):
            return context.is_darwin() and _has_system_profile()
        case ():
            flags = options.from_parsed(parsed)
            if os.environ.get("NUCLEUS_GC_USER_ONLY") == "true":
                flags = replace(
                    flags,
                    system_gc=False,
                    hm_gc=False,
                    nix_artifacts_gc=False,
                    nix_gc=False,
                    duperemove_gc=False,
                    journald_gc=False,
                )
            if flags.dry_run:
                return False
            if context.is_darwin() and flags.system_gc and _has_system_profile():
                return True
            if not flags.log_gc:
                return False
            root = context.repository_root()
            registry = root / "src" / "nucleus_svc" / "services.json"
            if not registry.is_file():
                return False
            user_dir = context.log_dir(root)
            system_dir = context.system_log_dir(root)
            return (
                bool(system_dir)
                and system_dir != user_dir
                and not os.access(system_dir, os.W_OK)
            )
        case _:
            return False


def _has_system_profile() -> bool:
    """Return whether one of the host's system profile paths exists."""
    return any(candidate.exists() for candidate in _SYSTEM_PROFILES)


def _dispatch(
    parsed: Parsed,
    arguments: Sequence[str],
    sudo_prefix: Sequence[str] = context.SUDO_PREFIX,
) -> int:
    """Route the parsed subcommand or run the default pipeline."""
    match parsed.command:
        case ():
            return _pipeline(options.from_parsed(parsed), arguments, sudo_prefix)
        case ("cleanup-nix",):
            return _cleanup_nix(parsed)
        case ("ds-store",):
            caches.ds_store()
            console.done()
            return 0
        case ("graveyard",):
            graveyard.report()
            return 0
        case command if command[:1] == ("logs",):
            target = ("gc",) if len(command) == 1 else command[1:]
            return logs_cli.run(replace(parsed, command=target))
        case ("nix-store",):
            return _nix_store(sudo_prefix)
        case ("preferences",):
            domains = (
                core_cli.value(parsed, "domains") if "domains" in parsed.values else ""
            )
            return _preferences(domains)
        case ("sccache",):
            caches.sccache()
            console.done()
            return 0
        case _:
            raise RuntimeError(f"unexpected gc command {' '.join(parsed.command)}")


def _nix_store(sudo_prefix: Sequence[str] = context.SUDO_PREFIX) -> int:
    """Prune system profile generations, then collect the store with a bound.

    ``min-free = 0`` keeps Nix from starting its own collection on a full disk,
    which would hold the store lock and stall every other Nix command.
    """
    os.environ.setdefault("NIX_CONFIG", context.merge_nix_config())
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
        expired_prefix = (
            sudo_prefix if context.is_darwin() and not context.is_root() else ()
        )
        status = nixgc.expire_generations(
            profile,
            system_keep,
            expiry,
            dry_run=False,
            sudo_prefix=expired_prefix,
        )
        if status:
            return status
    return nixgc.collect_garbage(store_expiry)


def _cleanup_nix(parsed: Parsed) -> int:
    """Remove stale Nix build result symlinks, honouring ``--dry-run``."""
    root = context.repository_root()
    artifacts.nix_build_symlinks(root, dry_run=core_cli.flag(parsed, "dry_run"))
    console.done()
    return 0


def _preferences(domains_argument: str) -> int:
    """Purge stale managed preference domains through the macOS-only helper."""
    if not context.is_darwin():
        console.error("preferences subcommand is macOS-only")
    domains = os.environ.get("MANAGED_PREF_DOMAINS") or domains_argument
    if not domains:
        console.error("MANAGED_PREF_DOMAINS is required and no argument supplied one")
    os.environ["MANAGED_PREF_DOMAINS"] = domains
    os.environ["NIX_STORE_BIN"] = os.environ.get("NIX_STORE_BIN") or "nix"

    status = purge_preferences.run(())
    services_menu.refresh()
    return status


def _pipeline(
    flags: Options,
    arguments: Sequence[str],
    sudo_prefix: Sequence[str] = context.SUDO_PREFIX,
) -> int:
    """Run the ordered GC steps and report the steps that failed.

    ``arguments`` are the flags as typed, forwarded unchanged to the user pass
    a root scheduler dispatches.
    """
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
        status = _expire_system(
            schedule, dry_run=flags.dry_run, sudo_prefix=sudo_prefix
        )
        if status:
            return status
    if flags.hm_gc:
        status = _expire_home_manager(
            schedule,
            dry_run=flags.dry_run,
            root_scheduler=root_scheduler,
            sudo_prefix=sudo_prefix,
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
        status = nixgc.duperemove(dry_run=flags.dry_run)
        if status:
            console.warn(f"duperemove exited {status}")
            failures.append("duperemove")
    skip_user = root_scheduler
    if root_scheduler:
        status = _dispatch_user(root, arguments, sudo_prefix)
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
            status = logs.rotate_and_expire(root, flags, sudo_prefix=sudo_prefix)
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


def _expire_system(
    schedule: Schedule,
    *,
    dry_run: bool,
    sudo_prefix: Sequence[str] = context.SUDO_PREFIX,
) -> int:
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
        sudo_prefix=(
            sudo_prefix if context.is_darwin() and not context.is_root() else ()
        ),
    )


def _expire_home_manager(
    schedule: Schedule,
    *,
    dry_run: bool,
    root_scheduler: bool,
    sudo_prefix: Sequence[str] = context.SUDO_PREFIX,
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
    # WHY this status ends the run: a failing nix-env stops the pipeline.
    return nixgc.expire_generations(
        profile,
        schedule.hm_generations_keep,
        schedule.hm_expiry,
        dry_run=dry_run,
        # WHY only the root scheduler target escalates: the invoking user's own
        # Home Manager profile is user-owned and must run bare nix-env.
        sudo_prefix=sudo_prefix if target is not None else (),
        as_user=target,
    )


def _hm_profile(home: Path, username: str) -> Path | None:
    """Return the Home Manager profile the checkout can reach, if any."""
    candidates = (
        home / ".local" / "state" / "nix" / "profiles" / "home-manager",
        Path("/nix/var/nix/profiles/per-user") / username / "home-manager",
    )
    return next((candidate for candidate in candidates if candidate.exists()), None)


def _dispatch_user(
    root: Path,
    arguments: Sequence[str],
    sudo_prefix: Sequence[str] = context.SUDO_PREFIX,
) -> int:
    """Run the user-scope pass as the recorded user after the root-only steps."""
    username = os.environ["NUCLEUS_USERNAME"]
    return stream.run(
        (
            *sudo_prefix,
            "-u",
            username,
            "-H",
            "env",
            "NUCLEUS_GC_USER_ONLY=true",
            f"NUCLEUS_REPO_ROOT={root}",
            f"REPO_ROOT={root}",
            f"NIX_CONFIG={os.environ.get('NIX_CONFIG', '')}",
            *command_argv(root / "src", "gc", *arguments),
        ),
        display=stream.Display.LIVE,
        label="gc",
        check=False,
    ).returncode
