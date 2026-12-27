"""The ``nucleus vm`` entry point: declarative grammar, validation, and dispatch."""

from nucleus import Invocation
from nucleus.core import cli as core_cli
from nucleus.core.cli import CommandSpec, Option, Parsed, Positional, Subcommand
from nucleus_vm import (
    android,
    android_config,
    build,
    collect,
    console,
    inject,
    lifecycle,
    listing,
    provision,
    resize,
    sync,
    transfer,
)
from nucleus_vm.options import ACTION, Options

"""Public API of this module."""
__all__ = ("COMMAND_SPEC", "main", "parse", "run")

"""The actions the command dispatches on, in declared order."""
_ACTIONS = (
    "setup",
    "sync",
    "build-system",
    "list",
    "status",
    "start",
    "stop",
    "upgrade",
    "reset",
    "android-config",
    "inject",
    "gc",
    "resize",
    "pack",
    "unpack",
)

"""The ``--help`` option: Show help."""
_HELP = Option(
    long="--help",
    short="-h",
    dest="help",
    takes_value=False,
    help="Show help.",
)

"""Options shared by every VM command."""
_GLOBAL_OPTIONS = (
    Option(
        long="--windows-iso",
        short=None,
        dest="windows_iso",
        takes_value=True,
        help="Path to the Windows 11 ISO.",
        metavar="PATH",
        value_type="path",
    ),
    Option(
        long="--windows-iso-source",
        short=None,
        dest="windows_iso_source",
        takes_value=True,
        choices=("auto", "url", "mido"),
        help="ISO auto-resolution.",
        metavar="SOURCE",
        value_type="enum",
    ),
    Option(
        long="--windows-iso-retries",
        short=None,
        dest="windows_iso_retries",
        takes_value=True,
        help="Retry attempts for network downloads.",
        metavar="COUNT",
        value_type="count",
    ),
    Option(
        long="--accelerator",
        short=None,
        dest="accelerator",
        takes_value=True,
        choices=("hvf", "kvm", "tcg", "whpx"),
        help="QEMU accelerator override.",
        metavar="ACCELERATOR",
        value_type="enum",
    ),
    Option(
        long="--vm-dir-override",
        short=None,
        dest="vm_dir_override",
        takes_value=True,
        help="Override the default ~/virtual machines path.",
        metavar="PATH",
        value_type="path",
    ),
    Option(
        long="--mido-patch-file",
        short=None,
        dest="mido_patch_file",
        takes_value=True,
        help="Override runtime Mido patch file path.",
        metavar="PATH",
        value_type="path",
    ),
    Option(
        long="--mido-script",
        short=None,
        dest="mido_script",
        takes_value=True,
        help="Override the Mido script path.",
        metavar="PATH",
        value_type="path",
    ),
    Option(
        long="--repo-root",
        short=None,
        dest="repo_root",
        takes_value=True,
        help="Override the repository root path.",
        metavar="PATH",
        value_type="path",
    ),
    Option(
        long="--json",
        short=None,
        dest="json",
        takes_value=False,
        help="Machine-readable JSON output (list, status).",
    ),
    Option(
        long="--dry-run",
        short=None,
        dest="dry_run",
        takes_value=False,
        help="Print planned actions without executing.",
    ),
    Option(
        long="--gc",
        short=None,
        dest="gc",
        takes_value=False,
        help="Run GC after setup.",
    ),
    Option(
        long="--no-gc",
        short=None,
        dest="gc",
        takes_value=False,
        negates="gc",
        help="Do not run GC after setup.",
    ),
    Option(
        long="--gc-disabled",
        short=None,
        dest="gc_disabled",
        takes_value=False,
        help="Also clear disabled VM entries during GC.",
    ),
    Option(
        long="--no-gc-disabled",
        short=None,
        dest="gc_disabled",
        takes_value=False,
        negates="gc_disabled",
        help="Do not clear disabled VM entries during GC.",
    ),
    Option(
        long="--gc-data",
        short=None,
        dest="gc_data",
        takes_value=False,
        help="Also GC data/ writable disks during GC.",
    ),
    Option(
        long="--no-gc-data",
        short=None,
        dest="gc_data",
        takes_value=False,
        negates="gc_data",
        help="Do not GC data/ writable disks during GC.",
    ),
    Option(
        long="--force",
        short=None,
        dest="force",
        takes_value=False,
        help=("Recreate invalid data disks during setup, and perform pack removals."),
    ),
    Option(
        long="--allow-shrink",
        short=None,
        dest="allow_shrink",
        takes_value=False,
        help="Allow shrinking during resize.",
    ),
    Option(
        long="--accept-gsi-license",
        short=None,
        dest="accept_gsi_license",
        takes_value=False,
        help="Accept the GSI license for Android GSI downloads.",
    ),
    Option(
        long="--no-accept-gsi-license",
        short=None,
        dest="accept_gsi_license",
        takes_value=False,
        negates="accept_gsi_license",
        help="Do not accept the GSI license.",
    ),
    Option(
        long="--headful",
        short=None,
        dest="headful",
        takes_value=False,
        help="Run guest builds with visible GUI.",
    ),
    Option(
        long="--no-headful",
        short=None,
        dest="headful",
        takes_value=False,
        negates="headful",
        help="Run guest builds headless.",
    ),
)

"""Options for Android VM configuration."""
_ANDROID_OPTIONS = (
    Option(
        long="--gapps",
        short=None,
        dest="gapps",
        takes_value=False,
        help="Sideload MindTheGapps in recovery.",
    ),
    Option(
        long="--adb-keys",
        short=None,
        dest="adb_keys",
        takes_value=False,
        help="Install host ~/.android/adbkey.pub into guest adb_keys.",
    ),
    Option(
        long="--magisk",
        short=None,
        dest="magisk",
        takes_value=False,
        help="Install Magisk on booted Lineage.",
    ),
    Option(
        long="--root",
        short=None,
        dest="root",
        takes_value=False,
        help="Enable rooted debugging.",
    ),
    Option(
        long="--fake-wifi",
        short=None,
        dest="fake_wifi",
        takes_value=False,
        help="Create wlan0 via virt_wifi on eth0.",
    ),
    Option(
        long="--fake-wifi-revert",
        short=None,
        dest="fake_wifi_revert",
        takes_value=False,
        help="Remove persisted fake Wi-Fi and restore eth0.",
    ),
)

"""The optional positional VM name."""
_VM_OPTIONAL = (
    Positional(
        name="vm",
        required=False,
        variadic=True,
        value_source="vm-ids",
    ),
)

"""The required positional VM name."""
_VM_REQUIRED = (
    Positional(
        name="vm",
        required=True,
        variadic=False,
        value_source="vm-ids",
        help="VM id.",
    ),
)


def _action(
    name: str,
    summary: str,
    *,
    positionals: tuple[Positional, ...] = (),
    options: tuple[Option, ...] = (),
    hidden: bool = False,
) -> Subcommand:
    """Return one VM subcommand carrying the shared global options."""
    extra = _ANDROID_OPTIONS if name == "android-config" else options
    return Subcommand(
        name=name,
        summary=summary,
        handler=name,
        options=(*extra, *_GLOBAL_OPTIONS),
        positionals=positionals,
        hidden=hidden,
    )


"""The declarative grammar of ``nucleus vm``."""
COMMAND_SPEC = CommandSpec(
    name="vm",
    summary="Provision and manage virtual machines.",
    description="Provision and manage virtual machines.",
    options=(_HELP, *_GLOBAL_OPTIONS),
    subcommands=(
        _action(
            "setup",
            "Full provision: config sync + image build + disk/bundle setup.",
            positionals=_VM_OPTIONAL,
        ),
        _action(
            "sync",
            "Refresh VM config (scripts, UTM plists, virsh define).",
            positionals=_VM_OPTIONAL,
        ),
        _action(
            "build-system",
            "Build/rebuild the type-scoped system image.",
            positionals=(Positional(name="type", required=True, help="VM type."),),
        ),
        _action(
            "list",
            "List all VMs from manifest with runtime status.",
        ),
        _action(
            "status",
            "Show runtime status of specified VMs (all if omitted).",
            positionals=_VM_OPTIONAL,
        ),
        _action("start", "Start a VM.", positionals=_VM_REQUIRED),
        _action("stop", "Stop a VM.", positionals=_VM_REQUIRED),
        _action(
            "upgrade",
            "Re-download+replace OS image (Android only; error for others).",
            positionals=_VM_REQUIRED,
        ),
        _action(
            "reset",
            "Factory-reset VM user state (Android only; error for others).",
            positionals=_VM_REQUIRED,
        ),
        _action(
            "android-config",
            "Android post-provision: GApps sideload, ADB keys, Magisk, fake Wi-Fi.",
            positionals=_VM_REQUIRED,
        ),
        _action(
            "inject",
            "Re-run in-place disk injection for one VM; --force recreates the data disk.",
            positionals=_VM_REQUIRED,
        ),
        _action("gc", "Remove stale VM artifacts."),
        _action(
            "resize",
            "Grow-only resize of the writable disk to an explicit size.",
            positionals=(
                *_VM_REQUIRED,
                Positional(name="size", required=True, help="Explicit size."),
            ),
        ),
        _action(
            "pack",
            "Strip trivially regenerable artifacts so the tree can be copied to another host.",
        ),
        _action(
            "unpack",
            "Regenerate per-platform VM artifacts from descriptors.",
        ),
    ),
)

"""The error message for a missing VM action."""
_MISSING_ACTION = (
    "missing action (setup, sync, build-system, list, status, start, stop, "
    "upgrade, reset, android-config, inject, gc, resize, pack, unpack)"
)


def main(invocation: Invocation) -> int:
    """Run ``nucleus vm`` and return its exit code."""
    try:
        try:
            parsed = core_cli.parse_invocation(COMMAND_SPEC, invocation)
            if parsed.help:
                return core_cli.write_help(COMMAND_SPEC, parsed.command)
            return run(_from_parsed(parsed))
        except core_cli.UsageError as error:
            return core_cli.fail_usage(COMMAND_SPEC, error)
    except console.VmError as error:
        if not error.reported:
            console.error_line(str(error))
        return error.code


def parse(invocation: Invocation) -> Options:
    """Return the option set the invocation names through the shared parser."""
    parsed = core_cli.parse_invocation(COMMAND_SPEC, invocation)
    if parsed.help:
        return Options(action=ACTION)
    return _from_parsed(parsed)


def run(options: Options) -> int:
    """Dispatch ``options`` to its subcommand and return that exit code."""
    if options.action == ACTION:
        return core_cli.write_help(COMMAND_SPEC)
    match options.action:
        case "list":
            return listing.list_vms(options)
        case "status":
            return listing.status(options)
        case "start":
            return lifecycle.start(options)
        case "stop":
            return lifecycle.stop(options)
        case "resize":
            return resize.run(options)
        case "gc":
            return collect.run(options)
        case "pack":
            return transfer.pack(options)
        case "unpack":
            return transfer.unpack(options)
        case "sync":
            return sync.run(options)
        case "setup":
            return provision.setup(options)
        case "build-system":
            return build.run(options)
        case "inject":
            return inject.run(options)
        case "upgrade":
            return android.upgrade(options)
        case "reset":
            return android.reset(options)
        case "android-config":
            return android_config.run(options)
        case other:
            # WHY: ``COMMAND_SPEC`` and this match must stay one set; reaching
            # the default means the parser accepted an action dispatch cannot run.
            raise console.VmError(f"unsupported action '{other}'")


def _positionals(parsed: Parsed, name: str) -> tuple[str, ...]:
    """Return one positional field as a tuple in either scalar or variadic shape."""
    raw = parsed.values.get(name)
    if raw is None:
        return ()
    if isinstance(raw, tuple):
        return raw
    if isinstance(raw, str):
        return (raw,)
    raise TypeError(f"positional '{name}' is not a string")


def _optional(parsed: Parsed, dest: str, default: str) -> str:
    """Return a scalar option value or its declared default when absent."""
    return core_cli.value(parsed, dest) if dest in parsed.values else default


def _from_parsed(parsed: Parsed) -> Options:
    """Translate a parsed VM invocation into the option record."""
    if not parsed.command:
        raise core_cli.UsageError(
            _MISSING_ACTION,
            core_cli.render_usage(COMMAND_SPEC),
        )
    action = parsed.command[0]
    arguments: list[str] = []
    if action in ("setup", "sync", "status"):
        arguments.extend(_positionals(parsed, "vm"))
    elif action == "build-system":
        arguments.extend(_positionals(parsed, "type"))
    elif action in (
        "start",
        "stop",
        "upgrade",
        "reset",
        "android-config",
        "inject",
        "resize",
    ):
        arguments.extend(_positionals(parsed, "vm"))
        if action == "resize":
            arguments.extend(_positionals(parsed, "size"))
    android_steps: tuple[str, ...] = ()
    if action == "android-config":
        android_steps = tuple(
            step
            for flag, step in android_config.STEPS
            if core_cli.flag(parsed, flag.removeprefix("--").replace("-", "_"))
        )
    retries = _optional(parsed, "windows_iso_retries", "0")
    if not retries.isascii() or not retries.isdigit():
        raise core_cli.UsageError(
            f"invalid --windows-iso-retries value: {retries}; "
            "expected a non-negative integer",
            core_cli.render_usage(COMMAND_SPEC, command=parsed.command),
        )
    headful = core_cli.flag(parsed, "headful")
    return Options(
        action=action,
        arguments=tuple(arguments),
        android_steps=android_steps,
        dry_run=core_cli.flag(parsed, "dry_run"),
        accept_gsi_license=core_cli.flag(parsed, "accept_gsi_license"),
        windows_iso=_optional(parsed, "windows_iso", ""),
        windows_iso_source=_optional(parsed, "windows_iso_source", "auto"),
        windows_iso_retries=int(retries),
        headless=not headful,
        accelerator=_optional(parsed, "accelerator", ""),
        gc=core_cli.flag(parsed, "gc"),
        gc_disabled=core_cli.flag(parsed, "gc_disabled"),
        gc_data=core_cli.flag(parsed, "gc_data"),
        force=core_cli.flag(parsed, "force"),
        allow_shrink=core_cli.flag(parsed, "allow_shrink"),
        vm_dir_override=_optional(parsed, "vm_dir_override", ""),
        mido_patch_file=_optional(parsed, "mido_patch_file", ""),
        mido_script=_optional(parsed, "mido_script", ""),
        json=core_cli.flag(parsed, "json"),
        repo_root=_optional(parsed, "repo_root", ""),
    )
