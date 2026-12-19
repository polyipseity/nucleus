"""Deploy the single ``nucleus`` command shim into the managed bin directory.

The manifest ``src/modules/completions/nucleus-apps.json`` lists the one
``nucleus`` app binary. The shim re-resolves the checkout from
``%NUCLEUS_REPO_ROOT%`` at run time, so it survives the checkout moving, and
runs the same Python store dispatch as the Nix wrapper in ``src/flake.nix``.

The shim is owned when the manifest declares ``nucleus`` and the checkout
carries ``src/nucleus/__init__.py``. When disabled, only the owned
``nucleus.cmd`` is removed, without a sweep. When enabled, every old
``nucleus-*.cmd`` shim is swept so only the one binary remains, while unrelated
files in the directory stay untouched.

Every filesystem effect and the interpreter lookup are parameters, so the tests
converge a temporary tree on any host. The shim text is written and compared
with newline translation off, because the original compared the exact CRLF text
``Set-Content`` wrote and would otherwise rewrite the shim on every apply.
"""

import os
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import fs, jsonio, output
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level
from nucleus_windows import managed_paths

"""Public API of this module."""
__all__ = ("converge",)

"""The command name every reported line carries, as the original's label did."""
_COMMAND = "nucleus-apps"

"""The manifest that lists the app binaries, below the checkout."""
_MANIFEST = Path("src", "modules", "completions", "nucleus-apps.json")

"""The manifest key that holds the app binary names."""
_COMMANDS = "commands"

"""The app binary this module owns."""
_APP = "nucleus"

"""The suffix every shim carries."""
_SUFFIX = ".cmd"

"""The prefix that marks an old per-command shim for the sweep."""
_STALE_PREFIX = "nucleus-"

"""The prefix and suffix the stale-shim sweep matches, case-folded."""
_SWEEP_FOLDED = (_STALE_PREFIX.casefold(), _SUFFIX.casefold())

"""The file that makes the checkout own the single shim."""
_PACKAGE_ENTRY = Path("src", "nucleus", "__init__.py")

"""The first line every shim carries."""
_SHIM_HEADER = "@echo off"

"""The line terminator the original wrote, CRLF on every host."""
_NEWLINE = "\r\n"


class _ShimError(Exception):
    """A manifest whose shape leaves the owned shim unknowable."""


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
    """Return every candidate per-command shim directly below ``shim_dir``, sorted.

    WHY a case-folded match instead of a glob: PowerShell's ``-Filter`` ignores
    case, and a POSIX test host's glob does not.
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
    """Converge the owned shim in ``shim_dir``, answering the paths changed.

    ``enabled`` false removes the owned ``nucleus.cmd`` and starts no sweep.
    ``environ`` supplies the profile the harness interpreter resolves below and
    defaults to this process's environment.

    A failure is reported at warning level rather than raised: the original
    wrapped its whole body in one ``catch`` that warned, so a refused
    convergence left the apply that called it running, and the paths already
    changed are still answered.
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
        if owned:
            # WHY resolved before the write: an undefined USER root is a failure
            # of the step, so it must not depend on whether the shim needed
            # rewriting.
            interpreter = effects.python_exe(effective)
            shim = shim_dir / f"{_APP}{_SUFFIX}"
            body = _body(interpreter)
            if not (effects.exists(shim) and effects.read_text(shim) == body):
                effects.write_text(shim, body)
                _report(Level.NOTICE, f"wrote {shim}")
                changed.append(shim)
        changed.extend(_sweep(shim_dir, effects))
    except (OSError, ValueError, _ShimError, managed_paths.ManagedPathError) as error:
        _report(Level.WARNING, f"failed: {error}")
    return tuple(changed)


def _owned(repo_root: Path, effects: _Effects) -> bool:
    """Answer whether the checkout owns the single ``nucleus`` shim.

    The manifest must declare ``nucleus`` and the checkout must carry
    ``src/nucleus/__init__.py``. An absent manifest is a warning, and the false
    result then makes the enabled sweep treat every old per-command shim as
    stale.

    Raises:
        _ShimError: When the manifest is malformed, so an unreadable document
            never reads as an empty one.
    """
    manifest = repo_root / _MANIFEST
    if not effects.exists(manifest):
        _report(Level.WARNING, f"manifest not found: {manifest}")
        return False
    if _APP not in _declared(manifest, effects):
        return False
    return effects.exists(repo_root / _PACKAGE_ENTRY)


def _declared(manifest: Path, effects: _Effects) -> tuple[str, ...]:
    """Return the app names ``manifest`` declares, in the manifest's order.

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


def _dispatch() -> str:
    """Return the import-and-dispatch body the Nix wrapper also runs.

    WHY the import-root argument: the checkout carries no installed-distribution
    metadata for the entry-point lookup, so the shim hands its own ``src`` to
    ``sys.path`` before importing the store dispatch module.
    """
    return (
        "import sys; "
        "sys.path.insert(0, sys.argv[1]); "
        "from nucleus import Invocation; "
        "from nucleus.store import main; "
        "raise SystemExit(main(Invocation('nucleus', tuple(sys.argv[2:]), "
        "frozenset(), {})))"
    )


def _body(python_exe: str) -> str:
    """Return the shim's text: the header line, then the command, both CRLF-ended."""
    command = f'"{python_exe}" -c "{_dispatch()}" "%NUCLEUS_REPO_ROOT%\\src" %*'
    return f"{_SHIM_HEADER}{_NEWLINE}{command}{_NEWLINE}"


def _removed(owned: bool, shim_dir: Path, effects: _Effects) -> list[Path]:
    """Remove the owned ``nucleus.cmd``, answering the paths removed."""
    if not owned:
        return []
    shim = shim_dir / f"{_APP}{_SUFFIX}"
    if not effects.exists(shim):
        return []
    effects.unlink(shim)
    _report(Level.NOTICE, f"removed {shim}")
    return [shim]


def _sweep(shim_dir: Path, effects: _Effects) -> list[Path]:
    """Remove every other owned-looking shim, leaving the kept ``nucleus.cmd``.

    WHY the case folding: the original matched owned shim names with
    ``-match``, which ignores case, so a shim differing only in case is still
    swept.
    """
    kept = f"{_APP}{_SUFFIX}".casefold()
    removed: list[Path] = []
    for shim in effects.list_shims(shim_dir):
        if shim.name.casefold() == kept:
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
