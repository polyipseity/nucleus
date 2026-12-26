"""The two owners of ``~/.agents/skills``: committed skills and fetched ones.

The directory is split by provenance. :func:`committed_skills` links each
committed skill from the agents overlay, leaving a real directory alone because
it could be a fetched download or user data. :func:`clawhub_skills` installs the
slugs its manifest lists and removes the ones it no longer does, keyed on the
``.clawhub/origin.json`` marker so a directory it did not create survives.

They ship together because they share the directory: a slug that a committed
link occupies is skipped with a warning rather than fought over.

Both run on every host. Delete protection is the one host difference: the
default binds :func:`nucleus.core.symlinks.protect_symlink`, which sets ``uchg``
on Darwin and does nothing on Linux, and the Windows caller binds its ``icacls``
ACL pair instead. Fetched skills need none of it: they are marked read-only,
which is the POSIX protection, and that mode is what ClawHub overwrites.
"""

import os
import stat
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

from nucleus.core import jsonio, output, process, stream, symlinks, user_overlay
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = (
    "ClawHubError",
    "Effects",
    "SkillsError",
    "clawhub_skills",
    "committed_skills",
    "default_effects",
    "manifest_path",
    "skills_dir",
)

"""The command the committed-skill lines carry."""
_SKILLS_LABEL = "skills"

"""The command the fetched-skill lines carry."""
_CLAWHUB_LABEL = "clawhub-skills"

"""The config directory the committed skills are resolved from."""
_AGENTS = "agents"

"""The overlay entry the committed skills live under."""
_SKILLS_ENTRY = "skills"

"""The manifest naming the fetched slugs, relative to the user's config entry."""
_CLAWHUB_MANIFEST = "clawhub-skills.json"

"""The marker a fetched directory carries, and the only proof clawhub made it."""
_ORIGIN_MARKER = Path(".clawhub", "origin.json")

"""The ``.agents`` directory below the profile, split so it joins on any host."""
_AGENTS_DIR: tuple[str, ...] = (".agents",)

"""The skills directory below ``.agents``."""
_SKILLS_DIR = "skills"


class SkillsError(RuntimeError):
    """The committed skills could not be converged, so the apply step stops."""


class ClawHubError(RuntimeError):
    """A fetched skill could not be installed, so the apply step stops."""


@dataclass(frozen=True, slots=True)
class Effects:
    """Every side effect either convergence needs, named once."""

    exists: Callable[[Path], bool]
    """Answer whether a path exists."""

    install: Callable[[str, Path], process.Completed]
    """Install one slug, fetching from ``clawhub`` with ``Path`` as the workdir."""

    link: Callable[[Path, Path], None]
    """Create the symlink at the first path pointing at the second."""

    list_dir: Callable[[Path], tuple[Path, ...]]
    """Return the entries directly below a directory, in sorted order."""

    remove: Callable[[Path], None]
    """Remove the path and, for a directory, everything below it."""

    remove_protection: Callable[[str, Path], None]
    """Clear the delete protection before a managed link is replaced."""

    set_protection: Callable[[str, Path], None]
    """Apply the delete protection after a managed link is created."""

    set_read_only: Callable[[Path, bool], None]
    """Mark the tree below a path read-only, or writable again."""

    target: Callable[[Path], Path | None]
    """Answer the absolute path a symlink points at."""


def committed_skills(
    skills_dir: Path,
    sources: Sequence[Path],
    *,
    enabled: bool,
    effects: Effects | None = None,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Link every committed skill from ``sources`` into ``skills_dir``.

    ``sources`` is the overlay skills entry first, then any extra source layered
    on top. A name two sources provide is an error rather than a race.

    Raises:
        SkillsError: When a whole-directory symlink occupies ``skills_dir``, a
            name arrives from two sources, or a real directory sits where a
            committed skill's link belongs.
    """
    applied = (
        default_effects(report=report, stage=stage) if effects is None else effects
    )
    if not enabled:
        _unlink_managed(
            skills_dir, sources, applied, f"removed managed skill symlink: {skills_dir}"
        )
        return
    if _is_whole_dir_symlink(skills_dir, applied):
        raise SkillsError(
            f"{skills_dir} is a whole-dir symlink; remove it manually and re-run apply"
        )
    created = not skills_dir.is_dir()
    skills_dir.mkdir(parents=True, exist_ok=True)
    if created:
        _report(_SKILLS_LABEL, Level.NOTICE, f"created {skills_dir}")
    by_name = _by_skill_name(sources, applied)
    _prune_stale(skills_dir, sources, applied, "stale skill link")
    for name in sorted(by_name):
        _converge_link(skills_dir / name, by_name[name], applied)


def clawhub_skills(
    skills_dir: Path,
    manifest: Path,
    *,
    enabled: bool,
    effects: Effects | None = None,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Install the slugs ``manifest`` lists and remove the fetched ones it dropped.

    ``enabled`` false reports and returns before anything is fetched, because
    the fetched skills outlive a disabled apply.

    Raises:
        ClawHubError: When ``clawhub`` is unavailable or installs a slug with a
            non-zero exit, because a missing skill is not silently skipped.
    """
    applied = (
        default_effects(report=report, stage=stage) if effects is None else effects
    )
    if not enabled:
        _report(
            _CLAWHUB_LABEL,
            Level.NOTICE,
            "disabled; skipping fetched skill sync",
        )
        return
    slugs = _slugs(manifest, applied)
    if not slugs:
        _report(_CLAWHUB_LABEL, Level.NOTICE, "no fetched skills in manifest; skipping")
        return
    skills_dir.mkdir(parents=True, exist_ok=True)
    for slug in slugs:
        _install(skills_dir / slug, slug, applied)
    _prune_unlisted(skills_dir, slugs, applied)


def default_effects(
    *, report: stream.Report | None = None, stage: str = "rebuild"
) -> Effects:
    """Return the effects bound to the real filesystem and the POSIX protections."""

    result = TypeVar("result")

    def bind(callback: Callable[..., result]) -> Callable[..., result]:
        """Bind the run's report and stage to one default effect callback."""

        def bound(*args: object, **kwargs: object) -> result:
            """Bind the report and stage into the callback call."""
            return callback(*args, **kwargs, report=report, stage=stage)

        return bound

    return Effects(
        exists=lambda path: path.exists() or path.is_symlink(),
        install=bind(_clawhub_install),
        link=lambda target, source: target.symlink_to(source),
        list_dir=lambda path: tuple(sorted(path.iterdir())) if path.is_dir() else (),
        remove=_remove,
        remove_protection=bind(symlinks.unprotect_symlink),
        set_protection=bind(symlinks.protect_symlink),
        set_read_only=_set_read_only,
        target=lambda path: path.resolve() if path.is_symlink() else None,
    )


def _by_skill_name(sources: Sequence[Path], effects: Effects) -> dict[str, Path]:
    """Return each skill directory keyed by name across every source.

    Raises:
        SkillsError: When two sources provide the same name, naming both.
    """
    by_name: dict[str, Path] = {}
    for source in sources:
        for entry in effects.list_dir(source):
            if not entry.is_dir():
                continue
            previous = by_name.get(entry.name)
            if previous is not None:
                raise SkillsError(
                    f"skill {entry.name!r} is provided by more than one source "
                    f"({previous} and {entry}); keep it in one place"
                )
            by_name[entry.name] = entry
    return by_name


def _converge_link(link: Path, source: Path, effects: Effects) -> None:
    """Point ``link`` at ``source``, replacing only a managed link.

    Raises:
        SkillsError: When a real directory sits at ``link``, which could be a
            fetched download or user data, so it is never overwritten.
    """
    state = _link_state(link, source, effects)
    if state == "real":
        raise SkillsError(
            f"{link} is a real directory — if it is a fetched clawhub download for a "
            f"skill that has been re-committed, remove it and re-run apply"
        )
    if state == "right":
        return
    if state == "wrong":
        effects.remove_protection(_SKILLS_LABEL, link)
        effects.remove(link)
    link.parent.mkdir(parents=True, exist_ok=True)
    effects.link(link, source)
    effects.set_protection(_SKILLS_LABEL, link)
    _report(_SKILLS_LABEL, Level.NOTICE, f"linked {link} -> {source}")


def _link_state(link: Path, source: Path, effects: Effects) -> str:
    """Classify what occupies ``link``: absent, right, wrong, or a real directory."""
    if not effects.exists(link):
        return "absent"
    if not link.is_symlink():
        return "real"
    return "right" if link.resolve() == source.resolve() else "wrong"


def _unlink_managed(
    skills_dir: Path,
    sources: Sequence[Path],
    effects: Effects,
    message: str,
) -> None:
    """Remove every skill link whose target lies inside a declared source."""
    for child in effects.list_dir(skills_dir):
        target = effects.target(child)
        if target is None or not _inside(target, sources):
            continue
        effects.remove_protection(_SKILLS_LABEL, child)
        effects.remove(child)
        _report(_SKILLS_LABEL, Level.NOTICE, f"{message}: {child}")


def _prune_stale(
    skills_dir: Path,
    sources: Sequence[Path],
    effects: Effects,
    what: str,
) -> None:
    """Remove managed links pointing at a source that is gone."""
    for child in effects.list_dir(skills_dir):
        target = effects.target(child)
        if target is None or not _inside(target, sources):
            continue
        if effects.exists(target):
            continue
        effects.remove_protection(_SKILLS_LABEL, child)
        effects.remove(child)
        _report(
            _SKILLS_LABEL,
            Level.NOTICE,
            f"removed {what} for {child.name} (source removed)",
        )


def _inside(target: Path, sources: Sequence[Path]) -> bool:
    """Answer whether ``target`` lies under one of ``sources``."""
    return any(_is_under(target, source) for source in sources)


def _is_under(target: Path, source: Path) -> bool:
    """Answer whether ``target`` is ``source`` or sits below it, case-folded."""
    parent = target.parent
    while True:
        if parent.as_posix().casefold() == source.as_posix().casefold():
            return True
        if parent == parent.parent:
            return False
        parent = parent.parent


def _is_whole_dir_symlink(path: Path, effects: Effects) -> bool:
    """Answer whether ``path`` itself is a symlink rather than a real directory."""
    return effects.target(path) is not None


def _slugs(manifest: Path, effects: Effects) -> tuple[str, ...]:
    """Return the slugs ``manifest`` lists, in the order it lists them.

    Raises:
        ClawHubError: When the manifest is not an object or declares no slug list,
            so a malformed manifest never reads as an empty one.
    """
    if not effects.exists(manifest):
        raise ClawHubError(f"manifest not found: {manifest}")
    document = jsonio.read(manifest)
    if not isinstance(document, Mapping):
        raise ClawHubError(f"manifest is not an object: {manifest}")
    listed = dict(document).get("skills")
    if not isinstance(listed, list):
        raise ClawHubError(f"manifest declares no skills list: {manifest}")
    slugs: list[str] = []
    for entry in listed:
        if not isinstance(entry, str) or not entry:
            raise ClawHubError(f"manifest declares a slug that is no string: {entry!r}")
        slugs.append(entry)
    return tuple(slugs)


def _install(skill_path: Path, slug: str, effects: Effects) -> None:
    """Install ``slug`` into ``skill_path``, unlocking a prior install first.

    Raises:
        ClawHubError: When ``clawhub`` exits non-zero, because the activation must
            not continue without the skill it was told to fetch.
    """
    if effects.exists(skill_path):
        if effects.target(skill_path) is not None:
            _report(
                _CLAWHUB_LABEL,
                Level.WARNING,
                f"skipping {slug!r} — a committed-skill symlink exists at {skill_path}; "
                "remove it from clawhub-skills.json or from the agents overlay skills tree",
            )
            return
        effects.set_read_only(skill_path, False)
    _report(
        _CLAWHUB_LABEL, Level.NOTICE, f"installing/updating fetched skill {slug!r}..."
    )
    if not effects.install(slug, skill_path.parent).ok:
        raise ClawHubError(f"clawhub install failed for {slug!r}")
    if effects.exists(skill_path):
        effects.set_read_only(skill_path, True)


def _prune_unlisted(skills_dir: Path, slugs: Sequence[str], effects: Effects) -> None:
    """Remove every fetched directory the manifest no longer lists."""
    for child in effects.list_dir(skills_dir):
        if not child.is_dir() or child.is_symlink():
            continue
        if not effects.exists(child / _ORIGIN_MARKER):
            continue
        if child.name in slugs:
            continue
        _report(
            _CLAWHUB_LABEL,
            Level.NOTICE,
            f"removing stale fetched skill {child.name!r} (removed from manifest)",
        )
        effects.remove(child)
    _report(_CLAWHUB_LABEL, Level.NOTICE, "fetched skill sync complete")


def _clawhub_install(
    slug: str,
    workdir: Path,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> process.Completed:
    """Install ``slug`` through ``clawhub``, never prompting."""
    return stream.run(
        ("clawhub", "install", "--workdir", str(workdir), "--no-input", slug),
        display=stream.Display.LIVE,
        label=_CLAWHUB_LABEL,
        check=False,
        report=report,
        stage=stage,
    )


def _set_read_only(root: Path, read_only: bool) -> None:
    """Mark the tree below ``root`` read-only, or writable again, as ``chmod -a-w`` does."""
    for path in (root, *root.rglob("*")):
        mode = path.stat().st_mode
        if read_only:
            path.chmod(mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))
        else:
            path.chmod(mode | stat.S_IWUSR)


def _remove(path: Path) -> None:
    """Remove ``path`` and, for a directory, everything below it."""
    if path.is_dir() and not path.is_symlink():
        for child in path.iterdir():
            _remove(child)
        path.rmdir()
        return
    path.unlink()


def _profile(environ: Mapping[str, str] | None) -> Path:
    """Return the profile directory the ``.agents`` tree hangs below."""
    resolved = os.environ if environ is None else environ
    home = resolved.get("HOME") or resolved.get("USERPROFILE")
    if not bool(home):
        raise SkillsError("neither HOME nor USERPROFILE names the profile directory")
    return Path(home)


def _report(label: str, level: Level | None, message: str) -> None:
    """Write one console line for ``message``."""
    output.emit(
        label,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )


def skills_dir(environ: Mapping[str, str] | None = None) -> Path:
    """Return ``~/.agents/skills`` for ``environ``."""
    return _profile(environ).joinpath(*_AGENTS_DIR, _SKILLS_DIR)


def sources(user: str, repo_root: Path, extra: Sequence[str] = ()) -> tuple[Path, ...]:
    """Return the source directories the committed skills come from.

    The overlay entry is required; each extra source is optional, because it only
    exists once the plugin that carries it is provisioned.
    """
    required = user_overlay.resolve_user_config_first_level_entry(
        user, _AGENTS, _SKILLS_ENTRY, repo_root
    )
    return (required, *(Path(item) for item in extra if item))


def manifest_path(user: str, repo_root: Path) -> Path:
    """Return the fetched-slug manifest for ``user``."""
    return user_overlay.resolve_user_config_file(
        user, _AGENTS, _CLAWHUB_MANIFEST, repo_root
    )
