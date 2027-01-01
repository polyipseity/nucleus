"""Converging the managed uv tool set."""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import cli as core_cli
from nucleus.core import jsonio, stream
from nucleus.core.cli import Parsed
from nucleus.core.jsonio import JSON
from nucleus_packages import console, locks

"""Public API of this module."""
__all__ = ("run",)

"""The label every line of this step carries."""
_LABEL = "uv"

"""The lockfile section holding the tool pins."""
_SECTION = "uv"

"""The shape a tool name must have before it reaches an install or uninstall argv."""
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")

"""One ``name vX.Y.Z`` line of ``uv tool list``."""
_LISTED = re.compile(
    r"^(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)[ \t]+v(?P<version>[0-9]\S*)"
)

"""The prefix that marks a pin taken from a node of ``src/flake.lock``."""
_FLAKE_PREFIX = "flake:"

"""The leading implementation-version key of one ``uv python list`` line."""
_INSTALLED_PYTHON = re.compile(r"^(?:cpython|pypy|graalpy|pyodide)-(\d+\.\d+)")

"""The most characters one failed child's diagnostic line may add to a message."""
_DIAGNOSTIC_LIMIT = 200


@dataclass(frozen=True, slots=True)
class Row:
    """One desired tool, as ``src/nucleus_packages/desired.json`` declares it."""

    python: str
    """The Python version the tool installs with, or ``""``."""
    extras: str
    """The extras the install spec carries, or ``""``."""
    pin: str
    """The pin source, ``flake:<node>`` or ``""`` for the lockfile's own pin."""


def run(parsed: Parsed) -> int:
    """Install the desired tools and uninstall the rest.

    Positional contract: ``<uv> <awk> <grep> <jq> <desired-json>``. ``awk``,
    ``grep``, and ``jq`` stay in the list so Nix keeps passing the same argv; the
    JSON documents are read here.
    """
    uv = core_cli.value(parsed, "uv")
    paths = locks.discover()
    document = locks.read(paths.lockfile)
    rows = _desired(core_cli.value(parsed, "desired-json"))
    _install_pythons(uv, rows)
    recorded = _recorded(uv)
    to_remove = [name for name in recorded if name not in rows]
    to_install = [name for name in rows if _needs_install(name, recorded, document)]
    _uninstall(uv, to_remove)
    _install(uv, to_install, rows, recorded, document, paths.flake_lock)
    if not to_install and not to_remove:
        console.say("all managed tools already converged — skipping", label=_LABEL)
    return 0


def _desired(document: str) -> dict[str, Row]:
    """Return the desired tools, keyed by name and in declaration order.

    A row is ``{"name": <PyPI project>, "python"?: <X.Y>, "extras"?: <extra>,
    "pin"?: "flake:<node>"}``, and an absent optional field means unset.
    """
    try:
        entries = locks.desired_entries(document)
    except (TypeError, ValueError) as error:
        console.error(
            f"could not parse the desired uv tool list: {error}", label=_LABEL
        )
    rows: dict[str, Row] = {}
    for entry in entries:
        name = locks.text(entry, "name")
        if not name:
            console.error(
                "the desired uv tool list names a tool without a name", label=_LABEL
            )
        rows[name] = Row(
            python=locks.text(entry, "python"),
            extras=locks.text(entry, "extras"),
            pin=locks.text(entry, "pin"),
        )
    return rows


def _install_pythons(uv: str, rows: Mapping[str, Row]) -> None:
    """Install each Python version a tool asks for, skipping one already present.

    WHY the install is hidden: uv emits a cosmetic "Failed to patch install
    name" warning on macOS 15+ when installing an older CPython, which changes
    nothing and is not a failure. A non-zero exit is still reported and fails the
    step.
    """
    versions: list[str] = []
    for row in rows.values():
        if row.python and row.python not in versions:
            versions.append(row.python)
    if not versions:
        return
    installed = _installed_pythons(uv)
    for version in versions:
        if version in installed:
            continue
        argv = (uv, "python", "install", version)
        completed = stream.run(
            argv,
            display=stream.Display.HIDDEN,
            label=_LABEL,
            reason=stream.HiddenReason.BACKGROUND,
            check=False,
        )
        if not completed.ok:
            detail = _last_stderr_line(completed.stderr)
            message = f"'{' '.join(argv)}' failed"
            if detail:
                message = f"{message}: {detail}"
            console.error(
                message,
                label=_LABEL,
                code=max(completed.returncode, 1),
            )


def _last_stderr_line(text: str) -> str:
    """Return the last non-empty stderr line, bounded to one readable length.

    WHY the last line: uv reports its own failure on the last non-empty stderr
    line, and the hidden install prints no other diagnostic.
    """
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return ""
    last = lines[-1]
    if len(last) <= _DIAGNOSTIC_LIMIT:
        return last
    return last[: _DIAGNOSTIC_LIMIT - 3] + "..."


def _installed_pythons(uv: str) -> set[str]:
    """Return the major.minor versions of every Python uv reports installed.

    WHY a failed listing reads as empty: the install that follows reports its own
    failure, so a probe that cannot answer does not hide a broken uv.
    """
    completed = stream.run(
        (uv, "python", "list", "--only-installed"),
        display=stream.Display.HIDDEN,
        label=_LABEL,
        reason=stream.HiddenReason.PROTOCOL,
        check=False,
    )
    versions: set[str] = set()
    if not completed.ok:
        return versions
    for line in completed.stdout.splitlines():
        found = _INSTALLED_PYTHON.match(line)
        if found is not None:
            versions.add(found.group(1))
    return versions


def _recorded(uv: str) -> dict[str, str]:
    """Return the installed tools ``uv tool list`` reports, keyed to their version.

    WHY a failed listing reads as empty: ``uv tool list`` answers non-zero before
    any tool environment exists, and an empty set simply installs the desired
    tools.
    """
    completed = stream.run(
        (uv, "tool", "list"),
        display=stream.Display.HIDDEN,
        label=_LABEL,
        reason=stream.HiddenReason.PROTOCOL,
        check=False,
    )
    recorded: dict[str, str] = {}
    for line in completed.stdout.splitlines():
        listed = _LISTED.match(line)
        if listed is not None:
            recorded[listed.group("name")] = listed.group("version")
    return recorded


def _needs_install(
    name: str, recorded: Mapping[str, str], document: JSON | None
) -> bool:
    """Return whether ``name`` is missing or drifted from its lockfile pin.

    WHY a repository pin compares its revision: a tool installed from a VCS
    revision records no comparable version, so convergence checks the presence
    of that revision alone.
    """
    if name not in recorded:
        return True
    version, _source, rev = locks.pin_fields(locks.pin(document, _SECTION, name))
    pin = version or rev
    return bool(pin) and recorded[name] != pin


def _uninstall(uv: str, names: Sequence[str]) -> None:
    """Uninstall every tool the desired list no longer names."""
    for name in names:
        if not _TOKEN.fullmatch(name):
            console.say(f"skipping invalid uninstall token '{name}'", label=_LABEL)
            continue
        console.say(f"uninstalling removed tool '{name}'", label=_LABEL)
        completed = stream.run(
            (uv, "tool", "uninstall", name),
            display=stream.Display.LIVE,
            label=_LABEL,
            check=False,
        )
        if not completed.ok:
            console.error(
                f"'{uv} tool uninstall {name}' failed",
                label=_LABEL,
                code=max(completed.returncode, 1),
            )


def _install(
    uv: str,
    names: Sequence[str],
    rows: Mapping[str, Row],
    recorded: Mapping[str, str],
    document: JSON | None,
    flake_lock: Path | None,
) -> None:
    """Install every tool that is absent or drifts from its pin."""
    for name in names:
        if not _TOKEN.fullmatch(name):
            console.say(f"skipping invalid install token '{name}'", label=_LABEL)
            continue
        row = rows[name]
        spec, reinstall = _spec(name, row, recorded, document, flake_lock)
        if row.extras:
            spec = _with_extras(name, spec, row.extras)
        arguments = [uv, "tool", "install", "--no-build"]
        if row.python:
            console.say(
                f"installing tool '{spec}' with Python {row.python}", label=_LABEL
            )
            arguments.extend(("--python", row.python))
        else:
            console.say(f"installing tool '{spec}'", label=_LABEL)
        if reinstall:
            arguments.append("--reinstall")
        arguments.append(spec)
        completed = stream.run(
            arguments,
            display=stream.Display.LIVE,
            label=_LABEL,
            check=False,
        )
        if not completed.ok:
            console.error(
                f"'{' '.join(arguments)}' failed",
                label=_LABEL,
                code=max(completed.returncode, 1),
            )


def _spec(
    name: str,
    row: Row,
    recorded: Mapping[str, str],
    document: JSON | None,
    flake_lock: Path | None,
) -> tuple[str, bool]:
    """Return the install spec for ``name`` and whether it must be reinstalled."""
    if row.pin.startswith(_FLAKE_PREFIX):
        return (f"{name} @ {_flake_ref(name, row.pin, flake_lock)}", False)
    if row.pin:
        console.error(f"unknown pin source '{row.pin}' for {name}", label=_LABEL)
    version, source, rev = locks.pin_fields(locks.pin(document, _SECTION, name))
    if version:
        return (f"{name}=={version}", name in recorded)
    if source and rev:
        return (f"{name} @ git+{source}@{rev}", name in recorded)
    return (name, False)


def _flake_ref(name: str, pin: str, flake_lock: Path | None) -> str:
    """Return the git reference the ``flake:<node>`` pin resolves to.

    WHY the flake lock rather than the consolidated one: ``flake.lock`` is the
    authoritative record of a ``flake:<node>`` revision, so the revision is never
    duplicated into ``lockfile.json``.
    """
    if flake_lock is None:
        console.error(
            f"cannot resolve '{pin}' for {name}: src/flake.lock not found",
            label=_LABEL,
        )
    node = pin.removeprefix(_FLAKE_PREFIX)
    locked = _locked(flake_lock, node)
    revision = locked.get("rev")
    if not isinstance(revision, str):
        console.error(
            f"pin '{pin}' for {name} does not resolve to a locked revision in "
            "src/flake.lock",
            label=_LABEL,
        )
    if locked.get("type") == "github":
        owner = locked.get("owner")
        repository = locked.get("repo")
        return f"git+https://github.com/{owner}/{repository}@{revision}"
    url = locked.get("url")
    if isinstance(url, str) and url:
        return f"git+{url}@{revision}"
    console.error(
        f"pin '{pin}' for {name} does not resolve to a locked revision in "
        "src/flake.lock",
        label=_LABEL,
    )


def _locked(flake_lock: Path, node: str) -> dict[str, JSON]:
    """Return the ``locked`` object of ``node`` in the flake lock."""
    try:
        document = locks.object_of(jsonio.read(flake_lock))
    except (OSError, ValueError) as error:
        console.error(f"could not read {flake_lock}: {error}", label=_LABEL)
    nodes = locks.object_of(document.get("nodes")) if document is not None else None
    entry = locks.object_of(nodes.get(node)) if nodes is not None else None
    locked = entry.get("locked") if entry is not None else None
    return locks.object_of(locked) or {}


def _with_extras(name: str, spec: str, extras: str) -> str:
    """Return ``spec`` with pip-style ``extras`` attached.

    WHY extras sit on the name: PEP 508 puts them directly after the
    distribution name, so ``toolkit==1.2.0`` becomes ``toolkit[cli]==1.2.0`` and
    ``toolkit @ git+...`` becomes ``toolkit[cli] @ git+...``. Appending them to
    the whole spec would produce ``toolkit==1.2.0[cli]`` and every pinned tool
    with extras would fail to install.
    """
    if spec.startswith(name):
        return f"{name}[{extras}]{spec[len(name) :]}"
    return f"{spec}[{extras}]"
