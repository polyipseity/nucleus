"""``logs``, ``log-paths`` and ``log-config``: where a service's output lands.

The log roots come from the registry's ``$logging`` block, and a prefix-match
instance keeps its own per-instance directories.
"""

import json
import re
import shutil
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from nucleus.core import jsonio, stream
from nucleus_svc import console, context, entries
from nucleus_svc import registry as registry_module

"""Public API of this module."""
__all__ = ("config", "paths", "run")

"""The default number of log lines ``logs`` prints."""
_DEFAULT_LINES = "10"

"""The control characters stripped after the escape sequences."""
_STRIPPED = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

"""The ANSI CSI sequences removed first."""
_CSI = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")

"""The OSC sequences removed next."""
_OSC = re.compile(r"\x1b\][^\x07\x1b]*\x07")

"""The remaining two-character escape introducers."""
_ESCAPE = re.compile(r"\x1b[PX^_][^\n]*?\x1b\\")


def run(
    document: Mapping[str, jsonio.JSON],
    registry: registry_module.Registry,
    names: Sequence[str],
    *,
    as_json: bool,
) -> int:
    """Run ``logs`` after parsing its own value-bearing flags out of ``names``."""
    lines = _DEFAULT_LINES
    since = ""
    raw = False
    selected: list[str] = []
    index = 0
    while index < len(names):
        token = names[index]
        if token in ("-n", "--lines"):
            if index + 1 >= len(names):
                raise console.SvcError("logs: --lines requires a value")
            lines = names[index + 1]
            index += 2
            continue
        if token == "--since":
            if index + 1 >= len(names):
                raise console.SvcError("logs: --since requires a value")
            since = names[index + 1]
            index += 2
            continue
        if token == "--raw":
            raw = True
            index += 1
            continue
        if token == "--":
            selected.extend(names[index + 1 :])
            break
        if token.startswith("-"):
            raise console.SvcError(f"logs: unknown option '{token}'")
        selected.append(token)
        index += 1
    rows = registry.resolve(selected)
    if not selected:
        _listing(document, rows, as_json)
        return 0
    for row in rows:
        qualifier = _qualifier(row)
        if row.is_error:
            raise console.SvcError(f"logs: {row.instance} — {row.error}")
        if row.row_class == "pseudo":
            console.warn(
                f"{row.instance} — no instances found "
                f"(prefix '{_text(row.entry, 'service')}')"
            )
            continue
        _one_log(document, row, qualifier, lines, raw, since)
    return 0


def paths(
    document: Mapping[str, jsonio.JSON],
    registry: registry_module.Registry,
    names: Sequence[str],
) -> int:
    """Print the log file path of every named service, without reading them."""
    for row in registry.resolve(names):
        qualifier = _qualifier(row)
        if row.is_error:
            raise console.SvcError(f"log-paths: {row.instance} — {row.error}")
        if row.row_class == "pseudo":
            continue
        for path in _log_files(document, row.key, qualifier):
            print(path)
    return 0


def config(
    document: Mapping[str, jsonio.JSON],
    registry: registry_module.Registry,
    names: Sequence[str],
    *,
    as_json: bool,
) -> int:
    """Show the effective logging configuration, one block per registry entry."""
    selected: list[str] = []
    index = 0
    while index < len(names):
        token = names[index]
        if token == "--json":
            as_json = True
        elif token == "--":
            selected.extend(names[index + 1 :])
            break
        elif token.startswith("-"):
            raise console.SvcError(f"log-config: unknown option '{token}'")
        else:
            selected.append(token)
        index += 1
    targets: list[str] = []
    for row in registry.resolve(selected):
        if row.is_error:
            raise console.SvcError(f"log-config: {row.instance} — {row.error}")
        if row.key not in targets:
            targets.append(row.key)
    for key in targets:
        block = _effective(document, key)
        if as_json:
            document_out: dict[str, jsonio.JSON] = {"version": 1, key: block}
            print(json.dumps(document_out, ensure_ascii=False, separators=(",", ":")))
        else:
            print(f"{key}:")
            for field, value in block.items():
                if value is None:
                    continue
                print(f"  {field}: {_scalar(value)}")
    return 0


def _listing(
    document: Mapping[str, jsonio.JSON],
    rows: Sequence[registry_module.Row],
    as_json: bool,
) -> None:
    """Print the available services or their ids."""
    if as_json:
        ids = [row.instance for row in rows]
        print(json.dumps(ids, ensure_ascii=False, separators=(",", ":")))
        return
    print("Available services:\n")
    for row in rows:
        capture = _capture(document, row.key)
        marker = ""
        if row.row_class == "pseudo":
            marker = "  (no instances)"
        elif not _has_logs(document, row.key, _qualifier(row)):
            marker = "  (no logs yet)"
        print(f"  {row.instance:<30} capture={capture:<7}{marker}")


def _one_log(
    document: Mapping[str, jsonio.JSON],
    row: registry_module.Row,
    qualifier: str,
    lines: str,
    raw: bool,
    since: str,
) -> None:
    """Print one row's logs, warning when the configured store has none."""
    host = context.host_name()
    if host == "MacBook":
        if not _show_files(document, row.key, lines, raw, qualifier):
            if row.row_class == "configured":
                console.warn(
                    f"{row.instance} — no log files found (configured but not loaded)"
                )
            else:
                console.warn(f"{row.instance} — no log files found")
        return
    unit = _unit(document, row.key, qualifier)
    if unit and shutil.which("journalctl") is not None:
        if not _show_journald(unit, lines, raw, since):
            if row.row_class == "configured":
                console.warn(
                    f"{row.instance} — no journald logs (configured but not loaded)"
                )
            else:
                console.warn(f"{row.instance} — no journald logs")
        return
    if row.row_class == "configured":
        console.warn(f"{row.instance} — no journald logs (configured but not loaded)")
    elif not _show_files(document, row.key, lines, raw, qualifier):
        console.warn(f"{row.instance} — no log files found")


def _show_files(
    document: Mapping[str, jsonio.JSON],
    key: str,
    lines: str,
    raw: bool,
    qualifier: str,
) -> bool:
    """Print the tail of every log file a service declares."""
    files = _log_files(document, key, qualifier)
    if not files:
        return False
    completed = stream.run(
        ("tail", "-n", lines, *files),
        display=stream.Display.LIVE,
        label="svc",
        out=sys.stderr,
        err=sys.stderr,
        check=False,
    )
    text = completed.stdout if raw else sanitize(completed.stdout)
    stream.forward_text(
        sys.stdout, text if text.endswith("\n") or not text else f"{text}\n"
    )
    return True


def _show_journald(unit: str, lines: str, raw: bool, since: str) -> bool:
    """Print the tail of one systemd unit's journal."""
    argv: list[str] = [
        "journalctl",
        "-u",
        unit,
        "-n",
        lines,
        "--no-pager",
        "-o",
        "cat",
    ]
    if since:
        argv.extend(("--since", since))
    completed = stream.run(
        tuple(argv),
        display=stream.Display.LIVE,
        label="svc",
        out=sys.stderr,
        err=sys.stderr,
        check=False,
    )
    if not completed.ok:
        return False
    text = completed.stdout if raw else sanitize(completed.stdout)
    stream.forward_text(
        sys.stdout, text if text.endswith("\n") or not text else f"{text}\n"
    )
    return True


def _has_logs(document: Mapping[str, jsonio.JSON], key: str, qualifier: str) -> bool:
    """Return whether a service has written anything, on files or in the journal."""
    if _log_files(document, key, qualifier):
        return True
    if context.host_name() != "NixOS":
        return False
    unit = _unit(document, key, qualifier)
    if not unit or shutil.which("journalctl") is None:
        return False
    completed = stream.run(
        ("journalctl", "-u", unit, "-n", "1", "--quiet", "--no-pager"),
        display=stream.Display.LIVE,
        label="svc",
        out=sys.stderr,
        err=sys.stderr,
        check=False,
    )
    return completed.ok


def _log_files(
    document: Mapping[str, jsonio.JSON], key: str, qualifier: str
) -> tuple[str, ...]:
    """Return the ``*.log`` files under every directory a service declares."""
    files: list[str] = []
    for directory in _log_dirs(document, key, qualifier):
        root = Path(directory)
        if not root.is_dir():
            continue
        files.extend(
            str(path) for path in sorted(root.rglob("*.log")) if path.is_file()
        )
    return tuple(files)


def _log_dirs(
    document: Mapping[str, jsonio.JSON], key: str, qualifier: str
) -> tuple[str, ...]:
    """Return the service-wide and per-instance log directories of ``key``."""
    log_root = str(context.log_dir())
    system_root = str(context.system_log_dir())
    service = context.object_of(document.get(key))
    if service is None:
        return ()
    logging = context.object_of(service.get("logging"))
    directories: list[str] = []
    if logging is not None:
        dirs = context.object_of(logging.get("dirs"))
        if dirs is not None:
            for template in _strings(dirs.get("user")):
                directories.append(f"{log_root}/{template}")
            for template in _strings(dirs.get("system")):
                directories.append(f"{system_root}/{template}")
    if qualifier:
        hosts = context.object_of(service.get("hosts"))
        host_entry = (
            context.object_of(hosts.get(context.host_name()))
            if hosts is not None
            else None
        )
        if host_entry is not None:
            directories.extend(
                entries.instance_log_dirs(host_entry, log_root, system_root, qualifier)
            )
    return tuple(directories)


def _capture(document: Mapping[str, jsonio.JSON], key: str) -> str:
    """Return a service's capture mode, host override first."""
    service = context.object_of(document.get(key))
    if service is None:
        return "all"
    host = _host_logging(service)
    host_capture = host.get("capture") if host is not None else None
    if isinstance(host_capture, str):
        return host_capture
    logging = context.object_of(service.get("logging"))
    service_capture = logging.get("capture") if logging is not None else None
    if isinstance(service_capture, str):
        return service_capture
    return "all"


def _unit(document: Mapping[str, jsonio.JSON], key: str, qualifier: str) -> str:
    """Return the systemd unit a service maps to, or its own instance id."""
    if qualifier:
        return qualifier
    service = context.object_of(document.get(key))
    if service is None:
        return ""
    hosts = context.object_of(service.get("hosts"))
    if hosts is None:
        return ""
    nixos = context.object_of(hosts.get("NixOS"))
    if nixos is None:
        return ""
    unit = nixos.get("service")
    return unit if isinstance(unit, str) else ""


def _effective(document: Mapping[str, jsonio.JSON], key: str) -> dict[str, jsonio.JSON]:
    """Return the merged logging block, in a stable field order."""
    service = context.object_of(document.get(key)) or {}
    host = _host_logging(service) or {}
    logging = context.object_of(service.get("logging")) or {}
    return {
        "capture": _first(host.get("capture"), logging.get("capture"), "all"),
        "maxSize": _first(host.get("maxSize"), logging.get("maxSize"), 10000000),
        "maxFiles": _first(host.get("maxFiles"), logging.get("maxFiles"), 4),
        "compress": _first(host.get("compress"), logging.get("compress"), True),
        "sanitize": _first(host.get("sanitize"), logging.get("sanitize"), True),
        "level": _first(host.get("level"), logging.get("level"), None),
        "eventLog": _first(host.get("eventLog"), logging.get("eventLog"), None),
    }


def _host_logging(
    service: Mapping[str, jsonio.JSON],
) -> Mapping[str, jsonio.JSON] | None:
    """Return the current host's logging block for one service."""
    hosts = context.object_of(service.get("hosts"))
    if hosts is None:
        return None
    host = context.object_of(hosts.get(context.host_name()))
    if host is None:
        return None
    return context.object_of(host.get("logging"))


def _first(*values: jsonio.JSON) -> jsonio.JSON:
    """Return the first non-null value."""
    for value in values:
        if value is not None:
            return value
    return None


def _qualifier(row: registry_module.Row) -> str:
    """Return the instance qualifier a log helper takes, empty for a whole-service row."""
    return "" if row.instance == row.key else row.instance


def sanitize(text: str) -> str:
    """Strip terminal escape sequences and control characters."""
    text = _CSI.sub("", text)
    text = _OSC.sub("", text)
    text = _ESCAPE.sub("", text)
    text = text.replace("\r", "")
    return _STRIPPED.sub("", text)


def _scalar(value: jsonio.JSON) -> str:
    """Return ``value`` as a scalar string, raising when it is not a scalar."""
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, (int, float, str)):
        return str(value)
    raise console.SvcError(f"logging value is not a scalar: {value!r}")


def _strings(value: jsonio.JSON | None) -> tuple[str, ...]:
    """Return ``value`` as its non-empty string members."""
    if not isinstance(value, list):
        return ()
    return tuple(item for item in value if isinstance(item, str) and item)


def _text(entry: Mapping[str, jsonio.JSON], key: str, default: str = "") -> str:
    """Return ``entry[key]`` when it is a string, else ``default``."""
    value = entry.get(key)
    return value if isinstance(value, str) else default
