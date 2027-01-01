"""Converge GUI app auto-start from the app registry.

An app never manages its own startup. Convergence disables the native setting
and drives exactly one mechanism this module owns: a LaunchAgent on macOS, an
XDG autostart entry on NixOS, and a Run entry on Windows. ``apps.json`` declares
the desired state per host, and every action reads it rather than probing.

The ``manual`` means for a kind whose approval cannot be scripted: the state is
declared, reported, and never converged, so apply does not fail on work only a
person can do.
"""

import os
import plistlib
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast
from xml.etree import ElementTree

from nucleus.core import jsonio, platform_, stream
from nucleus_integrations import console
from nucleus_svc import context

"""Public API of this module."""
__all__ = (
    "RegistryError",
    "State",
    "converge",
    "main",
    "resolve",
    "run",
    "state",
    "verify",
)

"""The label prefix our LaunchAgents carry, so an app-owned plist is distinct."""
LABEL_PREFIX = "local."

"""The registry's per-host key for the auto-start declaration."""
_HOST_KEY = "hosts"

"""The kinds this module converges itself, keyed by registry ``kind``."""
_KINDS = (
    "macos-launchagent",
    "macos-system-extension",
    "nixos-xdg-desktop",
    "manual",
    "windows-run-key",
)

"""The kinds that declare state without a scriptable mechanism."""
_MANUAL = "manual"

"""The comment marker the generated desktop file carries."""
_DESKTOP_HEADER = "[Desktop Entry]"

"""The plist keys an app-owned agent may put its program under."""
_PROGRAM_KEYS = ("ProgramArguments", "Program")

"""The per-user Run key our Windows entries live under."""
_RUN_KEY = r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run"

"""The value-name prefix that keeps our Run entry distinct from an app's own."""
_RUN_PREFIX = "nucleus-"

"""The resolved console LaunchAgents directory, cached once per run."""
_LAUNCHAGENTS_DIR: Path | None = None


class RegistryError(Exception):
    """Raised when the registry cannot be read or an entry cannot converge."""


@dataclass(frozen=True)
class State:
    """One app's declared and observed auto-start state."""

    key: str
    display_name: str
    kind: str
    declared: bool
    actual: str
    bundle_id: str
    path: str
    approval: str

    @property
    def drifted(self) -> bool:
        """Report whether the observed state contradicts the declared one."""
        if self.kind == _MANUAL:
            return False
        if self.declared:
            return self.actual != "enabled"
        return self.actual != "disabled"


def _host() -> str:
    """Return the canonical host name, preferring ``NUCLEUS_HOST``."""
    return platform_.host_name()


def _home() -> Path:
    """Return the invoking user's home directory."""
    return Path.home()


def _text(node: Mapping[str, jsonio.JSON], key: str, default: str = "") -> str:
    """Return one string field, or ``default`` when absent or empty."""
    value = node.get(key)
    if value is None:
        return default
    if not isinstance(value, str):
        raise RegistryError(f"field {key!r} must be a string")
    return value if value else default


def _entries(
    document: Mapping[str, jsonio.JSON], host: str
) -> list[dict[str, jsonio.JSON]]:
    """Return the registry entries that declare an entry for ``host``."""
    resolved: list[dict[str, jsonio.JSON]] = []
    for key, value in document.items():
        if key.startswith("$"):
            continue
        record = context.object_of(value)
        if record is None:
            continue
        hosts = context.object_of(record.get(_HOST_KEY))
        if hosts is None:
            continue
        entry = context.object_of(hosts.get(host))
        if entry is None or entry.get("type") == "omitted":
            continue
        resolved.append(
            {"key": key, "displayName": record.get("displayName"), "hostEntry": entry}
        )
    return resolved


def load(root: Path) -> list[dict[str, jsonio.JSON]]:
    """Read the registry and return the entries declared for this host."""
    source = root / "src/nucleus_integrations/apps.json"
    document = context.object_of(jsonio.read(source))
    if document is None:
        raise RegistryError(f"{source}: expected a JSON object")
    return _entries(document, _host())


def _launchagents_dir(
    *, report: stream.Report | None = None, stage: str = "rebuild"
) -> Path:
    """Return the LaunchAgents directory of the console user.

    WHY the console user: this runs as root under a system activation, where the
    home directory is the root user's, so a plist written from it would land in
    the wrong Library. WHY cached: every app asks for the same directory, and
    resolving it per app repeats two probes for one answer.
    """
    global _LAUNCHAGENTS_DIR
    if _LAUNCHAGENTS_DIR is not None:
        return _LAUNCHAGENTS_DIR
    try:
        completed = stream.run(
            ("/usr/bin/stat", "-f%Su", "/dev/console"),
            display=stream.Display.HIDDEN,
            label="autostart",
            reason=stream.HiddenReason.PROTOCOL,
            check=False,
            report=report,
            stage=stage,
        )
    except OSError:
        _LAUNCHAGENTS_DIR = _home() / "Library/LaunchAgents"
        return _LAUNCHAGENTS_DIR
    user = completed.stdout.strip()
    if not user or user == "root":
        _LAUNCHAGENTS_DIR = _home() / "Library/LaunchAgents"
        return _LAUNCHAGENTS_DIR
    try:
        record = stream.run(
            ("/usr/bin/dscl", ".", "-read", f"/Users/{user}", "NFSHomeDirectory"),
            display=stream.Display.HIDDEN,
            label="autostart",
            reason=stream.HiddenReason.PROTOCOL,
            check=False,
            report=report,
            stage=stage,
        )
    except OSError:
        _LAUNCHAGENTS_DIR = _home() / "Library/LaunchAgents"
        return _LAUNCHAGENTS_DIR
    fields = record.stdout.split()
    if len(fields) >= 2 and fields[1]:
        _LAUNCHAGENTS_DIR = Path(fields[1]) / "Library/LaunchAgents"
        return _LAUNCHAGENTS_DIR
    _LAUNCHAGENTS_DIR = _home() / "Library/LaunchAgents"
    return _LAUNCHAGENTS_DIR


def _label(bundle_id: str) -> str:
    """Return the LaunchAgent label this module owns for a bundle id."""
    return f"{LABEL_PREFIX}{bundle_id}"


def _plist_path(
    bundle_id: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> Path:
    """Return the LaunchAgent plist path this module owns."""
    return _launchagents_dir(report=report, stage=stage) / f"{_label(bundle_id)}.plist"


def _agent_plist(bundle_id: str) -> bytes:
    """Return the LaunchAgent plist body for one bundle id.

    WHY ``open -b`` rather than exec'ing the bundle binary: launchd's direct exec
    bypasses LaunchServices single-instance registration, so an app that restarts
    itself leaves two copies running that LaunchServices cannot deduplicate.
    ``open -b`` asks LaunchServices to activate the running instance instead.
    """
    document = {
        "Label": _label(bundle_id),
        "ProgramArguments": ["/usr/bin/open", "-b", bundle_id],
        "RunAtLoad": True,
        "AssociatedBundleIdentifiers": bundle_id,
    }
    return plistlib.dumps(document)


def _desktop_body(name: str, exec_path: str) -> str:
    """Return the XDG autostart entry body for one app."""
    return (
        f"{_DESKTOP_HEADER}\n"
        "Type=Application\n"
        f"Name={name}\n"
        f"Exec={exec_path}\n"
        "X-GNOME-Autostart-enabled=true\n"
        "X-GNOME-Autostart-Delay=0\n"
    )


def _autostart_dir() -> Path:
    """Return the XDG autostart directory."""
    config = os.environ.get("XDG_CONFIG_HOME")
    base = Path(config) if bool(config) else _home() / ".config"
    return base / "autostart"


def _desktop_name(key: str) -> str:
    """Return the autostart file name this module owns for an app key."""
    return f"nucleus-{key.replace(' ', '-')}.desktop"


def _owning_program(plist_path: Path) -> str:
    """Return the program an app-owned plist launches, or an empty string.

    WHY both forms: some apps declare ``ProgramArguments`` and others a scalar
    ``Program``. Recognising only the array form leaves their agent registered,
    so the app starts twice.
    """
    try:
        document = plistlib.loads(plist_path.read_bytes())
    except OSError, plistlib.InvalidFileException, ElementTree.ParseError:
        return ""
    if not isinstance(document, dict):
        return ""
    for key in _PROGRAM_KEYS:
        value = document.get(key)
        if isinstance(value, list) and value and isinstance(value[0], str):
            return value[0]
        if isinstance(value, str):
            return value
    return ""


def _fskit_registered(
    bundle_id: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> bool:
    """Report whether an FSKit module appears in the enabled extension list.

    WHY the enabled list: FSKit extensions live in Apple's plugin point, which
    systemextensionsctl does not report, and PluginKit rejects a module outside a
    SIP-protected app, so pluginkit answers absent while its volumes mount.
    """
    try:
        completed = stream.run(
            ("/usr/bin/pluginkit", "-m", "-v", "-i", bundle_id),
            display=stream.Display.HIDDEN,
            label="autostart",
            reason=stream.HiddenReason.PROTOCOL,
            check=False,
            report=report,
            stage=stage,
        )
    except OSError:
        return False
    return "com.apple.FSKIT" in completed.stdout and "+" in completed.stdout


def _extension_present(
    bundle_id: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> bool:
    """Report whether a system extension is approved."""
    try:
        completed = stream.run(
            ("/usr/bin/systemextensionsctl", "list"),
            display=stream.Display.HIDDEN,
            label="autostart",
            reason=stream.HiddenReason.PROTOCOL,
            check=False,
            report=report,
            stage=stage,
        )
    except OSError:
        return False
    pattern = re.compile(
        rf"\b{re.escape(bundle_id)}\b.*\[(activated enabled|enabled)\]"
    )
    return any(
        pattern.search(line) is not None for line in completed.stdout.splitlines()
    )


def _remove_app_agent(
    bundle_id: str,
    app_path: str,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Remove an app-owned plist only when its program points at ``app_path``."""
    if not app_path:
        return
    candidate = _launchagents_dir(report=report, stage=stage) / f"{bundle_id}.plist"
    if not candidate.is_file():
        return
    program = _owning_program(candidate)
    if program and (program == app_path or program.startswith(f"{app_path}/")):
        candidate.unlink(missing_ok=True)


def _remove_native_desktop(exec_path: str) -> None:
    """Remove app-shipped autostart entries whose ``Exec`` names this program."""
    directory = _autostart_dir()
    if not directory.is_dir():
        return
    base = Path(exec_path).name
    if not base:
        return
    for candidate in directory.glob("*.desktop"):
        if not candidate.is_file():
            continue
        try:
            body = candidate.read_text(encoding="utf-8")
        except OSError:
            continue
        if any(line.startswith("Exec=") and base in line for line in body.splitlines()):
            candidate.unlink(missing_ok=True)


def _converge_launchagent(
    entry: Mapping[str, jsonio.JSON],
    enabled: bool,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Write or remove this module's LaunchAgent for one app."""
    host_entry = _host_entry(entry)
    bundle_id = _text(host_entry, "bundleId")
    if not bundle_id:
        raise RegistryError("missing bundleId")
    app_path = _text(host_entry, "path")
    _remove_app_agent(bundle_id, app_path, report=report, stage=stage)
    destination = _plist_path(bundle_id, report=report, stage=stage)
    if not enabled:
        destination.unlink(missing_ok=True)
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(_agent_plist(bundle_id))


def _expand(value: str) -> str:
    """Expand the ``%VAR%`` forms a registry path may carry."""
    expanded = value
    for name, replacement in os.environ.items():
        expanded = expanded.replace(f"%{name}%", replacement)
    return expanded


def _run_value_present(
    key: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> bool:
    """Report whether our Run-key value exists for one app."""
    completed = stream.run(
        ("/usr/bin/env", "reg", "query", _RUN_KEY, "/v", f"{_RUN_PREFIX}{key}"),
        display=stream.Display.HIDDEN,
        label="autostart",
        reason=stream.HiddenReason.PROTOCOL,
        check=False,
        report=report,
        stage=stage,
    )
    return completed.returncode == 0


def _converge_run_key(
    entry: Mapping[str, jsonio.JSON],
    enabled: bool,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Write or remove this module's Run-key value for one app.

    WHY ``reg.exe`` rather than a registry API: it is the one interface present on
    every Windows host, so no extra dependency rides along for a single value.
    """
    key = _text(entry, "key")
    value = f"{_RUN_PREFIX}{key}"
    if not enabled:
        stream.run(
            ("/usr/bin/env", "reg", "delete", _RUN_KEY, "/v", value, "/f"),
            display=stream.Display.LIVE,
            label="autostart",
            check=False,
            report=report,
            stage=stage,
        )
        return
    app_path = _expand(_text(_host_entry(entry), "path"))
    if not app_path:
        raise RegistryError(f"{key}: a run-key entry needs a path")
    completed = stream.run(
        (
            "/usr/bin/env",
            "reg",
            "add",
            _RUN_KEY,
            "/v",
            value,
            "/t",
            "REG_SZ",
            "/d",
            app_path,
            "/f",
        ),
        display=stream.Display.LIVE,
        label="autostart",
        check=False,
        report=report,
        stage=stage,
    )
    if completed.returncode != 0:
        raise RegistryError(
            f"{key}: could not write the Run key: {completed.stderr.strip()}"
        )


def _converge_xdg(entry: Mapping[str, jsonio.JSON], enabled: bool) -> None:
    """Write or remove this module's XDG autostart entry for one app."""
    host_entry = _host_entry(entry)
    app_path = _text(host_entry, "path")
    _remove_native_desktop(app_path)
    destination = _autostart_dir() / _desktop_name(_text(entry, "key"))
    if not enabled:
        destination.unlink(missing_ok=True)
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        _desktop_body(_desktop_name(_text(entry, "key")), app_path), encoding="utf-8"
    )


def _host_entry(entry: Mapping[str, jsonio.JSON]) -> Mapping[str, jsonio.JSON]:
    """Return the per-host entry object of one registry entry."""
    host_entry = context.object_of(entry.get("hostEntry"))
    if host_entry is None:
        raise RegistryError(f"{_text(entry, 'key')}: hostEntry must be an object")
    return host_entry


def _observed(
    entry: Mapping[str, jsonio.JSON],
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> str:
    """Return the observed auto-start state of one app."""
    host_entry = _host_entry(entry)
    kind = _text(host_entry, "kind")
    match kind:
        case "macos-launchagent":
            bundle_id = _text(host_entry, "bundleId")
            present = (
                bundle_id
                and _plist_path(bundle_id, report=report, stage=stage).is_file()
            )
            return "enabled" if present else "disabled"
        case "macos-system-extension":
            bundle_id = _text(host_entry, "bundleId")
            if not bundle_id:
                return "disabled"
            present = _fskit_registered(
                bundle_id, report=report, stage=stage
            ) or _extension_present(bundle_id, report=report, stage=stage)
            return "enabled" if present else "disabled"
        case "nixos-xdg-desktop":
            name = _desktop_name(_text(entry, "key"))
            return "enabled" if (_autostart_dir() / name).is_file() else "disabled"
        case "windows-run-key":
            return (
                "enabled"
                if _run_value_present(_text(entry, "key"), report=report, stage=stage)
                else "disabled"
            )
        case _:
            return "manual" if kind == _MANUAL else "unknown"


def state(
    entry: Mapping[str, jsonio.JSON],
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> State:
    """Return the declared and observed state of one registry entry."""
    host_entry = _host_entry(entry)
    kind = _text(host_entry, "kind")
    declared = host_entry.get("autostartEnabled") is True
    return State(
        key=_text(entry, "key"),
        display_name=_text(entry, "displayName", _text(entry, "key")),
        kind=kind,
        declared=declared,
        actual=_observed(entry, report=report, stage=stage),
        bundle_id=_text(host_entry, "bundleId"),
        path=_text(host_entry, "path"),
        approval=_text(host_entry, "approvalInstructions"),
    )


def _report_manual(current: State, enabled: bool) -> None:
    """Report a kind whose approval a person must give."""
    key = current.key
    if current.kind == _MANUAL:
        message = current.approval or "manual entry; not auto-provisioned"
        console.warn(f"{key}: {message}", label="autostart")
        return
    if not enabled:
        return
    if current.actual == "enabled":
        console.say(f"{key}: system extension present, approved", label="autostart")
        return
    message = current.approval or (
        "system extension not yet approved — enable it in System Settings → "
        "Privacy & Security, then approve the extension."
    )
    console.warn(f"{key}: {message}", label="autostart")


def converge(
    entry: Mapping[str, jsonio.JSON],
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Bring one app to its declared auto-start state."""
    current = state(entry, report=report, stage=stage)
    if current.kind in (_MANUAL, "macos-system-extension"):
        _report_manual(current, current.declared)
        return
    match current.kind:
        case "macos-launchagent":
            _converge_launchagent(entry, current.declared, report=report, stage=stage)
        case "nixos-xdg-desktop":
            _converge_xdg(entry, current.declared)
        case "windows-run-key":
            _converge_run_key(entry, current.declared, report=report, stage=stage)
        case _:
            raise RegistryError(
                f"{current.key}: unsupported kind {current.kind!r} on this host"
            )


def _entry_for(
    entries: Sequence[Mapping[str, jsonio.JSON]], name: str
) -> Mapping[str, jsonio.JSON] | None:
    """Return the registry entry named ``name``, or ``None`` when absent."""
    for entry in entries:
        if _text(entry, "key") == name:
            return entry
    return None


def resolve(
    entries: Sequence[Mapping[str, jsonio.JSON]],
    names: Sequence[str],
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> list[State]:
    """Return the states of ``names``, failing on a name the registry lacks."""
    by_key = {_text(entry, "key"): entry for entry in entries}
    if not names:
        return [state(entry, report=report, stage=stage) for entry in entries]
    resolved: list[State] = []
    for name in names:
        entry = by_key.get(name)
        if entry is None:
            raise RegistryError(f"{name}: app not found in registry")
        resolved.append(state(entry, report=report, stage=stage))
    return resolved


"""The actions ``run`` accepts, each mapped to the work it does."""
_ACTIONS: dict[str, Callable[..., int]] = {}


def _emit(state_value: State, json_output: bool) -> None:
    """Print one app's status as a line or as a JSON object."""
    if json_output:
        print(
            jsonio.dumps(
                {
                    "name": state_value.key,
                    "displayName": state_value.display_name,
                    "kind": state_value.kind,
                    "declared": state_value.declared,
                    "actual": state_value.actual,
                }
            )
        )
        return
    declared = (
        "manual" if state_value.kind == _MANUAL else str(state_value.declared).lower()
    )
    console.say(
        f"{state_value.key} — declared={declared} actual={state_value.actual}",
        label="autostart",
    )


def _action_list(
    entries: Sequence[Mapping[str, jsonio.JSON]],
    names: Sequence[str],
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> int:
    """List every app and its auto-start state."""
    json_output = "--json" in names
    for entry in entries:
        _emit(state(entry, report=report, stage=stage), json_output)
    return 0


def _action_status(
    entries: Sequence[Mapping[str, jsonio.JSON]],
    names: Sequence[str],
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> int:
    """Show the auto-start state of the named apps, or of every app."""
    json_output = "--json" in names
    wanted = [name for name in names if not name.startswith("--")]
    for current in resolve(entries, wanted, report=report, stage=stage):
        _emit(current, json_output)
    return 0


def _with_declaration(
    entry: Mapping[str, jsonio.JSON], enabled: bool
) -> dict[str, jsonio.JSON]:
    """Return a copy of the entry whose declaration is ``enabled``.

    WHY override: ``enable`` and ``disable`` are one-off redirections of the
    declared state, so the registry file stays the durable record.
    """
    host_entry: dict[str, jsonio.JSON] = dict(_host_entry(entry))
    host_entry["autostartEnabled"] = enabled
    overridden: dict[str, jsonio.JSON] = dict(entry)
    overridden["hostEntry"] = host_entry
    return overridden


def _action_set(
    entries: Sequence[Mapping[str, jsonio.JSON]],
    names: Sequence[str],
    *,
    enabled: bool,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> int:
    """Enable or disable auto-start for the named apps for this run."""
    if not [name for name in names if not name.startswith("--")]:
        print("autostart: error: missing app name", file=sys.stderr)
        return 2
    status = 0
    for name in names:
        if name.startswith("--"):
            continue
        entry = _entry_for(entries, name)
        if entry is None:
            console.warn(f"{name}: app not found in registry", label="autostart")
            status = 1
            continue
        try:
            converge(_with_declaration(entry, enabled), report=report, stage=stage)
        except RegistryError as cause:
            console.warn(f"{cause}", label="autostart")
            status = 1
    return status


def _action_apply(
    entries: Sequence[Mapping[str, jsonio.JSON]],
    names: Sequence[str],
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> int:
    """Converge every app to its declared state."""
    del names
    status = 0
    for entry in entries:
        try:
            converge(entry, report=report, stage=stage)
        except RegistryError as cause:
            console.warn(str(cause), label="autostart")
            status = 1
    return status


def _action_disable_all(
    entries: Sequence[Mapping[str, object]],
    names: Sequence[str],
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> int:
    """Remove this module's auto-start entry for every converged app.

    WHY a separate action: a host switch can turn auto-start parity off, and the
    entries left behind would otherwise start apps nobody declared.
    """
    del names
    status = 0
    for entry in entries:
        try:
            converge(
                _with_declaration(cast("Mapping[str, jsonio.JSON]", entry), False),
                report=report,
                stage=stage,
            )
        except RegistryError as cause:
            console.warn(str(cause), label="autostart")
            status = 1
    return status


def _action_verify(
    entries: Sequence[Mapping[str, jsonio.JSON]],
    names: Sequence[str],
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> int:
    """Fail when any app's observed state contradicts its declaration."""
    wanted = [name for name in names if not name.startswith("--")]
    drifted = [
        current
        for current in resolve(entries, wanted, report=report, stage=stage)
        if current.drifted
    ]
    for current in drifted:
        console.warn(
            f"{current.key} — drift: declared enabled="
            f"{str(current.declared).lower()}, actual={current.actual}",
            label="autostart",
        )
    if drifted:
        return 1
    console.say("all apps converged to declared state", label="autostart")
    return 0


_ACTIONS.update(
    {
        "list": _action_list,
        "status": _action_status,
        "enable": lambda entries, names, **options: _action_set(
            entries, names, enabled=True, **options
        ),
        "disable": lambda entries, names, **options: _action_set(
            entries, names, enabled=False, **options
        ),
        "apply": _action_apply,
        "disable-all": _action_disable_all,
        "verify": _action_verify,
    }
)

"""The action names ``run`` accepts, for the usage line."""
_ACTIONS_HELP = tuple(sorted(_ACTIONS))


def run(
    argv: Sequence[str],
    *,
    root: Path,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> int:
    """Run one auto-start action over the registry at ``root``."""
    if not argv:
        print(
            f"autostart: usage: autostart {'|'.join(_ACTIONS_HELP)} [app...]",
            file=sys.stderr,
        )
        return 2
    action = _ACTIONS.get(argv[0])
    if action is None:
        print(f"autostart: error: unknown action {argv[0]!r}", file=sys.stderr)
        return 2
    try:
        entries = load(root)
    except (OSError, ValueError, RegistryError) as cause:
        console.error(str(cause), label="autostart")
        return 1
    return action(entries, argv[1:], report=report, stage=stage)


def main(
    argv: Sequence[str],
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> int:
    """Run one action against this checkout's registry.

    The repo root comes from this module's location, so a caller never has to
    pass it and cannot pass the wrong one.
    """
    root = Path(__file__).resolve().parents[2]
    return run(argv, root=root, report=report, stage=stage)


def verify(
    entries: Sequence[Mapping[str, jsonio.JSON]],
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> int:
    """Fail when any entry drifted, for callers that hold their own registry."""
    return _action_verify(entries, (), report=report, stage=stage)
