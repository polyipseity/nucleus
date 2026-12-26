"""The pinned superpowers plugin checkout and the two links onto it.

This module reads ``cursor.superpowers`` from the lockfile, converges a detached
checkout at the pinned revision, and links the plugin into Pi and opencode so
an edit in the checkout reaches both tools.

The revision is never guessed: a checkout that does not land on the pinned
revision is a hard error, because the lockfile is what makes the plugin's
content reproducible.
"""

import os
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

from nucleus.core import jsonio, output, process, stream
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level
from nucleus_windows import managed_paths, small

"""Public API of this module."""
__all__ = ("SuperpowersError", "converge")

"""The command every reported line carries."""
_LABEL = "superpowers"

"""The lockfile the pinned revision comes from, relative to the repository root."""
_LOCKFILE = Path("src", "lockfiles", "lockfile.json")

"""The lockfile's revision record, without which no checkout is reproducible."""
_REVISION = ("cursor", "superpowers")

"""The checkout's path inside the USER root, split so it joins on any host."""
_CHECKOUT: tuple[str, ...] = ("plugins", "superpowers")

"""The two links, each with the path inside the checkout it points at."""
_LINKS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (
        (".pi", "agent", "extensions", "superpowers.ts"),
        (".pi", "extensions", "superpowers.ts"),
    ),
    (
        (".opencode", "plugins", "superpowers"),
        (".opencode", "plugins", "superpowers.js"),
    ),
)

"""A link's kind, so the error names the path that already exists."""
_Kind = Literal["link", "checkout"]


class SuperpowersError(RuntimeError):
    """The plugin could not be converged, and the apply step has to stop."""


@dataclass(frozen=True, slots=True)
class _Pin:
    """The source and revision the lockfile pins."""

    source: str
    """The repository the checkout is cloned from."""

    rev: str
    """The revision the checkout is detached at."""


@dataclass(frozen=True, slots=True)
class _Effects:
    """Every side effect the convergence needs, named once."""

    clone: Callable[[str, Path], process.Completed]
    """Clone ``source`` into the checkout directory."""

    checkout: Callable[[Path, str], process.Completed]
    """Detach the checkout at a revision."""

    fetch: Callable[[Path], process.Completed]
    """Fetch the checkout's origin."""

    head: Callable[[Path], str | None]
    """Return the checkout's current revision, or ``None`` when it is no checkout."""

    link: Callable[[Path, Path], None]
    """Create the symlink at the first path pointing at the second."""

    link_state: Callable[[Path], _Kind | None]
    """Answer what occupies a link path, so a foreign path is never replaced."""

    remove: Callable[[Path], None]
    """Remove the path."""

    remove_protection: Callable[[str, Path], None]
    """Clear the delete protection before a managed link is replaced."""

    set_protection: Callable[[str, Path], None]
    """Apply the delete protection after a managed link is created."""


def converge(
    repo_root: Path,
    *,
    enabled: bool,
    environ: Mapping[str, str] | None = None,
    effects: _Effects | None = None,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Converge the pinned superpowers plugin and its two links.

    ``enabled`` false removes the two managed links and the checkout, leaving a
    path that is not a managed link in place and reporting it.

    Raises:
        SuperpowersError: When the lockfile lacks the pin, git is unavailable, a
            link path holds something that is not a managed symlink, or the
            checkout cannot be converged to the pinned revision.
    """
    applied = (
        _default_effects(report=report, stage=stage) if effects is None else effects
    )
    pin = _pin(repo_root)
    checkout = managed_paths.host_path(
        managed_paths.user_root(_environ(environ))
    ).joinpath(*_CHECKOUT)
    pi_link = _home(environ) / Path(*_LINKS[0][0])
    opencode_link = _home(environ) / Path(*_LINKS[1][0])

    if not enabled:
        _disable((pi_link, opencode_link), checkout, applied)
        return

    _require_checkout(checkout, applied)
    _converge_checkout(pin, checkout, applied)
    _link(pi_link, checkout.joinpath(*_LINKS[0][1]), applied)
    _link(opencode_link, checkout.joinpath(*_LINKS[1][1]), applied)


def _default_effects(
    *, report: stream.Report | None = None, stage: str = "rebuild"
) -> _Effects:
    """Return the effects bound to the real filesystem, git, and ACL pair."""
    return _Effects(
        clone=lambda source, target: stream.run(
            ("git", "clone", "--quiet", source, str(target)),
            display=stream.Display.LIVE,
            label=_LABEL,
            check=True,
            report=report,
            stage=stage,
        ),
        checkout=lambda target, rev: stream.run(
            ("git", "-C", str(target), "checkout", "--quiet", "--detach", rev),
            display=stream.Display.LIVE,
            label=_LABEL,
            check=True,
            report=report,
            stage=stage,
        ),
        fetch=lambda target: stream.run(
            ("git", "-C", str(target), "fetch", "--quiet", "origin"),
            display=stream.Display.LIVE,
            label=_LABEL,
            check=True,
            report=report,
            stage=stage,
        ),
        head=lambda *args, **kwargs: _git_head(
            *args, **kwargs, report=report, stage=stage
        ),
        link=lambda target, source: target.symlink_to(source),
        link_state=_link_state,
        remove=_remove,
        remove_protection=lambda *args, **kwargs: small.remove_delete_protection(
            *args, **kwargs, report=report, stage=stage
        ),
        set_protection=lambda *args, **kwargs: small.set_delete_protection(
            *args, **kwargs, report=report, stage=stage
        ),
    )


def _environ(environ: Mapping[str, str] | None) -> Mapping[str, str]:
    """Return ``environ``, defaulting to this process's environment."""
    return os.environ if environ is None else environ


def _home(environ: Mapping[str, str] | None) -> Path:
    """Return the profile directory the two link paths hang below."""
    profile = _environ(environ).get("HOME") or _environ(environ).get("USERPROFILE")
    if not bool(profile):
        raise SuperpowersError(
            "neither HOME nor USERPROFILE names the profile directory"
        )
    return Path(profile)


def _pin(repo_root: Path) -> _Pin:
    """Return the lockfile's pinned source and revision.

    Raises:
        SuperpowersError: When the lockfile is missing, carries no
            ``cursor.superpowers`` record, or leaves either field blank.
    """
    lockfile = repo_root / _LOCKFILE
    if not lockfile.exists():
        raise SuperpowersError(f"lockfile not found at {lockfile}")
    document = jsonio.read(lockfile)
    if not isinstance(document, Mapping):
        raise SuperpowersError(f"lockfile is not an object: {lockfile}")
    node: JSON = cast("Mapping[str, JSON]", document)
    for key in _REVISION:
        node = _child(node, key, lockfile)
    record = cast("Mapping[str, JSON]", node)
    source = record.get("source")
    rev = record.get("rev")
    if not isinstance(source, str) or not source.strip():
        raise SuperpowersError("cursor.superpowers must declare source")
    if not isinstance(rev, str) or not rev.strip():
        raise SuperpowersError("cursor.superpowers must declare rev")
    return _Pin(source=source, rev=rev)


def _child(node: JSON, key: str, lockfile: Path) -> JSON:
    """Return ``node``'s value at ``key``.

    Raises:
        SuperpowersError: When the record is absent, naming the path searched.
    """
    if not isinstance(node, Mapping):
        raise SuperpowersError(
            f"lockfile must declare {'.'.join(_REVISION)} in {lockfile}"
        )
    inner = cast("Mapping[str, JSON]", node).get(key)
    if inner is None:
        raise SuperpowersError(
            f"lockfile must declare {'.'.join(_REVISION)} in {lockfile}"
        )
    return inner


def _require_checkout(checkout: Path, effects: _Effects) -> None:
    """Fail when ``checkout`` exists as something that is not a git checkout.

    Raises:
        SuperpowersError: When the directory exists without a ``.git`` entry, so
            a clone never collides with an unrelated tree.
    """
    if checkout.exists() and not (checkout / ".git").exists():
        raise SuperpowersError(
            f"{checkout} exists but is not a git checkout; remove it and re-run apply"
        )


def _converge_checkout(pin: _Pin, checkout: Path, effects: _Effects) -> None:
    """Converge ``checkout`` to ``pin``.

    Raises:
        SuperpowersError: When git fails, or the checkout does not land on the
            pinned revision, which would make the plugin's content unreproducible.
    """
    current = effects.head(checkout) if (checkout / ".git").exists() else None
    if current == pin.rev:
        _report(Level.NOTICE, f"plugin already at {pin.rev}; skipping fetch")
        return
    if current is None:
        checkout.parent.mkdir(parents=True, exist_ok=True)
        _expect(effects.clone(pin.source, checkout), f"git clone {pin.source}")
    else:
        _expect(effects.fetch(checkout), f"git fetch origin in {checkout}")
    _expect(effects.checkout(checkout, pin.rev), f"git checkout {pin.rev}")
    verified = effects.head(checkout)
    if verified != pin.rev:
        raise SuperpowersError(
            f"checkout is not at the pinned revision {pin.rev}: got {verified}"
        )
    _report(Level.NOTICE, f"plugin checkout converged at {pin.rev}")


def _expect(completed: process.Completed, what: str) -> None:
    """Raise when ``what`` failed.

    Raises:
        SuperpowersError: When the command did not exit zero.
    """
    if not completed.ok:
        raise SuperpowersError(f"{what} failed (exit {completed.returncode})")


def _link(target: Path, source: Path, effects: _Effects) -> None:
    """Point ``target`` at ``source``, creating the managed symlink it is.

    Raises:
        SuperpowersError: When ``target`` is occupied by something that is not a
            managed symlink, which would discard a foreign path.
    """
    state = effects.link_state(target)
    if state is not None and state != "link":
        raise SuperpowersError(
            f"{target} exists and is not a managed symlink; refusing to overwrite it"
        )
    if target.is_symlink() and target.resolve() == source.resolve():
        return
    if target.is_symlink():
        effects.remove_protection(_LABEL, target)
        effects.remove(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    effects.link(target, source)
    effects.set_protection(_LABEL, target)
    _report(Level.NOTICE, f"linked {target} -> {source}")


def _disable(links: Sequence[Path], checkout: Path, effects: _Effects) -> None:
    """Remove the managed links and the checkout, leaving foreign paths alone."""
    for link in links:
        state = effects.link_state(link)
        if state == "checkout":
            _report(
                Level.WARNING,
                f"{link} is not a managed symlink; leaving it in place",
            )
            continue
        if state is None:
            continue
        effects.remove_protection(_LABEL, link)
        effects.remove(link)
        _report(Level.NOTICE, f"removed managed link {link}")
    if (checkout / ".git").exists():
        effects.remove(checkout)
        _report(Level.NOTICE, f"removed managed checkout {checkout}")


def _link_state(path: Path) -> _Kind | None:
    """Answer what occupies ``path``, or ``None`` when nothing does."""
    if path.is_symlink():
        return "link"
    return "checkout" if path.exists() else None


def _remove(path: Path) -> None:
    """Remove ``path`` and, for a directory, everything below it."""
    if path.is_dir() and not path.is_symlink():
        for child in path.iterdir():
            _remove(child)
        path.rmdir()
        return
    path.unlink()


def _git_head(
    checkout: Path, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> str | None:
    """Return the checkout's current revision, or ``None`` when git says nothing."""
    result = stream.run(
        ("git", "-C", str(checkout), "rev-parse", "HEAD"),
        display=stream.Display.LIVE,
        label=_LABEL,
        out=sys.stderr,
        err=sys.stderr,
        check=False,
        report=report,
        stage=stage,
    )
    if not result.ok:
        return None
    first = result.stdout.strip().splitlines()
    return first[0].strip() if first else None


def _report(level: Level | None, message: str) -> None:
    """Write one console line for ``message``."""
    output.emit(
        _LABEL,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
