"""``configs``: the activation-side config and directory steps on POSIX hosts.

Every verb here replaces one script under ``src/scripts/configs/``. The step
names are unchanged, so a log line still names the thing that ran, and the merge
itself lives in :mod:`nucleus.core.config_merge` because both POSIX hosts run
these.

Only two verbs print on success, because only two scripts did: the toolchain
convergence names each link it repoints, and the data-directory provisioner names
each entry it creates.

WHY the scripts took ``jq``, ``awk``, and ``python3`` store paths: activation
runs with an isolated ``PATH``, so each tool was passed in. This command is
already a Python program and :mod:`nucleus.core.jsonio` parses the JSON, so those
arguments and their Nix runtime dependencies are gone.
"""

import os
import shutil
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import cast

from nucleus.core import config_merge, fs, jsonio, libreoffice, output, process, roots
from nucleus.core.config_merge import ConfigMergeError
from nucleus.core.jsonio import JSON
from nucleus.core.output import Printer
from nucleus.core.platform_ import current_host
from nucleus.core.process import CommandFailed
from nucleus.core.symlinks import SymlinkFlagError, protect_symlink, unprotect_symlink
from nucleus_utils import usage
from nucleus_utils.console import error

"""Public API of this module."""
__all__ = ("run",)


class ConfigStepError(RuntimeError):
    """A config step could not finish, and the activation must stop."""


"""The ``defaults`` tool the macOS QtPass store is written through."""
_DEFAULTS = "/usr/bin/defaults"

"""The QtPass defaults domain the managed settings land in."""
_QTPASS_DOMAIN = "com.ijhack.QtPass"

"""The INI section QtPass reads its Linux settings from."""
_QTPASS_SECTION = "General"

"""The ACF Steam writes on the first workshop download.

WHY it is written here: RimSort validates the workshop folder against it, and
until Steam has downloaded a mod nothing creates it.
"""
_APPWORKSHOP = """"AppWorkshop"
{
\t"appid"\t\t\t"294100"
\t"SizeOnDisk"\t\t"0"
\t"needsUpdate"\t\t"0"
\t"TimeLastUpdated"\t\t"0"
\t"WorkshopItemsInstalled"
\t{
\t}
}
"""


def run(args: tuple[str, ...]) -> int:
    """Dispatch one ``nucleus utils configs`` call and return its exit code.

    A bare invocation and ``-h``/``--help`` print the verb usage and exit 0, and
    an unknown verb is refused with status 1. A step that cannot finish reports
    why through the F1 grammar and exits 1, which is what the script's ``set -e``
    and its explicit ``die`` calls did.
    """
    if not args or args[0] in ("-h", "--help"):
        sys.stdout.write(usage.CONFIGS)
        return 0
    verb = args[0]
    handler = _HANDLERS.get(verb)
    if handler is None:
        error(f"unknown verb: {verb}")
        sys.stderr.write(usage.CONFIGS)
        return 1
    printer = _printer(verb)
    try:
        return handler(args[1:], printer)
    except (
        ConfigMergeError,
        ConfigStepError,
        CommandFailed,
        SymlinkFlagError,
    ) as cause:
        return printer.error(str(cause))
    except OSError as cause:
        return printer.error(str(cause))


def _converge_toolchain_links(args: tuple[str, ...], printer: Printer) -> int:
    """Point every declared toolchain link at this generation's store path.

    A link the previous generation declared and this one does not is removed,
    because the directory belongs to the toolchain catalog and a lingering name
    is stale by definition.

    Raises:
        ConfigStepError: On a missing target or a real file where a link belongs,
            neither of which an apply can recover from.
    """
    link_dir, targets_json = _arguments(args, 2)
    targets = _object(targets_json)
    directory = Path(link_dir)
    fs.ensure_dir(directory)
    declared: list[str] = []
    for name, target in targets.items():
        if not name:
            continue
        if not isinstance(target, str):
            raise ConfigStepError(f"target for {name} is not a path: {target!r}")
        link = directory / name
        if not Path(target).exists():
            raise ConfigStepError(f"target for {name} does not exist: {target}")
        # WHY the resolve: a link made by hand stores whatever text it was given,
        # and Windows reports an absolute one in its extended-length form, so
        # comparing the stored text relinked a link that already reached the
        # target.
        if link.is_symlink() and link.resolve() == Path(target).resolve():
            declared.append(name)
            continue
        if link.exists() and not link.is_symlink():
            raise ConfigStepError(
                f"{link} exists and is not a symlink; refusing to clobber it"
            )
        unprotect_symlink(printer.command, link)
        link.unlink(missing_ok=True)
        link.symlink_to(target)
        protect_symlink(printer.command, link)
        print(f"toolchains: linked {link} -> {target}")
        declared.append(name)
    valid = frozenset(declared)
    for entry in sorted(directory.iterdir()):
        if not entry.is_symlink() or entry.name in valid:
            continue
        unprotect_symlink(printer.command, entry)
        entry.unlink()
        print(f"toolchains: removed stale symlink {entry.name} (no longer declared)")
    return 0


def _merge_obsidian(args: tuple[str, ...], printer: Printer) -> int:
    """Merge the managed advanced settings into Obsidian's ``obsidian.json``.

    Obsidian owns the file and writes vault metadata into it, so a symlink would
    let those app-owned writes reach the repository.
    """
    (managed,) = _arguments(args, 1)
    target = _obsidian_path()
    if target is None:
        return 0
    config_merge.update_object(target, _object(managed))
    return 0


def _merge_picard(args: tuple[str, ...], printer: Printer) -> int:
    """Merge a managed Picard INI document into the user's ``Picard.ini``.

    The managed document carries its own sections, so every setting lands in the
    section it was declared under and every other section is untouched.
    """
    (managed,) = _arguments(args, 1)
    target = _xdg("XDG_CONFIG_HOME", ".config") / "MusicBrainz/Picard.ini"
    config_merge.write_ini_pairs(target, config_merge.read_ini_pairs(managed))
    return 0


def _ensure_rip_graveyard(args: tuple[str, ...], printer: Printer) -> int:
    """Create the rip graveyard under the USER root, and report it once.

    WHY a step rather than an environment variable: ``RIP_GRAVEYARD`` lives in
    the environment, which an activation, a cron job, or ``sudo`` does not
    necessarily carry. Without the directory, rip's first deletion from such a
    process lands in its per-session ``$TMPDIR`` default, and nothing looks there
    again. The directory is the managed root's, so the graveyard stays findable.
    """
    _arguments(args, 0)
    directory = roots.user_root(current_host()) / "state" / "rip" / "graveyard"
    created = not directory.is_dir()
    fs.ensure_dir(directory)
    if created:
        printer.notice(f"created rip graveyard: {directory}")
    return 0


def _merge_libreoffice(args: tuple[str, ...], printer: Printer) -> int:
    """Merge the managed metadata-stripping entries into a LibreOffice profile.

    The activation names the profile path per platform, and the entries arrive as
    ``path|name|value`` triples. The merge itself is
    :func:`nucleus.core.libreoffice.merge`, which the Windows apply shares, so
    both hosts write the same document.

    Raises:
        ConfigStepError: When the profile path is missing, because the triples
            after it would otherwise be read as the path.
    """
    if not args:
        raise ConfigStepError(
            "usage: nucleus utils configs merge-libreoffice <xcu-file> "
            "[path|name|value ...]"
        )
    profile = Path(args[0])
    libreoffice.merge(profile, libreoffice.parse_entries(args[1:]))
    return 0


def _merge_qtpass(args: tuple[str, ...], printer: Printer) -> int:
    """Write the managed QtPass settings into the platform-native store.

    macOS keeps them in the ``defaults`` domain QtPass reads, and Linux in the
    QSettings INI file. That platform-native store is the reason this is a merge
    rather than a symlink.
    """
    (managed,) = _arguments(args, 1)
    settings = _object(managed)
    if sys.platform == "darwin":
        _qtpass_defaults(settings)
        return 0
    if sys.platform.startswith("linux"):
        _qtpass_ini(Path.home() / ".config/IJHack/QtPass.conf", settings)
        # WHY the second path: some QtPass builds resolve the config through the
        # organization domain instead of the application name.
        secondary = Path.home() / ".config/com.ijhack/QtPass.conf"
        if secondary.is_file():
            _qtpass_ini(secondary, settings)
    return 0


def _merge_rimsort(args: tuple[str, ...], printer: Printer) -> int:
    """Merge the managed instance keys into RimSort's ``settings.json``.

    After the merge the workshop folder those settings name is created, together
    with the ACF Steam validates it against.

    WHY merge and not a symlink: RimSort owns the file and rewrites it on every
    save, so a symlink would let app-owned writes reach the repo.
    """
    (managed,) = _arguments(args, 1)
    target = _xdg("XDG_DATA_HOME", ".local/share") / "RimSort/settings.json"
    document = config_merge.merge_instance_settings(target, _object(managed))
    instance = _instance(document, str(target))
    workshop = instance.get("workshop_folder")
    if not isinstance(workshop, str) or not workshop:
        return 0
    folder = Path(workshop).expanduser()
    fs.ensure_dir(folder)
    acf = folder.parent.parent / "appworkshop_294100.acf"
    if acf.is_file():
        return 0
    fs.write_text(acf, _APPWORKSHOP)
    return 0


def _provision_data_directory(args: tuple[str, ...], printer: Printer) -> int:
    """Create the ``~/data`` entries a manifest declares, and never delete one.

    An existing file, directory, or symlink is left alone, so a second run
    changes nothing.
    """
    home, manifest_json = _arguments(args, 2)
    data = Path(home) / "data"
    fs.ensure_dir(data)
    for entry in _manifest(manifest_json):
        operation = entry.get("op")
        if operation == "dir":
            _data_directory(data, entry, printer)
        elif operation == "file":
            _data_file(data, entry, printer)
        elif operation == "symlink":
            _data_symlink(entry, printer)
        else:
            printer.warn(f"unknown op: {_scalar(operation)} (skipped)")
    printer.notice("data-directory provisioning complete")
    return 0


def _provision_steamcmd(args: tuple[str, ...], printer: Printer) -> int:
    """Provision SteamCMD where RimSort expects it, so the app never downloads it.

    RimSort checks ``<steamcmd_install_path>/steamcmd/<exe>`` and does not
    consult ``PATH``. macOS symlinks the directory at the store's
    ``share/steamcmd``, which holds the native binary; Linux creates a directory
    whose ``steamcmd.sh`` points at the store wrapper, which runs under
    ``steam-run``. The Windows host provisions this through PowerShell, and a
    settings document without the key is a no-op here.
    """
    store_path, settings_json = _arguments(args, 2)
    instance = _instance(_object(settings_json), "argument")
    prefix = instance.get("steamcmd_install_path")
    if not isinstance(prefix, str) or not prefix:
        return 0
    directory = Path(prefix).expanduser() / "steamcmd"
    if sys.platform == "darwin":
        if directory.is_symlink():
            directory.unlink()
        elif directory.is_dir():
            shutil.rmtree(directory)
        directory.symlink_to(Path(store_path) / "share/steamcmd")
        return 0
    if sys.platform.startswith("linux"):
        # WHY symlink steamcmd.sh: RimSort looks for the executable at that exact
        # name, and the Nix wrapper's own name is steamcmd.
        fs.ensure_dir(directory)
        wrapper = directory / "steamcmd.sh"
        wrapper.unlink(missing_ok=True)
        wrapper.symlink_to(Path(store_path) / "bin/steamcmd")
    return 0


def _obsidian_path() -> Path | None:
    """Return the file Obsidian keeps its settings in, or ``None`` elsewhere."""
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/obsidian/obsidian.json"
    if sys.platform.startswith("linux"):
        return _xdg("XDG_CONFIG_HOME", ".config") / "obsidian/obsidian.json"
    return None


def _qtpass_defaults(settings: Mapping[str, JSON]) -> None:
    """Write every managed setting into the macOS defaults domain.

    A boolean becomes ``-bool``, an integer ``-int``, and a string ``-string``,
    which is how the generated ``defaults`` commands typed them.

    Raises:
        ConfigStepError: When ``defaults`` refuses a write.
    """
    for key, value in settings.items():
        flag, rendered = _defaults_value(key, value)
        completed = process.run(
            (_DEFAULTS, "write", _QTPASS_DOMAIN, key, flag, rendered), check=False
        )
        if not completed.ok:
            raise ConfigStepError(
                f"defaults write {_QTPASS_DOMAIN} {key} failed: "
                f"{completed.stderr.strip()}"
            )


def _defaults_value(key: str, value: JSON) -> tuple[str, str]:
    """Return the ``defaults`` type flag and rendered value for one setting.

    Raises:
        ConfigStepError: When the setting holds a value no ``defaults`` type
            carries, rather than coercing it.
    """
    if isinstance(value, bool):
        return "-bool", "true" if value else "false"
    if isinstance(value, int):
        return "-int", str(value)
    if isinstance(value, str):
        return "-string", value
    raise ConfigStepError(f"QtPass setting {key} holds an unsupported value: {value!r}")


def _qtpass_ini(path: Path, settings: Mapping[str, JSON]) -> None:
    """Upsert every managed setting into the QSettings INI file at ``path``."""
    pairs = tuple(
        (_QTPASS_SECTION, key, _qsettings_value(key, value))
        for key, value in settings.items()
    )
    config_merge.write_ini_pairs(path, pairs)


def _qsettings_value(key: str, value: JSON) -> str:
    """Return one managed setting as QSettings stores it in an INI file.

    Raises:
        ConfigStepError: When the setting holds a value QSettings cannot carry.
    """
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return config_merge.escape_qsettings_value(value)
    raise ConfigStepError(f"QtPass setting {key} holds an unsupported value: {value!r}")


def _instance(document: JSON, source: str) -> Mapping[str, JSON]:
    """Return the ``instances.Default`` object of a RimSort settings document.

    A document that declares neither ``instances`` nor ``Default`` yields an empty
    object, which is what the merge creates on a first run.

    Raises:
        ConfigStepError: When a declared node holds something that is not an
            object, because reading through it would name a value that is not a
            path.
    """
    # WHY every cast: isinstance proves the object is a dict, but the `JSON`
    # alias loses the key and value types through its other union members.
    if not isinstance(document, dict):
        raise ConfigStepError(f"{source}: expected a JSON object")
    instances = cast("Mapping[str, JSON]", document).get("instances")
    if instances is None:
        return dict[str, JSON]()
    if not isinstance(instances, dict):
        raise ConfigStepError(f"{source}: 'instances' is not an object")
    instance = cast("Mapping[str, JSON]", instances).get("Default")
    if instance is None:
        return dict[str, JSON]()
    if not isinstance(instance, dict):
        raise ConfigStepError(f"{source}: 'instances.Default' is not an object")
    return cast("Mapping[str, JSON]", instance)


def _data_directory(data: Path, entry: Mapping[str, JSON], printer: Printer) -> None:
    """Create one declared directory below ``data`` when it is absent."""
    relative = _text(entry, "path")
    target = data / relative
    if target.is_dir():
        return
    fs.ensure_dir(target)
    printer.notice(f"created directory: {relative}")


def _data_file(data: Path, entry: Mapping[str, JSON], printer: Printer) -> None:
    """Write one declared file below ``data`` when it is absent."""
    relative = _text(entry, "path")
    target = data / relative
    if target.is_file():
        return
    fs.write_text(target, _text(entry, "content"))
    printer.notice(f"created file: {relative}")


def _data_symlink(entry: Mapping[str, JSON], printer: Printer) -> None:
    """Create one declared symlink where neither a path nor a link exists."""
    link = Path(_text(entry, "path"))
    target = _text(entry, "target")
    if link.exists() or link.is_symlink():
        return
    fs.ensure_dir(link.parent)
    link.symlink_to(target)
    printer.notice(f"created symlink: {link} -> {target}")


def _text(entry: Mapping[str, JSON], key: str) -> str:
    """Return the string ``entry`` declares under ``key``.

    Raises:
        ConfigStepError: When the key is absent or holds something else, because
            a manifest that omitted it would otherwise create a path named after
            the text ``jq`` printed for a missing key.
    """
    value = entry.get(key)
    if not isinstance(value, str):
        raise ConfigStepError(f"manifest entry has no {key}: {entry!r}")
    return value


def _arguments(args: Sequence[str], count: int) -> tuple[str, ...]:
    """Return ``args`` when it carries exactly ``count`` positional arguments.

    Raises:
        ConfigStepError: When the count differs, rather than reading a missing
            argument as an empty path.
    """
    if len(args) != count:
        raise ConfigStepError(f"expected {count} arguments, got {len(args)}")
    return tuple(args)


def _object(text: str) -> Mapping[str, JSON]:
    """Return the JSON object ``text`` encodes.

    Raises:
        ConfigStepError: When it is not a JSON object.
    """
    document = _parse(text)
    if not isinstance(document, dict):
        raise ConfigStepError("managed settings must be a JSON object")
    # WHY the cast: isinstance proves the object is a dict, but the `JSON` alias
    # loses the key and value types through its other union members.
    return cast("Mapping[str, JSON]", document)


def _manifest(text: str) -> tuple[Mapping[str, JSON], ...]:
    """Return the manifest entries ``text`` encodes.

    Raises:
        ConfigStepError: When it is not a JSON array of objects.
    """
    document = _parse(text)
    if not isinstance(document, Sequence) or isinstance(document, str):
        raise ConfigStepError("the data manifest must be a JSON array")
    entries: list[Mapping[str, JSON]] = []
    for entry in document:
        if not isinstance(entry, dict):
            raise ConfigStepError(f"manifest entry is not an object: {entry!r}")
        entries.append(cast("Mapping[str, JSON]", entry))
    return tuple(entries)


def _parse(text: str) -> JSON:
    """Return the JSON value ``text`` encodes.

    Raises:
        ConfigStepError: When ``text`` is not JSON.
    """
    try:
        return jsonio.loads(text, source="argument")
    except ValueError as cause:
        raise ConfigStepError(str(cause)) from cause


def _scalar(value: JSON) -> str:
    """Return ``value`` as ``jq -r`` printed it: a bare string, else JSON."""
    if isinstance(value, str):
        return value
    return jsonio.dumps(value).rstrip("\n")


def _xdg(variable: str, fallback: str) -> Path:
    """Return the directory ``variable`` names, or ``fallback`` below the home."""
    value = os.environ.get(variable)
    return Path(value) if bool(value) else Path.home() / fallback


def _printer(verb: str) -> Printer:
    """Return the F1 printer every line of ``verb`` is written through."""
    return Printer(
        command=verb,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )


"""The verbs this command dispatches, keyed by the token a caller writes.

The table follows the handlers because each entry is the handler itself, so a
reference to one defined below is resolved when a verb runs rather than at import.
"""
_HANDLERS: Mapping[str, Callable[[tuple[str, ...], Printer], int]] = {
    "converge-toolchain-links": _converge_toolchain_links,
    "ensure-rip-graveyard": _ensure_rip_graveyard,
    "merge-libreoffice": _merge_libreoffice,
    "merge-obsidian": _merge_obsidian,
    "merge-picard": _merge_picard,
    "merge-qtpass": _merge_qtpass,
    "merge-rimsort": _merge_rimsort,
    "provision-data-directory": _provision_data_directory,
    "provision-steamcmd": _provision_steamcmd,
}
