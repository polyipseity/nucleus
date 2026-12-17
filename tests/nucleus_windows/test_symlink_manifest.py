"""The per-user symlink manifest and the stale links it remembers."""

import json
from pathlib import Path
from typing import override

import pytest

from nucleus_windows import symlink_manifest

"""Public API of this module."""
__all__: tuple[str, ...] = ()


class _Fakes:
    """Every effect the convergence needs, over a real temporary tree."""

    def __init__(self, *, unreadable: bool = False) -> None:
        """Bind whether the manifest should read back as garbage."""
        self.unreadable = unreadable
        self.links: list[tuple[Path, Path]] = []
        self.removed: list[Path] = []
        self.protected: list[Path] = []

    def effects(self) -> symlink_manifest._Effects:
        """Return the effects bound to these fakes."""
        return symlink_manifest._Effects(
            exists=lambda path: path.exists() or path.is_symlink(),
            link=self.link,
            remove=self.remove,
            remove_protection=self.remove_protection,
            set_protection=self.set_protection,
            target=lambda path: path.resolve() if path.is_symlink() else None,
        )

    def link(self, target: Path, source: Path) -> None:
        """Record the link and create a real one so a re-run sees it."""
        self.links.append((target, source))
        target.symlink_to(source)

    def remove(self, path: Path) -> None:
        """Record the removal and perform it."""
        self.removed.append(path)
        path.unlink()

    def remove_protection(self, label: str, path: Path) -> None:
        """Record the clear of the delete protection."""
        self.protected.append(path)

    def set_protection(self, label: str, path: Path) -> None:
        """Record the application of the delete protection."""
        self.protected.append(path)


def _entry(home: Path, link: str, target: str) -> symlink_manifest.Entry:
    """Return one declared entry rooted at ``home``."""
    return symlink_manifest.Entry(link=home / link, target=home / target)


def test_a_declared_link_is_created_and_recorded(tmp_path):
    """The enable path creates the link and writes it to the manifest."""
    fakes = _Fakes()
    home = tmp_path / "home"
    root = home / "AppData" / "Local" / "nucleus"
    target = home / "real"
    target.mkdir(parents=True)
    symlink_manifest.converge(
        home,
        root,
        (_entry(home, "linked", "real"),),
        enabled=True,
        effects=fakes.effects(),
    )
    assert fakes.links == [(home / "linked", home / "real")]
    assert json.loads((root / "symlinks.json").read_text()) == [str(home / "linked")]


def test_an_unmanaged_path_is_kept(tmp_path):
    """A real file where a link belongs is never replaced."""
    fakes = _Fakes()
    home = tmp_path / "home"
    (home / "real").mkdir(parents=True)
    (home / "occupied").write_text("content")
    symlink_manifest.converge(
        home,
        home / "root",
        (_entry(home, "occupied", "real"),),
        enabled=True,
        effects=fakes.effects(),
    )
    assert fakes.links == []


def test_a_link_the_registry_dropped_is_removed(tmp_path):
    """The manifest is what makes a dropped link removable."""
    fakes = _Fakes()
    home = tmp_path / "home"
    root = home / "root"
    root.mkdir(parents=True)
    stale = home / "stale"
    (home / "old").mkdir(parents=True)
    stale.symlink_to(home / "old")
    (root / "symlinks.json").write_text(json.dumps([str(stale)]))
    symlink_manifest.converge(home, root, (), enabled=True, effects=fakes.effects())
    assert stale in fakes.removed


def test_disable_removes_the_recorded_links_and_the_manifest(tmp_path):
    """The disable path takes the links and the manifest away."""
    fakes = _Fakes()
    home = tmp_path / "home"
    root = home / "root"
    root.mkdir(parents=True)
    linked = home / "linked"
    (home / "real").mkdir(parents=True)
    linked.symlink_to(home / "real")
    (root / "symlinks.json").write_text(json.dumps([str(linked)]))
    symlink_manifest.converge(home, root, (), enabled=False, effects=fakes.effects())
    assert linked in fakes.removed
    assert not (root / "symlinks.json").exists()


def test_an_unreadable_manifest_is_rebuilt(tmp_path):
    """A corrupt manifest is reported and rebuilt rather than failing the apply."""
    fakes = _Fakes()
    home = tmp_path / "home"
    root = home / "root"
    root.mkdir(parents=True)
    (root / "symlinks.json").write_text("{ not json")
    (home / "real").mkdir(parents=True)
    symlink_manifest.converge(
        home,
        root,
        (_entry(home, "linked", "real"),),
        enabled=True,
        effects=fakes.effects(),
    )
    assert json.loads((root / "symlinks.json").read_text()) == [str(home / "linked")]


def test_entries_reads_only_the_windows_target(tmp_path):
    """A record carrying no Windows target declares nothing here."""
    home = tmp_path / "home"
    declared = symlink_manifest.entries(
        (
            {"path": "linked", "targets": {"Windows": "real", "MacBook": "other"}},
            {"path": "skipped", "targets": {"MacBook": "other"}},
            {"path": "", "targets": {"Windows": "real"}},
        ),
        home,
    )
    assert declared == (
        symlink_manifest.Entry(link=home / "linked", target=home / "real"),
    )


def test_a_tilde_path_resolves_to_the_profile(tmp_path):
    """``~`` and ``~/x`` name the profile, matching the original's resolver."""
    home = tmp_path / "home"
    declared = symlink_manifest.entries(
        (
            {"path": "~", "targets": {"Windows": "~/abs"}},
            {"path": "rel", "targets": {"Windows": "/abs/target"}},
        ),
        home,
    )
    assert declared[0].link == home
    assert declared[0].target == home / "abs"
    assert declared[1].link == home / "rel"
    assert declared[1].target == home / Path("/abs/target")


def test_create_target_directory_makes_the_target(tmp_path):
    """The flag creates the target's directory before the link is made."""
    fakes = _Fakes()
    home = tmp_path / "home"
    home.mkdir()
    entry = symlink_manifest.Entry(
        link=home / "linked",
        target=home / "deep" / "target",
        create_target_directory=True,
    )
    symlink_manifest.converge(
        home, home / "root", (entry,), enabled=True, effects=fakes.effects()
    )
    assert (home / "deep" / "target").is_dir()


def test_a_failed_link_creation_raises(tmp_path):
    """A link that cannot be created stops the apply."""
    home = tmp_path / "home"
    home.mkdir()
    entry = symlink_manifest.Entry(link=home / "linked", target=home / "missing")

    class _Refuses(_Fakes):
        """A fake whose link creation always fails."""

        @override
        def link(self, target: Path, source: Path) -> None:
            """Refuse to create the link."""
            raise OSError("refused")

    with pytest.raises(
        symlink_manifest.SymlinkManifestError, match="failed to create symlink"
    ):
        symlink_manifest.converge(
            home, home / "root", (entry,), enabled=True, effects=_Refuses().effects()
        )
