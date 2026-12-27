"""The two owners of ``.agents/skills``: committed skills and fetched ones."""

import json
from pathlib import Path

import pytest

from nucleus.core import process, skills, symlinks

"""Public API of this test module (empty)."""
__all__: tuple[str, ...] = ()


class _Fakes:
    """Every effect the two convergences need, over a real temporary tree."""

    def __init__(self, *, install_ok: bool = True) -> None:
        """Bind whether ``clawhub`` should succeed."""
        self.install_ok = install_ok
        self.installs: list[tuple[str, Path]] = []
        self.links: list[tuple[Path, Path]] = []
        self.removed: list[Path] = []
        self.protected: list[Path] = []
        self.read_only: list[tuple[Path, bool]] = []

    def effects(self) -> skills.Effects:
        """Return the effects bound to these fakes."""
        return skills.Effects(
            exists=lambda path: path.exists() or path.is_symlink(),
            install=self.install,
            link=self.link,
            list_dir=lambda path: (
                tuple(sorted(path.iterdir())) if path.is_dir() else ()
            ),
            remove=self.remove,
            remove_protection=self.remove_protection,
            set_protection=self.set_protection,
            set_read_only=self.set_read_only,
            target=lambda path: path.resolve() if path.is_symlink() else None,
        )

    def install(self, slug: str, workdir: Path) -> process.Completed:
        """Record the install and answer its result."""
        self.installs.append((slug, workdir))
        return process.Completed(
            argv=(slug,), returncode=0 if self.install_ok else 1, stdout="", stderr=""
        )

    def link(self, target: Path, source: Path) -> None:
        """Record the link that would be created."""
        self.links.append((target, source))

    def remove(self, path: Path) -> None:
        """Record the removal and perform it."""
        self.removed.append(path)
        if path.is_dir() and not path.is_symlink():
            for child in sorted(path.iterdir()):
                self.remove(child)
            path.rmdir()
            return
        path.unlink()

    def remove_protection(self, label: str, path: Path) -> None:
        """Record the clear of the delete protection."""
        self.protected.append(path)

    def set_protection(self, label: str, path: Path) -> None:
        """Record the application of the delete protection."""
        self.protected.append(path)

    def set_read_only(self, path: Path, read_only: bool) -> None:
        """Record the read-only marking."""
        self.read_only.append((path, read_only))


def _skill(root: Path, name: str) -> Path:
    """Create a skill directory under ``root`` and return it."""
    entry = root / name
    entry.mkdir(parents=True)
    (entry / "SKILL.md").write_text(f"# {name}\n")
    return entry


def test_a_name_from_two_sources_is_an_error(tmp_path: Path) -> None:
    """Two sources providing one name would race, so they are refused."""
    first = tmp_path / "one"
    second = tmp_path / "two"
    _skill(first, "shared")
    _skill(second, "shared")
    with pytest.raises(skills.SkillsError, match="more than one source"):
        skills.committed_skills(
            tmp_path / "skills",
            (first, second),
            enabled=True,
            effects=_Fakes().effects(),
        )


def test_a_whole_dir_symlink_is_refused(tmp_path: Path) -> None:
    """A symlink where the skills directory belongs is never written through."""
    root = tmp_path / "skills"
    real = tmp_path / "real"
    real.mkdir()
    root.symlink_to(real)
    with pytest.raises(skills.SkillsError, match="whole-dir symlink"):
        skills.committed_skills(
            root, (tmp_path / "one",), enabled=True, effects=_Fakes().effects()
        )


def test_a_real_directory_where_a_link_belongs_is_an_error(tmp_path: Path) -> None:
    """A fetched download under a re-committed skill's name is never overwritten."""
    source = tmp_path / "one"
    _skill(source, "taken")
    root = tmp_path / "skills"
    (root / "taken").mkdir(parents=True)
    with pytest.raises(skills.SkillsError, match="is a real directory"):
        skills.committed_skills(
            root, (source,), enabled=True, effects=_Fakes().effects()
        )


def test_each_committed_skill_gets_a_link(tmp_path: Path) -> None:
    """The enable path links every skill directory the source carries."""
    source = tmp_path / "one"
    _skill(source, "alpha")
    _skill(source, "beta")
    (source / "notes.txt").write_text("not a skill")
    fakes = _Fakes()
    skills.committed_skills(
        tmp_path / "skills", (source,), enabled=True, effects=fakes.effects()
    )
    assert [target.name for target, _ in fakes.links] == ["alpha", "beta"]


def test_a_stale_managed_link_is_removed(tmp_path: Path) -> None:
    """A link whose source is gone is removed, and a foreign link is kept."""
    source = tmp_path / "one"
    _skill(source, "gone")
    root = tmp_path / "skills"
    root.mkdir(parents=True)
    stale = root / "gone"
    stale.symlink_to(source / "gone")
    (source / "gone" / "SKILL.md").unlink()
    (source / "gone").rmdir()
    fakes = _Fakes()
    skills.committed_skills(root, (source,), enabled=True, effects=fakes.effects())
    assert stale in fakes.removed


def test_disable_removes_only_managed_links(tmp_path: Path) -> None:
    """The disable path takes the links into a declared source and nothing else."""
    source = tmp_path / "one"
    _skill(source, "alpha")
    root = tmp_path / "skills"
    root.mkdir(parents=True)
    managed = root / "alpha"
    managed.symlink_to(source / "alpha")
    foreign = root / "foreign"
    foreign.symlink_to(tmp_path / "elsewhere")
    fakes = _Fakes()
    skills.committed_skills(root, (source,), enabled=False, effects=fakes.effects())
    assert managed in fakes.removed
    assert foreign not in fakes.removed


def test_a_clawhub_slug_occupied_by_a_committed_link_is_skipped(tmp_path: Path) -> None:
    """A committed link wins the slot and the fetched install is skipped."""
    root = tmp_path / "skills"
    root.mkdir(parents=True)
    (root / "shared").symlink_to(tmp_path / "committed")
    manifest = tmp_path / "clawhub-skills.json"
    manifest.write_text(json.dumps({"skills": ["shared"]}))
    fakes = _Fakes()
    skills.clawhub_skills(root, manifest, enabled=True, effects=fakes.effects())
    assert fakes.installs == []


def test_a_clawhub_install_failure_is_an_error(tmp_path: Path) -> None:
    """A missing skill is never silently skipped."""
    root = tmp_path / "skills"
    root.mkdir(parents=True)
    manifest = tmp_path / "clawhub-skills.json"
    manifest.write_text(json.dumps({"skills": ["alpha"]}))
    with pytest.raises(skills.ClawHubError, match="clawhub install failed"):
        skills.clawhub_skills(
            root, manifest, enabled=True, effects=_Fakes(install_ok=False).effects()
        )


def test_a_stale_fetched_skill_is_removed_and_an_unmarked_one_kept(
    tmp_path: Path,
) -> None:
    """Only a directory clawhub marked is pruned when the manifest drops it."""
    root = tmp_path / "skills"
    marked = root / "dropped"
    (marked / ".clawhub").mkdir(parents=True)
    (marked / ".clawhub" / "origin.json").write_text("{}")
    unmarked = root / "kept"
    unmarked.mkdir(parents=True)
    manifest = tmp_path / "clawhub-skills.json"
    manifest.write_text(json.dumps({"skills": ["alpha"]}))
    fakes = _Fakes()
    skills.clawhub_skills(root, manifest, enabled=True, effects=fakes.effects())
    assert marked in fakes.removed
    assert unmarked not in fakes.removed


def test_a_manifest_without_a_skills_list_is_an_error(tmp_path: Path) -> None:
    """A malformed manifest never reads as an empty one."""
    root = tmp_path / "skills"
    root.mkdir()
    manifest = tmp_path / "clawhub-skills.json"
    manifest.write_text(json.dumps({"other": []}))
    with pytest.raises(skills.ClawHubError, match="declares no skills list"):
        skills.clawhub_skills(root, manifest, enabled=True, effects=_Fakes().effects())


def test_disable_reports_and_fetches_nothing(tmp_path: Path) -> None:
    """A disabled clawhub step leaves the fetched skills where they are."""
    fakes = _Fakes()
    skills.clawhub_skills(
        tmp_path / "skills",
        tmp_path / "manifest.json",
        enabled=False,
        effects=fakes.effects(),
    )
    assert fakes.installs == []


def test_the_skills_dir_hangs_below_the_profile(tmp_path: Path) -> None:
    """The directory the entry points converge is the one the entry points use."""
    assert skills.skills_dir({"HOME": str(tmp_path)}) == tmp_path / ".agents" / "skills"


def test_the_default_effects_bind_the_posix_delete_protection(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The POSIX default routes protection through the immutable-flag helpers."""
    seen: list[tuple[str, Path, str]] = []

    def protect(context: str, path: Path, **kwargs: object) -> None:
        """Record one protection call and the bound report."""
        del kwargs
        seen.append(("set", path, context))

    def unprotect(context: str, path: Path, **kwargs: object) -> None:
        """Record one clearing call and the bound report."""
        del kwargs
        seen.append(("clear", path, context))

    monkeypatch.setattr(symlinks, "protect_symlink", protect)
    monkeypatch.setattr(symlinks, "unprotect_symlink", unprotect)
    effects = skills.default_effects()
    target = tmp_path / "link"
    effects.set_protection("skills", target)
    effects.remove_protection("skills", target)
    assert seen == [("set", target, "skills"), ("clear", target, "skills")]
