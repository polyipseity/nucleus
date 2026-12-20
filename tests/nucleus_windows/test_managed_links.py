"""Tests for the managed link convergence.

The delete-protection pair is real on POSIX only when the platform supports an
ACL, so the tests stub it and prove the decision the implementation makes.
"""

import pathlib

import pytest

from nucleus_windows import managed_links, small

"""Public API of this module."""
__all__: tuple[str, ...] = ()


@pytest.fixture
def guard(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """Record every protection change instead of writing an ACL."""
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        small, "set_delete_protection", lambda c, p, **_k: calls.append(("set", c))
    )
    monkeypatch.setattr(
        small,
        "remove_delete_protection",
        lambda c, p, **_k: calls.append(("remove", c)),
    )
    return calls


def _repo(tmp_path: pathlib.Path, config: str, entry: str) -> pathlib.Path:
    """Write one overlay source and return the repository root."""
    path = tmp_path / "src" / "users" / "poly" / config / entry
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("content")
    (tmp_path / "src" / "users" / "default").mkdir(parents=True, exist_ok=True)
    return tmp_path


def test_a_missing_link_is_created(
    tmp_path: pathlib.Path, guard: list[tuple[str, str]]
) -> None:
    """The first run creates the link and protects it."""
    repo = _repo(tmp_path, "pi", "settings.json")
    destination = tmp_path / "home" / ".pi" / "settings.json"
    changed = managed_links.converge_links(
        (managed_links.Link(destination, "pi", "settings.json"),),
        user="poly",
        repo_root=repo,
        label="pi-agent-config",
        enabled=True,
    )
    assert changed == (destination,)
    assert destination.is_symlink()
    assert ("set", "pi-agent-config") in guard


def test_a_correct_link_is_left_alone(
    tmp_path: pathlib.Path, guard: list[tuple[str, str]]
) -> None:
    """Convergence is idempotent, so a second apply reports nothing."""
    repo = _repo(tmp_path, "pi", "settings.json")
    destination = tmp_path / "home" / "settings.json"
    link = managed_links.Link(destination, "pi", "settings.json")
    managed_links.converge_links(
        (link,), user="poly", repo_root=repo, label="pi", enabled=True
    )
    guard.clear()
    assert (
        managed_links.converge_links(
            (link,), user="poly", repo_root=repo, label="pi", enabled=True
        )
        == ()
    )
    assert guard == []


def test_a_wrong_link_is_replaced(
    tmp_path: pathlib.Path, guard: list[tuple[str, str]]
) -> None:
    """A stale link is ours to replace, so it is dropped and recreated."""
    repo = _repo(tmp_path, "pi", "settings.json")
    destination = tmp_path / "home" / "settings.json"
    destination.parent.mkdir(parents=True)
    destination.symlink_to(tmp_path / "elsewhere")
    changed = managed_links.converge_links(
        (managed_links.Link(destination, "pi", "settings.json"),),
        user="poly",
        repo_root=repo,
        label="pi",
        enabled=True,
    )
    assert changed == (destination,)
    assert destination.resolve() == (
        repo / "src" / "users" / "poly" / "pi" / "settings.json"
    )
    assert ("remove", "pi") in guard


def test_a_real_file_is_never_overwritten(
    tmp_path: pathlib.Path, guard: list[tuple[str, str]]
) -> None:
    """The user's own file is the one thing converging must not destroy."""
    repo = _repo(tmp_path, "pi", "settings.json")
    destination = tmp_path / "home" / "settings.json"
    destination.parent.mkdir(parents=True)
    destination.write_text("mine")
    with pytest.raises(managed_links.LinkError, match="is not a managed symlink"):
        managed_links.converge_links(
            (managed_links.Link(destination, "pi", "settings.json"),),
            user="poly",
            repo_root=repo,
            label="pi",
            enabled=True,
        )
    assert destination.read_text() == "mine"


def test_a_missing_source_is_an_error(
    tmp_path: pathlib.Path, guard: list[tuple[str, str]]
) -> None:
    """A link is never created to a path that does not exist."""
    repo = _repo(tmp_path, "other", "x")
    with pytest.raises(managed_links.LinkError, match="does not exist|no first-level"):
        managed_links.converge_links(
            (managed_links.Link(tmp_path / "home" / "x", "pi", "settings.json"),),
            user="poly",
            repo_root=repo,
            label="pi",
            enabled=True,
        )


def test_disabling_removes_only_managed_links(
    tmp_path: pathlib.Path, guard: list[tuple[str, str]]
) -> None:
    """Cleanup drops the links this implementation made and leaves anything else."""
    repo = _repo(tmp_path, "pi", "settings.json")
    destination = tmp_path / "home" / "settings.json"
    mine = tmp_path / "home" / "mine.json"
    mine.parent.mkdir(parents=True)
    mine.write_text("hand written")
    managed_links.converge_links(
        (managed_links.Link(destination, "pi", "settings.json"),),
        user="poly",
        repo_root=repo,
        label="pi",
        enabled=True,
    )
    changed = managed_links.converge_links(
        (
            managed_links.Link(destination, "pi", "settings.json"),
            managed_links.Link(mine, "pi", "settings.json"),
        ),
        user="poly",
        repo_root=repo,
        label="pi",
        enabled=False,
    )
    assert changed == (destination,)
    assert not destination.exists()
    assert mine.read_text() == "hand written"


def test_from_overlay_builds_one_link_per_entry() -> None:
    """The table form keeps a multi-link script a declaration."""
    links = managed_links.from_overlay({pathlib.Path("/a"): ("pi", "settings.json")})
    assert links == (managed_links.Link(pathlib.Path("/a"), "pi", "settings.json"),)


def test_a_direct_link_points_where_it_is_told(
    tmp_path: pathlib.Path, guard: list[tuple[str, str]]
) -> None:
    """An absolute source bypasses the overlay, for a shared tree."""
    source = tmp_path / ".agents" / "agents"
    source.mkdir(parents=True)
    destination = tmp_path / "home" / ".config" / "opencode" / "agents"
    changed = managed_links.converge_links(
        (managed_links.direct(destination, source),),
        user="poly",
        repo_root=tmp_path,
        label="opencode",
        enabled=True,
    )
    assert changed == (destination,)
    assert destination.resolve() == source.resolve()


def test_a_direct_link_to_nothing_is_an_error(
    tmp_path: pathlib.Path, guard: list[tuple[str, str]]
) -> None:
    """A dangling link is refused rather than created."""
    with pytest.raises(managed_links.LinkError, match="does not exist"):
        managed_links.converge_links(
            (managed_links.direct(tmp_path / "a", tmp_path / "missing"),),
            user="poly",
            repo_root=tmp_path,
            label="opencode",
            enabled=True,
        )
