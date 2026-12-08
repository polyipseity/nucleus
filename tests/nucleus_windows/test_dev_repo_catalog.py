"""The ``~/dev`` catalog: symlinks, clones, and the submodules of each."""

from pathlib import Path

import pytest

from nucleus_windows import dev_repo_catalog

"""Public API of this module."""
__all__: tuple[str, ...] = ()


class _Fakes:
    """Every effect the convergence needs, over a real temporary tree."""

    def __init__(self, *, clone_ok: bool = True) -> None:
        """Bind whether a clone should succeed and record every git call."""
        self.clone_ok = clone_ok
        self.git_calls: list[tuple[str, ...]] = []
        self.links: list[tuple[Path, Path]] = []
        self.protected: list[Path] = []

    def effects(self) -> dev_repo_catalog._Effects:
        """Return the effects bound to these fakes."""
        return dev_repo_catalog._Effects(
            exists=lambda path: path.exists() or path.is_symlink(),
            git=self.git,
            link=self.link,
            set_protection=self.set_protection,
        )

    def git(self, arguments):
        """Record the call and answer a result."""
        self.git_calls.append(tuple(arguments))
        return dev_repo_catalog._Result(ok=self.clone_ok, returncode=0, output="")

    def link(self, target, source):
        """Record the link and create a real one."""
        self.links.append((target, source))
        target.symlink_to(source, target_is_directory=True)

    def set_protection(self, label, path):
        """Record the protection."""
        self.protected.append(path)


def test_a_symlink_wins_over_a_url(tmp_path):
    """An entry declaring both is linked, not cloned."""
    fakes = _Fakes()
    target = tmp_path / "elsewhere"
    target.mkdir()
    dev_repo_catalog.converge(
        tmp_path,
        ({"name": "r", "target": "dev/r", "symlink": str(target), "url": "git@x:y"},),
        enabled=True,
        effects=fakes.effects(),
    )
    assert fakes.links == [(tmp_path / "dev" / "r", target)]
    assert fakes.git_calls == []


def test_a_url_clones_into_the_target(tmp_path):
    """Without a symlink the remote is cloned."""
    fakes = _Fakes()
    dev_repo_catalog.converge(
        tmp_path,
        ({"name": "r", "target": "dev/r", "url": "git@x:y"},),
        enabled=True,
        effects=fakes.effects(),
    )
    assert fakes.git_calls[0] == ("clone", "git@x:y", str(tmp_path / "dev" / "r"))


def test_an_incomplete_entry_is_skipped(tmp_path):
    """An entry naming neither a symlink nor a url logs and moves on."""
    fakes = _Fakes()
    dev_repo_catalog.converge(
        tmp_path,
        ({"name": "r", "target": "dev/r"},),
        enabled=True,
        effects=fakes.effects(),
    )
    assert fakes.git_calls == []
    assert fakes.links == []


def test_a_target_leaving_the_profile_is_an_error(tmp_path):
    """A registry typo never writes outside the profile."""
    with pytest.raises(dev_repo_catalog.CatalogError, match="leaves the profile"):
        dev_repo_catalog.converge(
            tmp_path,
            ({"name": "r", "target": "../../evil", "url": "x"},),
            enabled=True,
            effects=_Fakes().effects(),
        )


def test_an_occupied_target_is_not_cloned(tmp_path):
    """A non-empty directory that is not a repo blocks the clone."""
    fakes = _Fakes()
    occupied = tmp_path / "dev" / "r"
    occupied.mkdir(parents=True)
    (occupied / "stray.txt").write_text("x")
    dev_repo_catalog.converge(
        tmp_path,
        ({"name": "r", "target": "dev/r", "url": "git@x:y"},),
        enabled=True,
        effects=fakes.effects(),
    )
    assert fakes.git_calls == []


def test_direct_submodule_paths_are_read_in_order():
    """A grouped path is still a direct entry, so the file's order decides."""
    text = (
        '[submodule "a"]\n\tpath = ext/a\n\turl = x\n'
        '[submodule "b"]\n\tpath = self/b\n\turl = y\n'
    )
    assert dev_repo_catalog.submodule_paths(text) == ("ext/a", "self/b")


def test_submodules_are_initialised_once_each(tmp_path):
    """A submodule already checked out is not initialised again."""
    fakes = _Fakes()
    repo = tmp_path / "dev" / "r"
    (repo / ".git").mkdir(parents=True)
    (repo / "done" / ".git").mkdir(parents=True)
    (repo / ".gitmodules").write_text(
        '[submodule "a"]\n\tpath = done\n[submodule "b"]\n\tpath = missing\n'
    )
    dev_repo_catalog.converge(
        tmp_path,
        ({"name": "r", "target": "dev/r", "url": "x"},),
        enabled=True,
        effects=fakes.effects(),
    )
    submodule_calls = [call for call in fakes.git_calls if "submodule" in call]
    assert len(submodule_calls) == 1
    assert submodule_calls[0][-1] == "missing"


def test_a_failed_clone_warns_and_continues(tmp_path):
    """A clone failure is a warning, not a stop."""
    dev_repo_catalog.converge(
        tmp_path,
        (
            {"name": "bad", "target": "dev/bad", "url": "git@x:none"},
            {"name": "ok", "target": "dev/ok", "url": "git@x:ok"},
        ),
        enabled=True,
        effects=_Fakes(clone_ok=False).effects(),
    )


def test_disable_provisions_nothing(tmp_path):
    """The disabled path creates no directory at all."""
    dev_repo_catalog.converge(
        tmp_path,
        ({"name": "r", "target": "dev/r", "url": "x"},),
        enabled=False,
        effects=_Fakes().effects(),
    )
    assert not (tmp_path / "dev").exists()


def test_the_real_git_backend_keeps_both_streams(tmp_path):
    """A failing git command reports its diagnostic rather than an empty string."""
    result = dev_repo_catalog._git(("-C", str(tmp_path / "absent"), "status"))
    assert not result.ok
    assert result.output
