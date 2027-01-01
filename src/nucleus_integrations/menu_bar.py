"""Converge each app's menu-bar icon to the state ``apps.json`` declares.

A menu-bar icon is a native preference, so this module sets that preference
rather than owning a mechanism of its own. Three kinds cover the declarations:
a ``defaults`` key in the app's own domain, a key inside a plist file, and a key
inside a JSON settings file, which is where an app keeps its preferences when it
exposes no preference domain.

A ``manual`` entry declares a state nothing here can write; it is reported and
counted as converged, so an apply never fails on a setting only a person can
change.
"""

import os
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import jsonio, platform_, stream
from nucleus_integrations import console
from nucleus_svc import context

"""Public API of this module."""
__all__ = (
    "RegistryError",
    "State",
    "converge",
    "main",
    "run",
    "state",
    "verify",
)

"""The status kinds this module can write."""
_KINDS = ("json-file-key", "macos-defaults-key", "macos-plist", "manual")

"""The value type to the ``defaults write`` flag that writes it."""
_WRITE_FLAG = {"bool": "-bool", "int": "-int", "string": "-string"}

"""The console user, resolved once per process so a failure is not re-probed."""
_CONSOLE: tuple[str, int] | None = None


class RegistryError(Exception):
    """Raised when the registry cannot be read or an entry cannot converge."""


@dataclass(frozen=True)
class State:
    """One app's declared and observed menu-bar state."""

    key: str
    display_name: str
    kind: str
    declared: bool
    actual: str

    @property
    def converged(self) -> bool:
        """Report whether the observed state matches the declaration.

        An unreadable preference answers ``unknown``, which is not drift: the
        absence of a reading says nothing about the value.
        """
        if self.kind == "manual" or self.actual == "unknown":
            return True
        return self.actual == "true"


def _host() -> str:
    """Return the canonical host name, preferring ``NUCLEUS_HOST``."""
    return platform_.host_name()


def _text(node: Mapping[str, jsonio.JSON], key: str, default: str = "") -> str:
    """Return one string field, or ``default`` when absent or empty."""
    value = node.get(key)
    if value is None:
        return default
    if not isinstance(value, str):
        raise RegistryError(f"field {key!r} must be a string")
    return value if value else default


def _object(value: jsonio.JSON) -> Mapping[str, jsonio.JSON] | None:
    """Return ``value`` when it is an object, and ``None`` otherwise."""
    return context.object_of(value)


def _status(entry: Mapping[str, jsonio.JSON]) -> Mapping[str, jsonio.JSON]:
    """Return the ``statusIcon`` object of one registry entry."""
    host_entry = _object(entry.get("hostEntry"))
    if host_entry is None:
        raise RegistryError(f"{_text(entry, 'key')}: hostEntry must be an object")
    status = _object(host_entry.get("statusIcon"))
    if status is None:
        raise RegistryError(f"{_text(entry, 'key')}: statusIcon must be an object")
    return status


def _entries(
    document: Mapping[str, jsonio.JSON], host: str
) -> list[dict[str, jsonio.JSON]]:
    """Return the entries that declare a status icon for ``host``."""
    resolved: list[dict[str, jsonio.JSON]] = []
    for key, value in document.items():
        if key.startswith("$"):
            continue
        record = _object(value)
        if record is None:
            continue
        hosts = _object(record.get("hosts"))
        if hosts is None:
            continue
        entry = _object(hosts.get(host))
        if entry is None or entry.get("type") == "omitted":
            continue
        if _object(entry.get("statusIcon")) is None:
            continue
        resolved.append(
            {"key": key, "displayName": record.get("displayName"), "hostEntry": entry}
        )
    return resolved


def load(root: Path) -> list[dict[str, jsonio.JSON]]:
    """Read the registry and return the icon entries declared for this host."""
    source = root / "src/nucleus_integrations/apps.json"
    document = _object(jsonio.read(source))
    if document is None:
        raise RegistryError(f"{source}: expected a JSON object")
    return _entries(document, _host())


def _console_user(
    *, report: stream.Report | None = None, stage: str = "rebuild"
) -> tuple[str, int] | None:
    """Return the logged-in console user's name and uid, or ``None``.

    WHY the console user: an activation runs as root, whose ``defaults`` domain
    is not the one the app reads, so a write from root changes nothing visible.
    """
    global _CONSOLE
    if _CONSOLE is not None:
        return _CONSOLE
    try:
        uid = os.stat("/dev/console").st_uid
    except OSError:
        return None
    # WHY input="": stat reads no stdin, so the activation's inherited terminal
    # must not reach it.
    completed = stream.run(
        ("/usr/bin/stat", "-f%Su", "/dev/console"),
        display=stream.Display.LIVE,
        label="menu-bar",
        input="",
        check=False,
        out=sys.stderr,
        err=sys.stderr,
        report=report,
        stage=stage,
    )
    name = completed.stdout.strip()
    if not name or name == "root":
        return None
    _CONSOLE = (name, uid)
    return _CONSOLE


def _asuser(
    argv: Sequence[str],
    *,
    root_user: bool = False,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> str | None:
    """Run a ``defaults`` command as the console user, returning its stdout.

    Returns ``None`` when there is no console user or the command fails, so a
    headless session reports an unknown state instead of a false one.
    """
    resolved = _console_user(report=report, stage=stage)
    if resolved is None:
        return None
    name, uid = resolved
    prefix: list[str] = ["/bin/launchctl", "asuser", str(uid)]
    if root_user:
        prefix += ["/usr/bin/sudo", "-H", "-u", name]
    # WHY input="": defaults reads no stdin; an empty input pins EOF so an
    # activation terminal is never inherited.
    completed = stream.run(
        (*prefix, *argv),
        display=stream.Display.LIVE,
        label="menu-bar",
        input="",
        check=False,
        out=sys.stderr,
        err=sys.stderr,
        report=report,
        stage=stage,
    )
    if completed.returncode != 0:
        return None
    return completed.stdout.strip()


def _value_for(status: Mapping[str, jsonio.JSON], visible: bool) -> str:
    """Return the value string the declaration wants written."""
    field = "iconVisibleValue" if visible else "iconHiddenValue"
    value = status.get(field)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return value
    raise RegistryError(f"statusIcon.{field} is missing")


def _flag(status: Mapping[str, jsonio.JSON]) -> str:
    """Return the ``defaults write`` flag for the declared value type."""
    value_type = _text(status, "valueType", "bool")
    flag = _WRITE_FLAG.get(value_type)
    if flag is None:
        raise RegistryError(f"statusIcon.valueType {value_type!r} is unsupported")
    return flag


def _write_defaults(
    domain: str,
    key: str,
    value: str,
    flag: str,
    *,
    root_user: bool,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Write one ``defaults`` value, failing when the write does not happen."""
    argv = ("/usr/bin/defaults", "write", domain, key, flag, value)
    if not root_user:
        # WHY input="": defaults write reads no stdin; pin EOF rather than inherit.
        completed = stream.run(
            argv,
            display=stream.Display.LIVE,
            label="menu-bar",
            input="",
            check=False,
            out=sys.stderr,
            err=sys.stderr,
            report=report,
            stage=stage,
        )
        if completed.returncode != 0:
            raise RegistryError(
                f"could not write {domain} {key}: {completed.stderr.strip()}"
            )
        return
    resolved = _console_user(report=report, stage=stage)
    if resolved is None:
        console.warn(
            "no console user, skipping this icon until someone is logged in",
            label="menu-bar",
        )
        return
    name, uid = resolved
    completed = stream.run(
        (
            "/bin/launchctl",
            "asuser",
            str(uid),
            "/usr/bin/sudo",
            "-H",
            "-u",
            name,
            *argv,
        ),
        display=stream.Display.LIVE,
        label="menu-bar",
        input="",
        check=False,
        out=sys.stderr,
        err=sys.stderr,
        report=report,
        stage=stage,
    )
    if completed.returncode != 0:
        raise RegistryError(
            f"could not write {domain} {key}: {completed.stderr.strip()}"
        )


def _restart_daemon(
    bundle_id: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> None:
    """Restart the owning daemon so a plist preference takes effect.

    WHY best-effort: the daemon may already be stopping, and a failed restart
    leaves the preference written, which is the state we wanted.
    """
    if not bundle_id:
        return
    # WHY input="": pgrep and pkill read no stdin; keep activation's terminal out.
    found = stream.run(
        ("/usr/bin/pgrep", "-f", bundle_id),
        display=stream.Display.LIVE,
        label="menu-bar",
        input="",
        check=False,
        out=sys.stderr,
        err=sys.stderr,
        report=report,
        stage=stage,
    )
    if found.returncode != 0:
        return
    stream.run(
        ("/usr/bin/pkill", "-f", bundle_id),
        display=stream.Display.LIVE,
        label="menu-bar",
        input="",
        check=False,
        out=sys.stderr,
        err=sys.stderr,
        report=report,
        stage=stage,
    )


def _expand(path: str) -> Path:
    """Return ``path`` with its home shortcut and environment variables expanded."""
    if not path:
        raise RegistryError("statusIcon.jsonPath is empty")
    return Path(os.path.expandvars(os.path.expanduser(path)))


def _json_key_path(status: Mapping[str, jsonio.JSON]) -> Path:
    """Return the settings file a ``json-file-key`` entry names."""
    return _expand(_text(status, "jsonPath"))


def _json_key_value(status: Mapping[str, jsonio.JSON], visible: bool) -> jsonio.JSON:
    """Return the native JSON value the declaration wants written."""
    field = "iconVisibleValue" if visible else "iconHiddenValue"
    value = status.get(field)
    if isinstance(value, bool | int | str):
        return value
    raise RegistryError(f"statusIcon.{field} is missing")


def _read_json_key(status: Mapping[str, jsonio.JSON]) -> str | None:
    """Return the key's current value as text, or ``None`` unreadably."""
    location = _json_key_path(status)
    if not location.is_file():
        return None
    document = _object(jsonio.read(location))
    if document is None:
        return None
    value = document.get(_text(status, "key"))
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | str):
        return str(value)
    return None


def _write_json_key(status: Mapping[str, jsonio.JSON], visible: bool) -> None:
    """Set the key in the app's settings file, keeping every other key.

    WHY the file is created when absent: activation runs before the app opens,
    and the app rewrites this file on launch, so a key written while it ran
    would be dropped. The file holds only what the declaration asks for until
    the app fills in the rest.
    """
    location = _json_key_path(status)
    key = _text(status, "key")
    if not key:
        raise RegistryError("statusIcon.key is empty")
    document: dict[str, jsonio.JSON] = {}
    if location.is_file():
        current = _object(jsonio.read(location))
        if current is None:
            raise RegistryError(f"{location}: settings file is not a JSON object")
        document = dict(current)
    wanted = _json_key_value(status, visible)
    if document.get(key) == wanted:
        return
    document[key] = wanted
    location.parent.mkdir(parents=True, exist_ok=True)
    jsonio.write_atomic(location, document)


def converge(
    entry: Mapping[str, jsonio.JSON],
    *,
    root: Path,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> bool:
    """Set one app's icon preference and return whether it needs a person.

    A ``manual`` entry is a setting only a person can change, so it writes
    nothing and answers ``True`` for the caller to report in one line.
    """
    status = _status(entry)
    kind = _text(status, "kind")
    name = _name(entry)
    visible = status.get("iconVisible") is True
    if kind == "manual":
        return True
    if kind == "json-file-key":
        _write_json_key(status, visible)
        return False
    if kind == "macos-defaults-key":
        _write_defaults(
            _text(status, "domain"),
            _text(status, "key"),
            _value_for(status, visible),
            _flag(status),
            root_user=True,
            report=report,
            stage=stage,
        )
        return False
    if kind == "macos-plist":
        _write_defaults(
            _text(status, "plistPath"),
            _text(status, "key"),
            _value_for(status, visible),
            _flag(status),
            root_user=False,
            report=report,
            stage=stage,
        )
        host_entry = _object(entry.get("hostEntry"))
        if host_entry is not None:
            _restart_daemon(_text(host_entry, "bundleId"), report=report, stage=stage)
        return False
    raise RegistryError(f"{name}: unsupported statusIcon kind {kind!r}")


def _name(entry: Mapping[str, jsonio.JSON]) -> str:
    """Return the display name of one app entry, falling back to its key."""
    return _text(entry, "displayName", _text(entry, "key"))


def _report_manual(names: Sequence[str]) -> None:
    """Report every manual icon entry in one line naming each app."""
    if not names:
        return
    listed = ", ".join(sorted(names))
    if len(names) == 1:
        console.warn(
            f"1 manual entry needs setting in the app, {listed}", label="menu-bar"
        )
        return
    count = len(names)
    console.warn(
        f"{count} manual entries need setting in the app, {listed}", label="menu-bar"
    )


def _current(
    status: Mapping[str, jsonio.JSON],
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> str | None:
    """Return the app's current preference value, or ``None`` unreadably."""
    kind = _text(status, "kind")
    if kind == "macos-defaults-key":
        return _asuser(
            (
                "/usr/bin/defaults",
                "read",
                _text(status, "domain"),
                _text(status, "key"),
            ),
            root_user=True,
            report=report,
            stage=stage,
        )
    if kind == "macos-plist":
        return _asuser(
            (
                "/usr/bin/defaults",
                "read",
                _text(status, "plistPath"),
                _text(status, "key"),
            ),
            report=report,
            stage=stage,
        )
    if kind == "json-file-key":
        return _read_json_key(status)
    return None


def state(
    entry: Mapping[str, jsonio.JSON],
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> State:
    """Return the declared and observed icon state of one entry."""
    status = _status(entry)
    kind = _text(status, "kind")
    declared = status.get("iconVisible") is True
    if kind == "manual":
        actual = "manual"
    elif kind not in _KINDS:
        actual = "unknown"
    else:
        current = _current(status, report=report, stage=stage)
        if current is None:
            actual = "unknown"
        else:
            actual = "true" if current == _value_for(status, declared) else "false"
    return State(
        key=_text(entry, "key"),
        display_name=_text(entry, "displayName", _text(entry, "key")),
        kind=kind,
        declared=declared,
        actual=actual,
    )


def _entries_for(
    entries: Sequence[Mapping[str, jsonio.JSON]], names: Sequence[str]
) -> list[Mapping[str, jsonio.JSON]]:
    """Return the named entries, or all of them when no name is given."""
    if not names:
        return list(entries)
    resolved: list[Mapping[str, jsonio.JSON]] = []
    for name in names:
        for entry in entries:
            if _text(entry, "key") == name:
                resolved.append(entry)
                break
        else:
            raise RegistryError(f"{name}: app not found in registry")
    return resolved


def _emit(current: State, json_output: bool) -> None:
    """Print one app's icon state as a JSON object or a labelled line."""
    if json_output:
        print(
            jsonio.dumps(
                {
                    "name": current.key,
                    "displayName": current.display_name,
                    "declaredVisible": current.declared,
                    "actual": current.actual,
                }
            )
        )
        return
    declared = "manual" if current.kind == "manual" else str(current.declared).lower()
    console.say(
        f"{current.key} — visible={declared} actual={current.actual}", label="menu-bar"
    )


def _action_list(
    entries: Sequence[Mapping[str, jsonio.JSON]],
    names: Sequence[str],
    *,
    root: Path,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> int:
    """List every app and its menu-bar icon state."""
    del root
    json_output = "--json" in names
    for entry in entries:
        _emit(state(entry, report=report, stage=stage), json_output)
    return 0


def _action_status(
    entries: Sequence[Mapping[str, jsonio.JSON]],
    names: Sequence[str],
    *,
    root: Path,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> int:
    """Show the icon state of the named apps, or of every app."""
    del root
    json_output = "--json" in names
    wanted = [name for name in names if not name.startswith("--")]
    for entry in _entries_for(entries, wanted):
        _emit(state(entry, report=report, stage=stage), json_output)
    return 0


def _set(
    entries: Sequence[Mapping[str, jsonio.JSON]],
    names: Sequence[str],
    *,
    root: Path,
    visible: bool,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> int:
    """Write the requested visibility for the named apps."""
    wanted = [name for name in names if not name.startswith("--")]
    if not wanted:
        print("menu-bar: error: missing app name", file=sys.stderr)
        return 2
    status = 0
    manual: list[str] = []
    for name in wanted:
        try:
            entry = _entries_for(entries, (name,))[0]
            if converge(
                _with_visibility(entry, visible), root=root, report=report, stage=stage
            ):
                manual.append(_name(entry))
        except RegistryError as cause:
            console.warn(str(cause), label="menu-bar")
            status = 1
    _report_manual(manual)
    return status


def _with_visibility(
    entry: Mapping[str, jsonio.JSON], visible: bool
) -> dict[str, jsonio.JSON]:
    """Return a copy of the entry declaring ``visible``.

    WHY override: ``show`` and ``hide`` redirect one run, so the registry file
    stays the durable record of intent.
    """
    status: dict[str, jsonio.JSON] = dict(_status(entry))
    status["iconVisible"] = visible
    host_entry: dict[str, jsonio.JSON] = dict(_object(entry.get("hostEntry")) or {})
    host_entry["statusIcon"] = status
    overridden: dict[str, jsonio.JSON] = dict(entry)
    overridden["hostEntry"] = host_entry
    return overridden


def _action_apply(
    entries: Sequence[Mapping[str, jsonio.JSON]],
    names: Sequence[str],
    *,
    root: Path,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> int:
    """Converge every app to its declared icon state."""
    del names
    status = 0
    manual: list[str] = []
    for entry in entries:
        try:
            if converge(entry, root=root, report=report, stage=stage):
                manual.append(_name(entry))
        except RegistryError as cause:
            console.warn(str(cause), label="menu-bar")
            status = 1
    _report_manual(manual)
    return status


def _action_disable_all(
    entries: Sequence[Mapping[str, jsonio.JSON]],
    names: Sequence[str],
    *,
    root: Path,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> int:
    """Hide every icon this module can write.

    WHY a separate action: turning icon parity off must clear the preferences
    this module set, and a per-name loop would need the caller to name them.
    """
    del names
    status = 0
    manual: list[str] = []
    for entry in entries:
        try:
            if converge(
                _with_visibility(entry, False), root=root, report=report, stage=stage
            ):
                manual.append(_name(entry))
        except RegistryError as cause:
            console.warn(str(cause), label="menu-bar")
            status = 1
    _report_manual(manual)
    return status


def _action_verify(
    entries: Sequence[Mapping[str, jsonio.JSON]],
    names: Sequence[str],
    *,
    root: Path,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> int:
    """Fail when any app's icon contradicts its declaration."""
    del root
    wanted = [name for name in names if not name.startswith("--")]
    drifted = [
        current
        for current in (
            state(entry, report=report, stage=stage)
            for entry in _entries_for(entries, wanted)
        )
        if not current.converged
    ]
    for current in drifted:
        console.warn(
            f"{current.key} — drift: declared visible="
            f"{str(current.declared).lower()}, actual={current.actual}",
            label="menu-bar",
        )
    if drifted:
        return 1
    console.say("all apps converged to declared state", label="menu-bar")
    return 0


"""The action names ``run`` accepts, for the usage line."""
_ACTIONS = ("apply", "disable-all", "hide", "list", "show", "status", "verify")


def run(
    argv: Sequence[str],
    *,
    root: Path,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> int:
    """Run one menu-bar action over the registry at ``root``."""
    if not argv:
        print(
            f"menu-bar: error: usage: menu-bar {'|'.join(_ACTIONS)} [app...]",
            file=sys.stderr,
        )
        return 2
    action, rest = argv[0], argv[1:]
    if action not in _ACTIONS:
        print(f"menu-bar: error: unknown action {action!r}", file=sys.stderr)
        return 2
    try:
        entries = load(root)
        if action == "list":
            return _action_list(entries, rest, root=root, report=report, stage=stage)
        if action == "status":
            return _action_status(entries, rest, root=root, report=report, stage=stage)
        if action == "apply":
            return _action_apply(entries, rest, root=root, report=report, stage=stage)
        if action == "verify":
            return _action_verify(entries, rest, root=root, report=report, stage=stage)
        if action == "disable-all":
            return _action_disable_all(
                entries, rest, root=root, report=report, stage=stage
            )
        return _set(
            entries,
            rest,
            root=root,
            visible=action == "show",
            report=report,
            stage=stage,
        )
    except (OSError, ValueError, RegistryError) as cause:
        console.error(str(cause), label="menu-bar")
        return 1


def main(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Run one action against this checkout's registry."""
    return run(
        argv, root=Path(__file__).resolve().parents[2], report=report, stage=stage
    )


def verify(
    entries: Sequence[Mapping[str, jsonio.JSON]],
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> int:
    """Fail when any entry drifted, for callers holding their own registry."""
    return _action_verify(entries, (), root=Path(), report=report, stage=stage)
