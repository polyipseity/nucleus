"""The ``~/dev`` checkouts: symlinks, clones, and the submodules of each."""

from collections.abc import Sequence
from pathlib import Path

import pytest

from nucleus.core import dev_repos, repo

"""Public API of this test module (empty)."""
__all__: tuple[str, ...] = ()


class _Git:
    """A git stand-in that answers from what a test declares, and records calls."""

    def __init__(
        self,
        *,
        clone_ok: bool = True,
        submodules: tuple[tuple[str, str], ...] = (),
        branch: str | None = None,
        detached: bool = True,
    ) -> None:
        """Bind the answers and start with no recorded call."""
        self.clone_ok = clone_ok
        self.submodules = submodules
        self.branch = branch
        self.detached = detached
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, arguments: Sequence[str]) -> dev_repos.GitResult:
        """Record one call and answer it the way a real git would."""
        call = tuple(arguments)
        self.calls.append(call)
        if call[:1] == ("clone",):
            return dev_repos.GitResult(ok=self.clone_ok, returncode=0, output="")
        if "--get-regexp" in call:
            lines = "\n".join(
                f"submodule.{name}.path {path}" for name, path in self.submodules
            )
            return dev_repos.GitResult(
                ok=bool(self.submodules),
                returncode=0 if self.submodules else 1,
                output=lines,
            )
        if "--get" in call:
            return dev_repos.GitResult(
                ok=self.branch is not None,
                returncode=0 if self.branch is not None else 1,
                output=self.branch or "",
            )
        if "symbolic-ref" in call:
            return dev_repos.GitResult(
                ok=not self.detached, returncode=0, output="origin/main"
            )
        if "submodule" in call:
            # WHY: a real `git submodule update --init` populates the checkout,
            # which every branch step then reads; a fake that did not would test
            # a state git never leaves behind.
            (Path(call[1]) / call[-1] / ".git").mkdir(parents=True, exist_ok=True)
            return dev_repos.GitResult(ok=True, returncode=0, output="")
        return dev_repos.GitResult(ok=True, returncode=0, output="")


class _Links:
    """The link and remove effects over the real tree, recording each call."""

    def __init__(self) -> None:
        """Start with no recorded call."""
        self.created: list[tuple[Path, Path]] = []
        self.removed: list[Path] = []

    def link(self, target: Path, source: Path) -> None:
        """Create the link and record it."""
        self.created.append((target, source))
        target.symlink_to(source, target_is_directory=True)

    def remove(self, path: Path) -> None:
        """Remove the link and record it."""
        self.removed.append(path)
        path.unlink()


def _effects(git: _Git, links: _Links) -> dev_repos.Effects:
    """Return the effects bound to ``git`` and ``links``."""
    return dev_repos.Effects(git=git, link=links.link, remove=links.remove)


def test_a_symlink_wins_over_a_url(tmp_path: Path) -> None:
    """An entry declaring both is linked, not cloned."""
    git = _Git()
    links = _Links()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()

    failed = dev_repos.converge(
        tmp_path,
        (
            {
                "name": "r",
                "target": "dev/r",
                "symlink": str(elsewhere),
                "url": "git@x:y",
            },
        ),
        enabled=True,
        effects=_effects(git, links),
    )

    assert failed == 0
    assert links.created == [(tmp_path / "dev" / "r", elsewhere)]
    assert git.calls == []


def test_a_url_clones_into_the_target(tmp_path: Path) -> None:
    """Without a symlink the remote is cloned."""
    git = _Git()
    links = _Links()

    dev_repos.converge(
        tmp_path,
        ({"name": "r", "target": "dev/r", "url": "git@x:y"},),
        enabled=True,
        effects=_effects(git, links),
    )

    assert git.calls[0] == ("clone", "git@x:y", str(tmp_path / "dev" / "r"))


def test_an_incomplete_entry_is_skipped_and_counted(tmp_path: Path) -> None:
    """An entry naming neither a symlink nor a url is reported and moves on."""
    git = _Git()
    links = _Links()

    failed = dev_repos.converge(
        tmp_path,
        ({"name": "r", "target": "dev/r"},),
        enabled=True,
        effects=_effects(git, links),
    )

    assert failed == 1
    assert git.calls == []
    assert links.created == []


def test_a_target_leaving_the_profile_is_an_error(tmp_path: Path) -> None:
    """A registry typo never writes outside the profile."""
    with pytest.raises(dev_repos.CatalogError, match="leaves the profile"):
        dev_repos.converge(
            tmp_path,
            ({"name": "r", "target": "../../evil", "url": "x"},),
            enabled=True,
            confine_to_home=True,
            effects=_effects(_Git(), _Links()),
        )


def test_the_same_target_is_kept_when_nothing_confines_it(tmp_path: Path) -> None:
    """The POSIX option documents an absolute target as used as-is."""
    git = _Git()
    links = _Links()
    absolute = tmp_path.parent / "outside-dev-repos" / "r"

    dev_repos.converge(
        tmp_path,
        ({"name": "r", "target": str(absolute), "url": "git@x:y"},),
        enabled=True,
        effects=_effects(git, links),
    )

    assert links.created == []
    assert git.calls[0] == ("clone", "git@x:y", str(absolute))


def test_an_occupied_target_is_not_cloned(tmp_path: Path) -> None:
    """A non-empty directory that is not a repo blocks the clone."""
    git = _Git()
    occupied = tmp_path / "dev" / "r"
    occupied.mkdir(parents=True)
    (occupied / "stray.txt").write_text("x")

    failed = dev_repos.converge(
        tmp_path,
        ({"name": "r", "target": "dev/r", "url": "git@x:y"},),
        enabled=True,
        effects=_effects(git, _Links()),
    )

    assert failed == 1
    assert git.calls == []


def test_a_relative_symlink_is_resolved_under_home(tmp_path: Path) -> None:
    """The declared symlink follows the same rules as the declared target."""
    git = _Git()
    links = _Links()
    (tmp_path / "checkout").mkdir()

    dev_repos.converge(
        tmp_path,
        ({"name": "r", "target": "dev/r", "symlink": "checkout"},),
        enabled=True,
        effects=_effects(git, links),
    )

    assert links.created == [(tmp_path / "dev" / "r", tmp_path / "checkout")]


def test_a_stale_symlink_is_replaced_and_protected(tmp_path: Path) -> None:
    """A link that points elsewhere is cleared, removed, recreated, and protected."""
    git = _Git()
    links = _Links()
    (tmp_path / "dev").mkdir()
    (tmp_path / "old").mkdir()
    (tmp_path / "new").mkdir()
    (tmp_path / "dev" / "r").symlink_to(tmp_path / "old")
    cleared: list[Path] = []
    protected: list[Path] = []

    dev_repos.converge(
        tmp_path,
        ({"name": "r", "target": "dev/r", "symlink": str(tmp_path / "new")},),
        enabled=True,
        protection=dev_repos.Protection(
            set=lambda _label, path: protected.append(path),
            clear=lambda _label, path: cleared.append(path),
        ),
        effects=_effects(git, links),
    )

    assert cleared == [tmp_path / "dev" / "r"]
    assert links.removed == [tmp_path / "dev" / "r"]
    assert protected == [tmp_path / "dev" / "r"]
    assert (tmp_path / "dev" / "r").resolve() == (tmp_path / "new").resolve()


def test_a_satisfied_symlink_is_left_alone(tmp_path: Path) -> None:
    """An idempotent run clears and re-protects nothing."""
    git = _Git()
    links = _Links()
    (tmp_path / "dev").mkdir()
    (tmp_path / "checkout").mkdir()
    (tmp_path / "dev" / "r").symlink_to(tmp_path / "checkout")
    touched: list[Path] = []

    failed = dev_repos.converge(
        tmp_path,
        ({"name": "r", "target": "dev/r", "symlink": str(tmp_path / "checkout")},),
        enabled=True,
        protection=dev_repos.Protection(
            set=lambda _label, path: touched.append(path),
            clear=lambda _label, path: touched.append(path),
        ),
        effects=_effects(git, links),
    )

    assert failed == 0
    assert touched == []


def test_a_relative_symlink_that_reaches_the_checkout_is_left_alone(
    tmp_path: Path,
) -> None:
    """A link that reaches the checkout is converged however it spells the target."""
    git = _Git()
    links = _Links()
    (tmp_path / "dev").mkdir()
    (tmp_path / "checkout").mkdir()
    (tmp_path / "dev" / "r").symlink_to("../checkout")
    touched: list[Path] = []

    failed = dev_repos.converge(
        tmp_path,
        ({"name": "r", "target": "dev/r", "symlink": str(tmp_path / "checkout")},),
        enabled=True,
        protection=dev_repos.Protection(
            set=lambda _label, path: touched.append(path),
            clear=lambda _label, path: touched.append(path),
        ),
        effects=_effects(git, links),
    )

    assert failed == 0
    assert touched == []


def test_a_symlink_from_the_repo_root_links_the_live_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The declared link target is the checkout, never the store snapshot."""
    git = _Git()
    links = _Links()
    live = tmp_path / "checkout"
    live.mkdir()
    monkeypatch.setattr(dev_repos.repo, "repository_root", lambda: live)

    dev_repos.converge(
        tmp_path,
        ({"name": "nucleus", "target": "dev/nucleus", "symlinkFromRepoRoot": True},),
        enabled=True,
        effects=_effects(git, links),
    )

    assert links.created == [(tmp_path / "dev" / "nucleus", live)]


def test_an_unresolvable_repo_root_is_reported_and_counted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A root that cannot be resolved is a reported soft failure."""

    def refuse() -> Path:
        """Answer the way the resolver does with no checkout recorded."""
        raise repo.RepositoryError("cannot determine the nucleus repository root")

    monkeypatch.setattr(dev_repos.repo, "repository_root", refuse)
    links = _Links()

    failed = dev_repos.converge(
        tmp_path,
        ({"name": "nucleus", "target": "dev/nucleus", "symlinkFromRepoRoot": True},),
        enabled=True,
        effects=_effects(_Git(), links),
    )

    assert failed == 1
    assert links.created == []


def test_direct_submodule_paths_are_read_in_order(tmp_path: Path) -> None:
    """A grouped path is still a direct entry, so the file's order decides."""
    git = _Git(submodules=(("a", "ext/a"), ("b", "self/b")))
    repo_dir = tmp_path / "r"
    repo_dir.mkdir()
    (repo_dir / ".gitmodules").write_text("")

    found = dev_repos._submodules(repo_dir, _effects(git, _Links()))

    assert found == (("a", "ext/a"), ("b", "self/b"))


def test_submodules_are_initialised_once_each(tmp_path: Path) -> None:
    """A submodule already checked out is not initialised again."""
    git = _Git(submodules=(("a", "done"), ("b", "missing")))
    repo_dir = tmp_path / "dev" / "r"
    (repo_dir / ".git").mkdir(parents=True)
    (repo_dir / "done" / ".git").mkdir(parents=True)
    (repo_dir / ".gitmodules").write_text("")

    dev_repos.converge(
        tmp_path,
        ({"name": "r", "target": "dev/r", "url": "x"},),
        enabled=True,
        effects=_effects(git, _Links()),
    )

    submodule_calls = [call for call in git.calls if "submodule" in call]
    assert len(submodule_calls) == 1
    assert submodule_calls[0][-1] == "missing"


def test_a_fresh_submodule_checks_out_its_declared_branch(tmp_path: Path) -> None:
    """A submodule left detached after init is put back on its branch."""
    git = _Git(submodules=(("a", "ext/a"),), branch="main")
    repo_dir = tmp_path / "dev" / "r"
    (repo_dir / ".git").mkdir(parents=True)
    (repo_dir / ".gitmodules").write_text("")

    dev_repos.converge(
        tmp_path,
        ({"name": "r", "target": "dev/r", "url": "x"},),
        enabled=True,
        effects=_effects(git, _Links()),
    )

    assert ("-C", str(repo_dir / "ext" / "a"), "checkout", "main") in git.calls


def test_an_unresolvable_submodule_branch_is_reported(tmp_path: Path) -> None:
    """A submodule with no branch and no remote HEAD stays detached, and says so."""
    git = _Git(submodules=(("a", "ext/a"),), branch=None, detached=True)
    repo_dir = tmp_path / "dev" / "r"
    (repo_dir / ".git").mkdir(parents=True)
    (repo_dir / ".gitmodules").write_text("")

    failed = dev_repos.converge(
        tmp_path,
        ({"name": "r", "target": "dev/r", "url": "x"},),
        enabled=True,
        effects=_effects(git, _Links()),
    )

    assert failed == 1
    assert not any("checkout" in call for call in git.calls)


def test_a_submodule_directory_glob_expands(tmp_path: Path) -> None:
    """A pattern in the last path component initialises each match."""
    git = _Git(submodules=(("a", "ext/a"),))
    nested = tmp_path / "dev" / "r" / "orgs" / "one"
    (nested / ".git").mkdir(parents=True)
    (nested / ".gitmodules").write_text("")

    dev_repos.converge(
        tmp_path,
        (),
        enabled=True,
        submodule_directories=({"path": "dev/r/orgs/*", "recursive": False},),
        effects=_effects(git, _Links()),
    )

    initialized = [call for call in git.calls if "submodule" in call]
    assert initialized == [
        ("-C", str(nested), "submodule", "update", "--init", "ext/a"),
    ]


def test_a_recursive_submodule_directory_passes_recursive(tmp_path: Path) -> None:
    """``recursive`` reaches the git call it declares."""
    git = _Git(submodules=(("a", "ext/a"),))
    repo_dir = tmp_path / "dev" / "r"
    (repo_dir / ".git").mkdir(parents=True)
    (repo_dir / ".gitmodules").write_text("")

    dev_repos.converge(
        tmp_path,
        (),
        enabled=True,
        submodule_directories=({"path": "dev/r", "recursive": True},),
        effects=_effects(git, _Links()),
    )

    assert (
        "-C",
        str(repo_dir),
        "submodule",
        "update",
        "--init",
        "--recursive",
        "ext/a",
    ) in git.calls


def test_a_missing_submodule_directory_is_reported(tmp_path: Path) -> None:
    """A declared directory that does not exist is a soft failure."""
    failed = dev_repos.converge(
        tmp_path,
        (),
        enabled=True,
        submodule_directories=({"path": "dev/absent"},),
        effects=_effects(_Git(), _Links()),
    )

    assert failed == 1


def test_a_glob_with_no_matching_directory_is_not_a_failure(tmp_path: Path) -> None:
    """An empty expansion is the ordinary answer for a glob, not an error."""
    (tmp_path / "dev" / "present").mkdir(parents=True)

    failed = dev_repos.converge(
        tmp_path,
        (),
        enabled=True,
        submodule_directories=({"path": "dev/present/*"},),
        effects=_effects(_Git(), _Links()),
    )

    assert failed == 0


def test_a_glob_with_no_base_directory_is_reported(tmp_path: Path) -> None:
    """A pattern whose directory does not exist cannot be expanded."""
    failed = dev_repos.converge(
        tmp_path,
        (),
        enabled=True,
        submodule_directories=({"path": "dev/absent/*"},),
        effects=_effects(_Git(), _Links()),
    )

    assert failed == 1


def test_a_failed_clone_is_counted_and_the_run_continues(tmp_path: Path) -> None:
    """A clone failure is a reported line, not a stop."""
    git = _Git(clone_ok=False)

    failed = dev_repos.converge(
        tmp_path,
        (
            {"name": "bad", "target": "dev/bad", "url": "git@x:none"},
            {"name": "ok", "target": "dev/ok", "url": "git@x:ok"},
        ),
        enabled=True,
        effects=_effects(git, _Links()),
    )

    assert failed == 2
    assert [call[1] for call in git.calls] == ["git@x:none", "git@x:ok"]


def test_disable_provisions_nothing(tmp_path: Path) -> None:
    """The disabled path creates no directory at all."""
    dev_repos.converge(
        tmp_path,
        ({"name": "r", "target": "dev/r", "url": "x"},),
        enabled=False,
        effects=_effects(_Git(), _Links()),
    )

    assert not (tmp_path / "dev").exists()


def test_the_real_git_backend_keeps_both_streams(tmp_path: Path) -> None:
    """A failing git command reports its diagnostic rather than an empty string."""
    result = dev_repos.run_git("git", ("-C", str(tmp_path / "absent"), "status"))

    assert not result.ok
    assert result.output


def test_a_given_environment_is_the_whole_environment_git_sees(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The mapping reaches the child in place of the inherited one, not on top."""
    monkeypatch.setenv("NUCLEUS_TEST_SENTINEL", "inherited")
    result = dev_repos.run_git("env", (), {"GIT_SSH_COMMAND": "ssh -i fixture-key"})

    assert result.ok
    lines = result.output.splitlines()
    assert "GIT_SSH_COMMAND=ssh -i fixture-key" in lines
    # WHY the absence check: Git for Windows adds variables of its own (HOME,
    # TERM), so the output is not the mapping verbatim; a variable this process
    # exported and the mapping omits is what proves the environment was replaced.
    assert not any(line.startswith("NUCLEUS_TEST_SENTINEL=") for line in lines)
