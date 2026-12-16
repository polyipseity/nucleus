"""The ``nucleus vm`` entry point: the two-pass option parse and the dispatch.

The shell parsed the line twice: every leading global flag was consumed until an
action appeared, and the flags after that action were folded into the same
option set so flag order did not matter. An unknown flag after the action only
warned, because the subcommand's own flags pass through this loop. Both passes
survive here, and so does the order of the validation before dispatch.
"""

from collections.abc import Mapping
from types import MappingProxyType

from nucleus import Invocation
from nucleus_vm import (
    android,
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
    usage,
)
from nucleus_vm.options import ACTION, Options

"""Public API of this module."""
__all__ = ("main", "parse", "run")

"""The actions the shell dispatched on, in its dispatch order."""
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

"""The flags that turn one field on or off, keyed by the table's flag key."""
_BOOL_FLAGS: Mapping[str, tuple[str, bool]] = MappingProxyType(
    {
        "accept-gsi-license": ("accept_gsi_license", True),
        "allow-shrink": ("allow_shrink", True),
        "dry-run": ("dry_run", True),
        "force": ("force", True),
        "gc": ("gc", True),
        "gc-data": ("gc_data", True),
        "gc-disabled": ("gc_disabled", True),
        "headful": ("headless", False),
        "json": ("json", True),
        "no-accept-gsi-license": ("accept_gsi_license", False),
        "no-gc": ("gc", False),
        "no-gc-data": ("gc_data", False),
        "no-gc-disabled": ("gc_disabled", False),
        "no-headful": ("headless", True),
    }
)

"""The flags that consume the next token, keyed by the table's flag key."""
_VALUE_FLAGS: Mapping[str, str] = MappingProxyType(
    {
        "accelerator": "accelerator",
        "mido-patch-file": "mido_patch_file",
        "mido-script": "mido_script",
        "repo-root": "repo_root",
        "vm-dir-override": "vm_dir_override",
        "windows-iso": "windows_iso",
        "windows-iso-retries": "windows_iso_retries",
        "windows-iso-source": "windows_iso_source",
    }
)

"""The flags ``android-config`` accepts after the VM name."""
_ANDROID_FLAGS = frozenset(
    {
        "--adb-keys",
        "--fake-wifi",
        "--fake-wifi-revert",
        "--gapps",
        "--help",
        "--magisk",
        "--root",
        "-h",
    }
)


def main(invocation: Invocation) -> int:
    """Run ``nucleus vm`` and return its exit code."""
    try:
        return run(parse(invocation))
    except console.VmError as error:
        if not error.reported:
            console.error_line(str(error))
        return error.code


def parse(invocation: Invocation) -> Options:
    """Return the option set the command line names, or print the usage and exit.

    Raises:
        VmError: On an unsupported argument, an absent action, an invalid
            ``--windows-iso-source``, or a non-numeric ``--windows-iso-retries``.
    """
    fields = _defaults()
    _apply_invocation(fields, invocation)
    tokens = invocation.args
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in ("-h", "--help"):
            return Options(action=ACTION)
        if token in _ACTIONS:
            fields["action"] = token
            index += 1
            break
        index = _consume_global(fields, tokens, index)
    arguments = tokens[index:]
    return _finish(fields, _filter_arguments(fields, arguments))


def run(options: Options) -> int:
    """Dispatch ``options`` to its subcommand and return that exit code."""
    if options.action == ACTION:
        usage.write()
        return 0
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
            return android.configure(options)
        case other:
            # WHY: `_ACTIONS` and this match must stay one set; reaching the
            # default means the parse accepted an action the dispatch cannot run.
            raise console.VmError(f"unsupported action '{other}'")


def _defaults() -> dict[str, bool | str]:
    """Return the parser's initial table from the ``Options`` defaults.

    Two values keep their parser shape for ``_finish`` to convert: an empty
    ``action`` is a missing action rather than ``ACTION``, and the retry count
    stays text until ``_finish`` validates and converts it.
    """
    options = Options()
    return {
        "action": "",
        "dry_run": options.dry_run,
        "accept_gsi_license": options.accept_gsi_license,
        "windows_iso": options.windows_iso,
        "windows_iso_source": options.windows_iso_source,
        "windows_iso_retries": str(options.windows_iso_retries),
        "headless": options.headless,
        "accelerator": options.accelerator,
        "gc": options.gc,
        "gc_disabled": options.gc_disabled,
        "gc_data": options.gc_data,
        "force": options.force,
        "allow_shrink": options.allow_shrink,
        "vm_dir_override": options.vm_dir_override,
        "mido_patch_file": options.mido_patch_file,
        "mido_script": options.mido_script,
        "json": options.json,
        "repo_root": options.repo_root,
    }


def _apply_invocation(fields: dict[str, bool | str], invocation: Invocation) -> None:
    """Fold the flags the dispatcher read before the command name into the set.

    ``nucleus --json vm list`` reaches this command with ``json`` already parsed,
    so the port honours it exactly as if the flag had followed the action.
    """
    for key in invocation.flags:
        if key == "help":
            fields["action"] = ACTION
            continue
        effect = _BOOL_FLAGS.get(key)
        if effect is not None:
            fields[effect[0]] = effect[1]
    for key, value in invocation.values.items():
        destination = _VALUE_FLAGS.get(key)
        if destination is not None:
            fields[destination] = value


def _consume_global(
    fields: dict[str, bool | str], tokens: tuple[str, ...], index: int
) -> int:
    """Apply one global token and return the index of the next one."""
    token = tokens[index]
    name = token.removeprefix("--")
    effect = _BOOL_FLAGS.get(name)
    if effect is not None and token.startswith("--"):
        fields[effect[0]] = effect[1]
        return index + 1
    destination = _VALUE_FLAGS.get(name)
    if destination is not None and token.startswith("--"):
        if index + 1 >= len(tokens):
            console.error(f"{token} needs a value", show_usage=True)
        fields[destination] = tokens[index + 1]
        return index + 2
    console.error(f"unsupported argument '{token}'", show_usage=True)


def _filter_arguments(
    fields: dict[str, bool | str], arguments: tuple[str, ...]
) -> tuple[str, ...]:
    """Fold post-action flags into ``fields`` and return the positional arguments."""
    filtered: list[str] = []
    for argument in arguments:
        name = argument.removeprefix("--")
        effect = _BOOL_FLAGS.get(name)
        if effect is not None and argument.startswith("--"):
            fields[effect[0]] = effect[1]
            continue
        if argument == "--":
            break
        if argument.startswith("-") and argument != "-":
            if fields["action"] == "android-config" and argument in _ANDROID_FLAGS:
                filtered.append(argument)
            else:
                console.warn(f"ignoring unknown flag after subcommand: {argument}")
            continue
        filtered.append(argument)
    return tuple(filtered)


def _finish(fields: dict[str, bool | str], arguments: tuple[str, ...]) -> Options:
    """Validate the whole set and return it, or abandon the run naming the defect."""
    action = _as_text(fields["action"])
    if not action:
        console.error(
            "missing action (setup, sync, build-system, list, status, start, stop, "
            "upgrade, reset, android-config, inject, gc, resize, pack, unpack)",
            show_usage=True,
        )
    source = _as_text(fields["windows_iso_source"])
    if source not in ("", "auto", "url", "mido"):
        console.error(
            f"invalid --windows-iso-source value: {source}; "
            "expected one of: auto, url, mido"
        )
    retries = _as_text(fields["windows_iso_retries"])
    if not retries.isascii() or not retries.isdigit():
        console.error(
            f"invalid --windows-iso-retries value: {retries}; "
            "expected a non-negative integer"
        )
    return Options(
        action=action,
        arguments=arguments,
        dry_run=_as_flag(fields["dry_run"]),
        accept_gsi_license=_as_flag(fields["accept_gsi_license"]),
        windows_iso=_as_text(fields["windows_iso"]),
        windows_iso_source=source or "auto",
        windows_iso_retries=int(retries),
        headless=_as_flag(fields["headless"]),
        accelerator=_as_text(fields["accelerator"]),
        gc=_as_flag(fields["gc"]),
        gc_disabled=_as_flag(fields["gc_disabled"]),
        gc_data=_as_flag(fields["gc_data"]),
        force=_as_flag(fields["force"]),
        allow_shrink=_as_flag(fields["allow_shrink"]),
        vm_dir_override=_as_text(fields["vm_dir_override"]),
        mido_patch_file=_as_text(fields["mido_patch_file"]),
        mido_script=_as_text(fields["mido_script"]),
        json=_as_flag(fields["json"]),
        repo_root=_as_text(fields["repo_root"]),
    )


def _as_text(value: bool | str) -> str:
    """Return a field that only ever holds text."""
    if isinstance(value, bool):
        return ""
    return value


def _as_flag(value: bool | str) -> bool:
    """Return a field that only ever holds a boolean."""
    return value if isinstance(value, bool) else False
