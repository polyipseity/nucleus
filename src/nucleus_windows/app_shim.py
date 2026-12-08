"""Deploy the ``nucleus-*`` command shims into the managed bin directory.

The PowerShell original, ``Sync-NucleusAppShim.ps1``, read
``src/modules/completions/nucleus-apps.json`` and wrote
``<managed bin>\\nucleus-<name>.cmd`` for every command the repository
implements. Each shim re-resolves the checkout from ``%NUCLEUS_REPO_ROOT%`` at
run time, so a shim survives the checkout moving.

A command is owned when it has an implementation, and there are two kinds:

- ``scripts\\<name>.ps1`` exists: the shim runs that twin with ``pwsh -File``.
- ``src\\nucleus_<name>\\__init__.py`` exists: the shim runs the managed harness
  interpreter with the same dispatch body as the Nix wrapper in
  ``src/flake.nix``. A ported command deletes its PowerShell twin, so its
  Python package is the only implementation left to detect.

Commands with neither are skipped by file presence, not by a hand-kept list.
When disabled, only the shims for commands the repository still implements are
removed, exactly as the original returned before its stale sweep.

Every filesystem effect and the interpreter lookup are parameters, so the tests
converge a temporary tree on any host. The shim text is written and compared
with newline translation off, because the original compared the exact CRLF text
``Set-Content`` wrote and would otherwise rewrite every shim on every apply.
"""

import os
import re
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

from nucleus.core import fs, jsonio, output
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level
from nucleus_windows import managed_paths

"""Public API of this module."""
__all__ = ("converge",)

"""The command name every reported line carries, as the original's label did."""
_COMMAND = "nucleus-apps"

"""The manifest that lists every command, below the checkout."""
_MANIFEST = Path("src", "modules", "completions", "nucleus-apps.json")

"""The manifest key that holds the command names."""
_COMMANDS = "commands"

"""The prefix that makes a shim one this module owns."""
_PREFIX = "nucleus-"

"""The suffix every shim carries."""
_SUFFIX = ".cmd"

"""The prefix and suffix the stale-shim sweep matches, case-folded."""
_SWEEP_FOLDED = (_PREFIX.casefold(), _SUFFIX.casefold())

"""A shim file name, capturing the command name it is for.

WHY ``IGNORECASE``: the original matched with ``-match``, which is
case-insensitive, so a shim whose name differs only in case is still one it owns.
"""
_SHIM_NAME = re.compile(rf"^{_PREFIX}(.+){re.escape(_SUFFIX)}$", re.IGNORECASE)

"""The directory below the checkout that holds the PowerShell twins."""
_SCRIPT_DIR = Path("scripts")

"""The directory below the checkout that holds the Python command packages."""
_PACKAGE_DIR = Path("src")

"""The file that makes a directory a command's Python package."""
_PACKAGE_ENTRY = "__init__.py"

"""The first line every shim carries."""
_SHIM_HEADER = "@echo off"

"""The line terminator the original wrote, CRLF on every host."""
_NEWLINE = "\r\n"


"""How a declared command is implemented, which decides the shim body."""
type _Kind = Literal["python", "script"]


class _ShimError(Exception):
    """A manifest whose shape leaves the owned commands unknowable."""


@dataclass(frozen=True, slots=True)
class _Effects:
    """The effects one convergence makes, so a test owns every one of them."""

    exists: Callable[[Path], bool]
    """Answer whether a path exists, as ``Test-Path`` did."""

    ensure_dir: Callable[[Path], None]
    """Create a directory and any missing parent."""

    list_shims: Callable[[Path], tuple[Path, ...]]
    """List the candidate shims directly below a directory."""

    python_exe: Callable[[Mapping[str, str]], str]
    """Return the harness interpreter a Python shim dispatches through."""

    read_text: Callable[[Path], str]
    """Return a file's text without newline translation."""

    unlink: Callable[[Path], None]
    """Remove one file."""

    write_text: Callable[[Path, str], None]
    """Write one file's text without newline translation."""


def _exists(path: Path) -> bool:
    """Answer whether ``path`` exists, as ``Test-Path -LiteralPath`` did."""
    return path.exists()


def _read_text(path: Path) -> str:
    """Return the text of ``path`` with no newline translation, so CRLF survives."""
    return path.read_text(encoding="utf-8", newline="")


def _write_text(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` with no newline translation, keeping CRLF exact."""
    path.write_text(text, encoding="utf-8", newline="")


def _unlink(path: Path) -> None:
    """Remove ``path``."""
    path.unlink()


def _list_shims(shim_dir: Path) -> tuple[Path, ...]:
    """Return every candidate shim directly below ``shim_dir``, sorted by name.

    WHY a case-folded match instead of a glob: the original filtered with
    ``-Filter``, which ignores case, and a POSIX test host's glob does not.
    WHY a directory that cannot be listed answers nothing: the original swept
    with ``-ErrorAction SilentlyContinue``, so a listing failure removed no shim
    instead of ending the sweep.
    """
    prefix, suffix = _SWEEP_FOLDED
    try:
        candidates = sorted(path for path in shim_dir.iterdir() if path.is_file())
    except OSError:
        return ()
    return tuple(
        path
        for path in candidates
        if path.name.casefold().startswith(prefix)
        and path.name.casefold().endswith(suffix)
    )


def converge(
    shim_dir: Path,
    repo_root: Path,
    *,
    enabled: bool,
    environ: Mapping[str, str] | None = None,
    exists: Callable[[Path], bool] = _exists,
    ensure_dir: Callable[[Path], None] = fs.ensure_dir,
    list_shims: Callable[[Path], tuple[Path, ...]] = _list_shims,
    python_exe: Callable[[Mapping[str, str]], str] = managed_paths.harness_python_exe,
    read_text: Callable[[Path], str] = _read_text,
    unlink: Callable[[Path], None] = _unlink,
    write_text: Callable[[Path, str], None] = _write_text,
) -> tuple[Path, ...]:
    """Converge every owned shim in ``shim_dir``, answering the paths changed.

    ``enabled`` false removes the shim of each command the repository still
    implements, and starts no stale sweep, as the original returned first.
    ``environ`` supplies the profile the harness interpreter resolves below and
    defaults to this process's environment.

    A failure is reported at warning level rather than raised: the original
    wrapped its whole body in one ``catch`` that warned, so a refusal here left
    the apply that called it running, and the paths already changed are still
    answered.
    """
    effects = _Effects(
        exists=exists,
        ensure_dir=ensure_dir,
        list_shims=list_shims,
        python_exe=python_exe,
        read_text=read_text,
        unlink=unlink,
        write_text=write_text,
    )
    effective = os.environ if environ is None else environ
    changed: list[Path] = []
    try:
        effects.ensure_dir(shim_dir)
        owned = _owned(repo_root, effects)
        if not enabled:
            return tuple(_removed(owned, shim_dir, effects))
        # WHY resolved once before the loop: an undefined USER root is a failure
        # of the step, so it must not depend on whether a shim needed rewriting.
        interpreter = (
            effects.python_exe(effective) if "python" in owned.values() else ""
        )
        for name, kind in owned.items():
            shim = shim_dir / f"{_PREFIX}{name}{_SUFFIX}"
            body = _body(kind, name, interpreter)
            if effects.exists(shim) and effects.read_text(shim) == body:
                continue
            effects.write_text(shim, body)
            _report(Level.NOTICE, f"wrote {shim}")
            changed.append(shim)
        changed.extend(_sweep(owned, shim_dir, effects))
    except (OSError, ValueError, _ShimError, managed_paths.ManagedPathError) as error:
        _report(Level.WARNING, f"failed: {error}")
    return tuple(changed)


def _owned(repo_root: Path, effects: _Effects) -> dict[str, _Kind]:
    """Return the commands the checkout implements, keyed to their kind.

    A declared command with neither implementation is skipped by file presence,
    which is why no list of names is kept here. An absent manifest is a warning,
    and the empty result then makes the enabled sweep treat every existing shim
    as stale, exactly as the original's empty table did.
    """
    manifest = repo_root / _MANIFEST
    if not effects.exists(manifest):
        _report(Level.WARNING, f"manifest not found: {manifest}")
        return {}
    owned: dict[str, _Kind] = {}
    for name in _declared(manifest, effects):
        if effects.exists(repo_root / _SCRIPT_DIR / f"{name}.ps1"):
            owned[name] = "script"
        elif effects.exists(repo_root / _PACKAGE_DIR / _package(name) / _PACKAGE_ENTRY):
            owned[name] = "python"
    return owned


def _declared(manifest: Path, effects: _Effects) -> tuple[str, ...]:
    """Return the command names ``manifest`` declares, in the manifest's order.

    Raises:
        _ShimError: When the document is no object, declares no command list, or
            names an entry that is no string, so a malformed manifest never
            reads as an empty one.
    """
    document = jsonio.loads(effects.read_text(manifest), source=str(manifest))
    if not isinstance(document, dict):
        raise _ShimError(f"manifest is not an object: {manifest}")
    declared = cast("Mapping[str, JSON]", document).get(_COMMANDS)
    if not isinstance(declared, list):
        raise _ShimError(f"manifest declares no {_COMMANDS} list: {manifest}")
    names: list[str] = []
    for entry in cast("list[JSON]", declared):
        if not isinstance(entry, str) or not entry:
            raise _ShimError(f"manifest declares a name that is no string: {entry!r}")
        names.append(entry)
    return tuple(names)


def _package(name: str) -> str:
    """Return the package directory a command name maps to.

    WHY the underscore: a Python package name cannot carry a hyphen, so a
    hyphenated command name maps to an underscored package directory.
    """
    return f"nucleus_{name.replace('-', '_')}"


def _dispatch(name: str) -> str:
    """Return the import-and-dispatch body the Nix wrapper also runs.

    WHY the import-root argument: the checkout carries no installed-distribution
    metadata for the entry-point lookup, so the shim hands its own ``src`` to
    ``sys.path`` before importing the command module.
    """
    return (
        "import sys; "
        "sys.path.insert(0, sys.argv[1]); "
        "from nucleus import Invocation; "
        f"from {_package(name)} import main; "
        f"raise SystemExit(main(Invocation('{name}', tuple(sys.argv[2:]), "
        "frozenset(), {})))"
    )


def _body(kind: _Kind, name: str, python_exe: str) -> str:
    """Return one shim's text: the header line, then the command, both CRLF-ended."""
    if kind == "python":
        command = f'"{python_exe}" -c "{_dispatch(name)}" "%NUCLEUS_REPO_ROOT%\\src" %*'
    else:
        command = f'pwsh -NoProfile -File "%NUCLEUS_REPO_ROOT%\\scripts\\{name}.ps1" %*'
    return f"{_SHIM_HEADER}{_NEWLINE}{command}{_NEWLINE}"


def _removed(
    owned: Mapping[str, _Kind], shim_dir: Path, effects: _Effects
) -> list[Path]:
    """Remove the shim of every owned command, answering the paths removed."""
    removed: list[Path] = []
    for name in owned:
        shim = shim_dir / f"{_PREFIX}{name}{_SUFFIX}"
        if not effects.exists(shim):
            continue
        effects.unlink(shim)
        _report(Level.NOTICE, f"removed {shim}")
        removed.append(shim)
    return removed


def _sweep(owned: Mapping[str, _Kind], shim_dir: Path, effects: _Effects) -> list[Path]:
    """Remove the owned shims of commands the checkout no longer implements.

    WHY the case folding: the original asked a PowerShell hashtable, which is
    case-insensitive, so a shim differing from a declared name only in case was
    kept rather than swept.
    """
    kept = {name.casefold() for name in owned}
    removed: list[Path] = []
    for shim in effects.list_shims(shim_dir):
        matched = _SHIM_NAME.match(shim.name)
        if matched is None or matched.group(1).casefold() in kept:
            continue
        effects.unlink(shim)
        _report(Level.NOTICE, f"removed stale {shim}")
        removed.append(shim)
    return removed


def _report(level: Level | None, message: str) -> None:
    """Write one console line for ``message`` under this module's label.

    The original wrapped each message in ``[$label]`` on top of the prefix its
    output helper added; every ported twin here reports its label once, as the
    command name, so this does the same.
    """
    output.emit(
        _COMMAND,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
