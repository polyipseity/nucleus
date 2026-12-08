"""The two owners of ``.agents/skills``: committed skills and fetched ones."""

import json
from pathlib import Path

import pytest

from nucleus.core import process
from nucleus_windows import skill_manifests

"""Public API of this module."""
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

    def effects(self) -> skill_manifests._Effects:
        """Return the effects bound to these fakes."""
        return skill_manifests._Effects(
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


def test_a_name_from_two_sources_is_an_error(tmp_path):
    """Two sources providing one name would race, so they are refused."""
    first = tmp_path / "one"
    second = tmp_path / "two"
    _skill(first, "shared")
    _skill(second, "shared")
    with pytest.raises(skill_manifests.SkillsError, match="more than one source"):
        skill_manifests.committed_skills(
            tmp_path / "skills",
            (first, second),
            enabled=True,
            effects=_Fakes().effects(),
        )


def test_a_whole_dir_symlink_is_refused(tmp_path):
    """A symlink where the skills directory belongs is never written through."""
    skills = tmp_path / "skills"
    real = tmp_path / "real"
    real.mkdir()
    skills.symlink_to(real)
    with pytest.raises(skill_manifests.SkillsError, match="whole-dir symlink"):
        skill_manifests.committed_skills(
            skills, (tmp_path / "one",), enabled=True, effects=_Fakes().effects()
        )


def test_a_real_directory_where_a_link_belongs_is_an_error(tmp_path):
    """A fetched download under a re-committed skill's name is never overwritten."""
    source = tmp_path / "one"
    _skill(source, "taken")
    skills = tmp_path / "skills"
    (skills / "taken").mkdir(parents=True)
    with pytest.raises(skill_manifests.SkillsError, match="is a real directory"):
        skill_manifests.committed_skills(
            skills, (source,), enabled=True, effects=_Fakes().effects()
        )


def test_each_committed_skill_gets_a_link(tmp_path):
    """The enable path links every skill directory the source carries."""
    source = tmp_path / "one"
    _skill(source, "alpha")
    _skill(source, "beta")
    (source / "notes.txt").write_text("not a skill")
    fakes = _Fakes()
    skill_manifests.committed_skills(
        tmp_path / "skills", (source,), enabled=True, effects=fakes.effects()
    )
    assert [target.name for target, _ in fakes.links] == ["alpha", "beta"]


def test_a_stale_managed_link_is_removed(tmp_path):
    """A link whose source is gone is removed, and a foreign link is kept."""
    source = tmp_path / "one"
    _skill(source, "gone")
    skills = tmp_path / "skills"
    skills.mkdir(parents=True)
    stale = skills / "gone"
    stale.symlink_to(source / "gone")
    (source / "gone" / "SKILL.md").unlink()
    (source / "gone").rmdir()
    fakes = _Fakes()
    skill_manifests.committed_skills(
        skills, (source,), enabled=True, effects=fakes.effects()
    )
    assert stale in fakes.removed


def test_disable_removes_only_managed_links(tmp_path):
    """The disable path takes the links into a declared source and nothing else."""
    source = tmp_path / "one"
    _skill(source, "alpha")
    skills = tmp_path / "skills"
    skills.mkdir(parents=True)
    managed = skills / "alpha"
    managed.symlink_to(source / "alpha")
    foreign = skills / "foreign"
    foreign.symlink_to(tmp_path / "elsewhere")
    fakes = _Fakes()
    skill_manifests.committed_skills(
        skills, (source,), enabled=False, effects=fakes.effects()
    )
    assert managed in fakes.removed
    assert foreign not in fakes.removed


def test_a_clawhub_slug_occupied_by_a_committed_link_is_skipped(tmp_path):
    """A committed link wins the slot and the fetched install is skipped."""
    skills = tmp_path / "skills"
    skills.mkdir(parents=True)
    (skills / "shared").symlink_to(tmp_path / "committed")
    manifest = tmp_path / "clawhub-skills.json"
    manifest.write_text(json.dumps({"skills": ["shared"]}))
    fakes = _Fakes()
    skill_manifests.clawhub_skills(
        skills, manifest, enabled=True, effects=fakes.effects()
    )
    assert fakes.installs == []


def test_a_clawhub_install_failure_is_an_error(tmp_path):
    """A missing skill is never silently skipped."""
    skills = tmp_path / "skills"
    skills.mkdir(parents=True)
    manifest = tmp_path / "clawhub-skills.json"
    manifest.write_text(json.dumps({"skills": ["alpha"]}))
    with pytest.raises(skill_manifests.ClawHubError, match="clawhub install failed"):
        skill_manifests.clawhub_skills(
            skills, manifest, enabled=True, effects=_Fakes(install_ok=False).effects()
        )


def test_a_stale_fetched_skill_is_removed_and_an_unmarked_one_kept(tmp_path):
    """Only a directory clawhub marked is pruned when the manifest drops it."""
    skills = tmp_path / "skills"
    marked = skills / "dropped"
    (marked / ".clawhub").mkdir(parents=True)
    (marked / ".clawhub" / "origin.json").write_text("{}")
    unmarked = skills / "kept"
    unmarked.mkdir()
    manifest = tmp_path / "clawhub-skills.json"
    manifest.write_text(json.dumps({"skills": ["alpha"]}))
    fakes = _Fakes()
    skill_manifests.clawhub_skills(
        skills, manifest, enabled=True, effects=fakes.effects()
    )
    assert marked in fakes.removed
    assert unmarked not in fakes.removed


def test_a_manifest_without_a_skills_list_is_an_error(tmp_path):
    """A malformed manifest never reads as an empty one."""
    skills = tmp_path / "skills"
    skills.mkdir()
    manifest = tmp_path / "clawhub-skills.json"
    manifest.write_text(json.dumps({"other": []}))
    with pytest.raises(skill_manifests.ClawHubError, match="declares no skills list"):
        skill_manifests.clawhub_skills(
            skills, manifest, enabled=True, effects=_Fakes().effects()
        )


def test_disable_reports_and_fetches_nothing(tmp_path):
    """A disabled clawhub step leaves the fetched skills where they are."""
    fakes = _Fakes()
    skill_manifests.clawhub_skills(
        tmp_path / "skills",
        tmp_path / "manifest.json",
        enabled=False,
        effects=fakes.effects(),
    )
    assert fakes.installs == []


def test_the_skills_dir_hangs_below_the_profile(tmp_path):
    """The directory the entry points converge is the one the twins used."""
    assert (
        skill_manifests.skills_dir({"HOME": str(tmp_path)})
        == tmp_path / ".agents" / "skills"
    )
