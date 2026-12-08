"""The pinned superpowers plugin checkout and the links onto it."""

import json
from pathlib import Path

import pytest

from nucleus.core import process
from nucleus_windows import superpowers

"""Public API of this module."""
__all__: tuple[str, ...] = ()


class _Fakes:
    """Every effect the convergence needs, recording what was asked of it."""

    def __init__(
        self, *, head: str | None = None, fails: str = "", lands: str | None = None
    ) -> None:
        """Bind the checkout state, the command that should fail, and the landed revision."""
        self.head_value = head
        self.fails = fails
        self.lands = lands
        self.calls: list[str] = []
        self.links: list[tuple[Path, Path]] = []
        self.removed: list[Path] = []
        self.occupied: dict[Path, superpowers._Kind] = {}

    def effects(self) -> superpowers._Effects:
        """Return the effects bound to these fakes."""
        return superpowers._Effects(
            clone=self.clone,
            checkout=self.checkout,
            fetch=self.fetch,
            head=self.head,
            link=self.link,
            link_state=self.link_state,
            remove=self.remove,
            remove_protection=self.remove_protection,
            set_protection=self.set_protection,
        )

    def _done(self, what: str, ok: bool = True) -> process.Completed:
        """Record ``what`` and answer the result it should have."""
        self.calls.append(what)
        return process.Completed(
            argv=(what,), returncode=0 if ok else 1, stdout="", stderr=""
        )

    def clone(self, source: str, target: Path) -> process.Completed:
        """Record the clone and answer its result."""
        return self._done(f"clone {source}", self.fails != "clone")

    def checkout(self, target: Path, rev: str) -> process.Completed:
        """Record the checkout, landing the checkout on ``rev`` unless it fails."""
        done = self._done(f"checkout {rev}", self.fails != "checkout")
        if done.ok:
            self.head_value = rev if self.lands is None else self.lands
        return done

    def fetch(self, target: Path) -> process.Completed:
        """Record the fetch and answer its result."""
        return self._done("fetch", self.fails != "fetch")

    def head(self, checkout: Path) -> str | None:
        """Answer the checkout's revision, raising the expected one after a checkout."""
        self.calls.append("head")
        return self.head_value

    def link(self, target: Path, source: Path) -> None:
        """Record the link that would be created."""
        self.links.append((target, source))

    def link_state(self, path: Path) -> superpowers._Kind | None:
        """Answer what occupies ``path``."""
        self.calls.append(f"state {path}")
        return self.occupied.get(path)

    def remove(self, path: Path) -> None:
        """Record the path that would be removed."""
        self.removed.append(path)

    def remove_protection(self, label: str, path: Path) -> None:
        """Record the clear of the delete protection."""
        self.calls.append(f"unprotect {path}")

    def set_protection(self, label: str, path: Path) -> None:
        """Record the application of the delete protection."""
        self.calls.append(f"protect {path}")


def _repo(tmp_path: Path, *, pin: dict[str, str] | None = None) -> Path:
    """Write a lockfile carrying ``pin`` and return the repository root."""
    lockfile = tmp_path / "src" / "lockfiles" / "lockfile.json"
    lockfile.parent.mkdir(parents=True, exist_ok=True)
    record = {"source": "https://example.invalid/superpowers", "rev": "abc123"}
    if pin is not None:
        record = pin
    lockfile.write_text(json.dumps({"cursor": {"superpowers": record}}))
    return tmp_path


def _environ(tmp_path: Path) -> dict[str, str]:
    """Return an environment whose profile is inside ``tmp_path``."""
    home = tmp_path / "home"
    return {
        "HOME": str(home),
        "LOCALAPPDATA": str(home / "AppData" / "Local"),
        "USERPROFILE": str(home),
    }


def _checkout(tmp_path: Path) -> Path:
    """Return the checkout path the USER root resolves to."""
    root = Path(_environ(tmp_path)["LOCALAPPDATA"]) / "nucleus"
    return root / "plugins" / "superpowers"


def _converge(tmp_path: Path, fakes: _Fakes, *, enabled: bool = True, pin=None) -> None:
    """Converge against the fakes with a profile inside ``tmp_path``."""
    if fakes.head_value is not None:
        (_checkout(tmp_path) / ".git").mkdir(parents=True, exist_ok=True)
    superpowers.converge(
        _repo(tmp_path, pin=pin),
        enabled=enabled,
        environ=_environ(tmp_path),
        effects=fakes.effects(),
    )


def test_a_missing_lockfile_names_the_path(tmp_path):
    """A repository without the lockfile cannot pin the plugin."""
    with pytest.raises(superpowers.SuperpowersError, match="lockfile not found"):
        superpowers.converge(tmp_path, enabled=True, environ=_environ(tmp_path))


def test_a_lockfile_without_the_record_names_the_path(tmp_path):
    """A lockfile that declares no cursor.superpowers pin is refused."""
    lockfile = tmp_path / "src" / "lockfiles" / "lockfile.json"
    lockfile.parent.mkdir(parents=True)
    lockfile.write_text(json.dumps({"cursor": {}}))
    with pytest.raises(
        superpowers.SuperpowersError, match="must declare cursor.superpowers"
    ):
        superpowers.converge(tmp_path, enabled=True, environ=_environ(tmp_path))


def test_a_pin_without_a_revision_is_refused(tmp_path):
    """A source alone does not reproduce the plugin's content."""
    fakes = _Fakes()
    with pytest.raises(superpowers.SuperpowersError, match="must declare rev"):
        _converge(
            tmp_path, fakes, pin={"source": "https://example.invalid/x", "rev": " "}
        )


def test_a_checkout_already_at_the_revision_skips_the_fetch(tmp_path):
    """The common case fetches nothing and still links."""
    fakes = _Fakes(head="abc123")
    _converge(tmp_path, fakes)
    assert "fetch" not in fakes.calls
    assert "clone https://example.invalid/superpowers" not in fakes.calls


def test_a_fresh_checkout_clones_then_checks_out(tmp_path):
    """A repository with no checkout yet clones the pinned source."""
    fakes = _Fakes(head=None)
    _converge(tmp_path, fakes)
    assert "clone https://example.invalid/superpowers" in fakes.calls
    assert "checkout abc123" in fakes.calls


def test_an_existing_checkout_at_another_revision_fetches_then_checks_out(tmp_path):
    """An out-of-date checkout fetches rather than cloning again."""
    fakes = _Fakes(head="def456")
    _converge(tmp_path, fakes)
    assert "fetch" in fakes.calls
    assert "checkout abc123" in fakes.calls


def test_a_failed_clone_is_an_error(tmp_path):
    """A clone that fails leaves no checkout, so the step has to stop."""
    with pytest.raises(superpowers.SuperpowersError, match="git clone"):
        _converge(tmp_path, _Fakes(head=None, fails="clone"))


def test_a_failed_fetch_is_an_error(tmp_path):
    """A fetch that fails cannot converge the checkout."""
    fakes = _Fakes(head="def456", fails="fetch")
    with pytest.raises(superpowers.SuperpowersError, match="git fetch origin"):
        _converge(tmp_path, fakes)


def test_a_checkout_that_misses_the_revision_is_an_error(tmp_path):
    """Landing on another revision would make the plugin unreproducible."""
    fakes = _Fakes(head="def456", lands="def456")
    with pytest.raises(
        superpowers.SuperpowersError, match="not at the pinned revision"
    ):
        _converge(tmp_path, fakes)


def test_a_directory_that_is_no_checkout_is_refused(tmp_path):
    """An unrelated tree at the checkout path is never cloned over."""
    checkout = _checkout(tmp_path)
    checkout.mkdir(parents=True)
    (checkout / "kept.txt").write_text("content")
    with pytest.raises(superpowers.SuperpowersError, match="is not a git checkout"):
        _converge(tmp_path, _Fakes(head=None))


def test_a_foreign_path_at_a_link_is_refused(tmp_path):
    """A real file where a managed link belongs is never replaced."""
    fakes = _Fakes(head="abc123")
    home = Path(_environ(tmp_path)["USERPROFILE"])
    pi_link = home / ".pi" / "agent" / "extensions" / "superpowers.ts"
    fakes.occupied[pi_link] = "checkout"
    with pytest.raises(superpowers.SuperpowersError, match="refusing to overwrite"):
        _converge(tmp_path, fakes)


def test_both_links_are_created_at_the_checkout_paths(tmp_path):
    """The enable path links Pi and opencode onto the checkout."""
    fakes = _Fakes(head="abc123")
    _converge(tmp_path, fakes)
    home = Path(_environ(tmp_path)["USERPROFILE"])
    assert [target for target, _ in fakes.links] == [
        home / ".pi" / "agent" / "extensions" / "superpowers.ts",
        home / ".opencode" / "plugins" / "superpowers",
    ]


def test_disable_removes_the_managed_links_and_the_checkout(tmp_path):
    """The disable path takes the links and the checkout away."""
    fakes = _Fakes(head="abc123")
    home = Path(_environ(tmp_path)["USERPROFILE"])
    checkout = _checkout(tmp_path)
    (checkout / ".git").mkdir(parents=True)
    pi_link = home / ".pi" / "agent" / "extensions" / "superpowers.ts"
    fakes.occupied[pi_link] = "link"
    _converge(tmp_path, fakes, enabled=False)
    assert pi_link in fakes.removed
    assert checkout in fakes.removed


def test_disable_leaves_a_foreign_link_in_place(tmp_path):
    """A path that is not a managed link survives the disable path."""
    fakes = _Fakes()
    home = Path(_environ(tmp_path)["USERPROFILE"])
    pi_link = home / ".pi" / "agent" / "extensions" / "superpowers.ts"
    fakes.occupied[pi_link] = "checkout"
    _converge(tmp_path, fakes, enabled=False)
    assert pi_link not in fakes.removed
