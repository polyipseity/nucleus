"""The ``nucleus gc`` entry point: dispatch, subcommands, and the exit code.

The ordered maintenance pipeline lives in :mod:`nucleus_gc.steps`; this entry
point keeps the subcommands and the exit status that ``nucleus gc`` callers and
the two scheduled GC runs observe.
"""

import os
from collections.abc import Sequence
from dataclasses import replace

from nucleus import Invocation
from nucleus.core import cli as core_cli
from nucleus.core import sudo
from nucleus.core.cli import CommandSpec, OptionValue, Parsed
from nucleus_gc import (
    artifacts,
    caches,
    console,
    context,
    graveyard,
    nixgc,
    options,
    steps,
)
from nucleus_logs import cli as logs_cli
from nucleus_macos import purge_preferences, services_menu

"""Public API of this module."""
__all__ = ("COMMAND_SPEC", "main")

"""The declarative grammar of ``nucleus gc``."""
COMMAND_SPEC: CommandSpec = options.COMMAND_SPEC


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
        try:
            if _needs_sudo_session(parsed):
                session = sudo.SudoSession()
                session.start()
            sudo_prefix = session.prefix if session is not None else sudo.SUDO_PREFIX
            return _dispatch(parsed, arguments, sudo_prefix)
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
    """Return whether this non-root POSIX invocation needs a sudo session.

    A selected command/option path that can escalate starts one SudoSession;
    strict mode inside that session verifies a cached ticket hidden and never
    prompts. Dry runs, remote Windows, root, user-only passes, nonprivileged
    subcommands, and absent system profiles never construct a session.
    """
    if (
        context.is_windows()
        or context.is_root()
        or os.environ.get("NUCLEUS_GC_USER_ONLY") == "true"
    ):
        return False
    match parsed.command:
        case ("nix-store",):
            return context.is_darwin() and _has_system_profile()
        case ():
            flags = options.from_parsed(parsed)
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
    return context.system_profile() is not None


def _dispatch(
    parsed: Parsed,
    arguments: Sequence[str],
    sudo_prefix: Sequence[str],
) -> int:
    """Route the parsed subcommand or run the default pipeline."""
    match parsed.command:
        case ():
            failed = steps.run_steps(
                context.repository_root(),
                options.from_parsed(parsed),
                arguments=arguments,
                sudo_prefix=sudo_prefix,
            )
            return 1 if failed else 0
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
            status = caches.sccache()
            if status:
                return status
            console.done()
            return 0
        case _:
            raise RuntimeError(f"unexpected gc command {' '.join(parsed.command)}")


def _nix_store(sudo_prefix: Sequence[str]) -> int:
    """Prune system profile generations, then collect the store with a bound.

    ``min-free = 0`` keeps Nix from starting its own collection on a full disk,
    which would hold the store lock and stall every other Nix command.
    """
    os.environ["NIX_CONFIG"] = nixgc.collect_garbage_config(
        os.environ.get("NIX_CONFIG")
    )
    expiry = os.environ.get("NUCLEUS_GC_EXPIRY") or "7d"
    store_expiry = os.environ.get("NUCLEUS_GC_NIX_EXPIRY") or expiry
    keep = os.environ.get("NUCLEUS_GC_GENERATIONS_KEEP") or "7"
    system_keep = os.environ.get("NUCLEUS_GC_SYSTEM_GENERATIONS_KEEP") or keep
    profile = context.system_profile()
    if profile is None:
        console.say("no system profile is present, system generation expiry is a no-op")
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
    status = artifacts.nix_build_symlinks(
        root, dry_run=core_cli.flag(parsed, "dry_run")
    )
    if status:
        return status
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
