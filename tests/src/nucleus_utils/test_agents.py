"""Behaviour of ``agents``: the four POSIX agent-tree convergence steps."""

from pathlib import Path, PurePosixPath

import pytest

from nucleus.core import roots
from nucleus_utils import agents
from tests.src.nucleus_utils.support import invoke_utils, point_home

"""Public API of this test module (empty)."""
__all__: tuple[str, ...] = ()

"""The repository root, three levels up from this test file's directory."""
_REPO_ROOT = Path(__file__).resolve().parents[3]


def _checkout(root: Path) -> Path:
    """Create a checkout whose agents and opencode overlays carry one entry each."""
    overlay = root / "src" / "users" / "default"
    (overlay / "agents" / "agents").mkdir(parents=True)
    (overlay / "agents" / "instructions").mkdir()
    (overlay / "agents" / "skills" / "humanizer").mkdir(parents=True)
    (overlay / "agents" / "pi-extensions").mkdir()
    (overlay / "opencode").mkdir()
    (overlay / "opencode" / "opencode.jsonc").write_text("{}")
    (root / "src" / "flake.nix").write_text("{}")
    return root


def _home(monkeypatch: pytest.MonkeyPatch, root: Path) -> Path:
    """Point the home, the USER root, and the checkout hint at ``root``'s tree."""
    home = root / "home"
    home.mkdir(parents=True)
    point_home(monkeypatch, home)
    monkeypatch.setenv(roots.USER_ROOT_ENV, str(root / "root"))
    monkeypatch.delenv("NUCLEUS_HOST", raising=False)
    # WHY: the product publishes the checkout as NUCLEUS_REPO_ROOT, which
    # outlives the test and would point every later registry read at a deleted
    # temporary tree. Registering the absent value restores it at teardown.
    monkeypatch.delenv("NUCLEUS_REPO_ROOT", raising=False)
    return home


def test_sync_config_links_each_overlay_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every overlay directory becomes one link, and the owned entry does not."""
    checkout = _checkout(tmp_path / "repo")
    home = _home(monkeypatch, tmp_path)
    assert invoke_utils(agents, ("sync-config", str(checkout), "test-user")) == 0
    assert (home / ".agents" / "agents").resolve() == (
        checkout / "src/users/default/agents/agents"
    ).resolve()
    assert (home / ".agents" / "instructions").is_symlink()
    assert (home / ".agents" / "pi-extensions").resolve() == (
        checkout / "src/users/default/agents/pi-extensions"
    ).resolve()
    assert not (home / ".agents" / "skills").exists()


def test_sync_config_bridges_the_opencode_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The opencode config is linked onto the resolved checkout file."""
    checkout = _checkout(tmp_path / "repo")
    home = _home(monkeypatch, tmp_path)
    assert invoke_utils(agents, ("sync-config", str(checkout), "test-user")) == 0
    assert (home / ".config" / "opencode" / "opencode.jsonc").resolve() == (
        checkout / "src/users/default/opencode/opencode.jsonc"
    ).resolve()


def test_sync_config_refuses_a_file_where_the_tree_belongs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Something that is not a directory at ``~/.agents`` stops the step."""
    checkout = _checkout(tmp_path / "repo")
    home = _home(monkeypatch, tmp_path)
    (home / ".agents").write_text("not a directory\n")
    assert invoke_utils(agents, ("sync-config", str(checkout), "test-user")) == 1
    assert "exists but is not a directory" in capsys.readouterr().err


def test_sync_config_drops_a_link_whose_source_is_gone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A managed link into the overlay is removed once its entry is deleted."""
    checkout = _checkout(tmp_path / "repo")
    home = _home(monkeypatch, tmp_path)
    assert invoke_utils(agents, ("sync-config", str(checkout), "test-user")) == 0
    stale = home / ".agents" / "instructions"
    source = checkout / "src/users/default/agents/instructions"
    source.rmdir()
    assert invoke_utils(agents, ("sync-config", str(checkout), "test-user")) == 0
    assert not stale.exists()
    assert not stale.is_symlink()


def test_sync_config_leaves_a_link_no_overlay_entry_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A link outside the overlay is not this step's to remove."""
    checkout = _checkout(tmp_path / "repo")
    home = _home(monkeypatch, tmp_path)
    (home / ".agents").mkdir()
    (home / ".agents" / "elsewhere").symlink_to(tmp_path / "gone")
    assert invoke_utils(agents, ("sync-config", str(checkout), "test-user")) == 0
    assert (home / ".agents" / "elsewhere").is_symlink()


def test_sync_pi_seeds_the_agent_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each seeded entry is a writable link into the live checkout."""
    checkout = _checkout(tmp_path / "repo")
    pi = checkout / "src" / "users" / "default" / "pi"
    for entry in ("extensions", "npm"):
        (pi / entry).mkdir(parents=True)
    (pi / "settings.json").write_text("{}")
    (pi / "npm" / "bunfig.toml").write_text("")
    (pi / "web-search.json").write_text("{}")
    home = _home(monkeypatch, tmp_path)
    assert invoke_utils(agents, ("sync-pi", str(checkout))) == 0
    assert (home / ".pi" / "agent" / "settings.json").resolve() == (
        pi / "settings.json"
    ).resolve()
    assert (home / ".pi" / "agent" / "npm" / "bunfig.toml").is_symlink()
    assert (home / ".pi" / "web-search.json").resolve() == (
        pi / "web-search.json"
    ).resolve()


def test_sync_pi_warns_about_a_real_superpowers_extension(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A real file where the extension link belongs is reported, not replaced."""
    checkout = _checkout(tmp_path / "repo")
    pi = checkout / "src" / "users" / "default" / "pi"
    for entry in ("extensions", "npm"):
        (pi / entry).mkdir(parents=True)
    (pi / "settings.json").write_text("{}")
    (pi / "web-search.json").write_text("{}")
    (pi / "npm" / "bunfig.toml").write_text("")
    home = _home(monkeypatch, tmp_path)
    assert invoke_utils(agents, ("sync-pi", str(checkout))) == 0
    extension = home / ".pi" / "agent" / "extensions" / "superpowers.ts"
    extension.write_text("// mine\n")
    assert invoke_utils(agents, ("sync-pi", str(checkout))) == 0
    assert "is not a managed symlink" in capsys.readouterr().err
    assert extension.read_text() == "// mine\n"


def test_link_superpowers_points_the_user_root_at_the_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The checkout link names the pinned source verbatim."""
    _home(monkeypatch, tmp_path)
    source = tmp_path / "store" / "superpowers"
    source.mkdir(parents=True)
    assert invoke_utils(agents, ("link-superpowers", str(source))) == 0
    link = tmp_path / "root" / "plugins" / "superpowers"
    assert link.is_symlink()
    assert link.resolve() == source.resolve()


def test_link_superpowers_is_idempotent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A converged link is reported and left alone."""
    _home(monkeypatch, tmp_path)
    source = tmp_path / "store" / "superpowers"
    source.mkdir(parents=True)
    assert invoke_utils(agents, ("link-superpowers", str(source))) == 0
    capsys.readouterr()
    assert invoke_utils(agents, ("link-superpowers", str(source))) == 0
    assert "already converged" in capsys.readouterr().out


def test_link_superpowers_accepts_a_link_that_reaches_the_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A link spelled through a redundant ``..`` is converged, so it is not rewritten.

    WHY: Windows reports a stored absolute target in its extended-length form, so
    only resolving both sides states the same rule on every host.
    """
    _home(monkeypatch, tmp_path)
    source = tmp_path / "store" / "superpowers"
    source.mkdir(parents=True)
    link = tmp_path / "root" / "plugins" / "superpowers"
    link.parent.mkdir(parents=True)
    link.symlink_to(source / ".." / "superpowers")

    assert invoke_utils(agents, ("link-superpowers", str(source))) == 0
    assert "already converged" in capsys.readouterr().out


def test_link_superpowers_refuses_a_real_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A real checkout is never replaced by a link, because a clone lives there."""
    _home(monkeypatch, tmp_path)
    source = tmp_path / "store" / "superpowers"
    source.mkdir(parents=True)
    (tmp_path / "root" / "plugins" / "superpowers").mkdir(parents=True)
    assert invoke_utils(agents, ("link-superpowers", str(source))) == 1
    assert "is not a symlink" in capsys.readouterr().err


def test_sync_pi_refuses_a_checkout_without_the_extension(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pinned checkout that does not carry the extension stops the step, naming it."""
    checkout = _checkout(tmp_path / "repo")
    pi = checkout / "src" / "users" / "default" / "pi"
    for entry in ("extensions", "npm"):
        (pi / entry).mkdir(parents=True)
    (pi / "settings.json").write_text("{}")
    (pi / "npm" / "bunfig.toml").write_text("")
    (pi / "web-search.json").write_text("{}")
    _home(monkeypatch, tmp_path)
    (tmp_path / "root" / "plugins" / "superpowers").mkdir(parents=True)
    assert invoke_utils(agents, ("sync-pi", str(checkout))) == 1
    assert ".pi/extensions/superpowers.ts" in capsys.readouterr().err


def test_link_superpowers_opencode_refuses_a_checkout_without_the_plugin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pinned checkout that does not carry the plugin stops the step, naming it."""
    _home(monkeypatch, tmp_path)
    (tmp_path / "root" / "plugins" / "superpowers").mkdir(parents=True)
    assert invoke_utils(agents, ("link-superpowers-opencode",)) == 1
    assert ".opencode/plugins/superpowers.js" in capsys.readouterr().err


def test_link_superpowers_opencode_skips_an_absent_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A missing plugin is not a failed state, so nothing is linked."""
    home = _home(monkeypatch, tmp_path)
    assert invoke_utils(agents, ("link-superpowers-opencode",)) == 0
    assert (home / ".opencode" / "plugins").is_dir()
    assert not (home / ".opencode" / "plugins" / "superpowers").exists()


def test_link_superpowers_opencode_links_the_plugin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The bridge points at the file inside the USER root's checkout link."""
    home = _home(monkeypatch, tmp_path)
    plugin = tmp_path / "root" / "plugins" / "superpowers" / ".opencode"
    (plugin / "plugins").mkdir(parents=True)
    (plugin / "plugins" / "superpowers.js").write_text("// plugin\n")
    assert invoke_utils(agents, ("link-superpowers-opencode",)) == 0
    link = home / ".opencode" / "plugins" / "superpowers"
    assert link.resolve() == (plugin / "plugins" / "superpowers.js").resolve()


def test_the_skips_name_only_the_directory_the_step_owns() -> None:
    """The only entry another step owns is skills, so no skip names anything else."""
    assert agents._AGENTS_SKIPS == frozenset({"skills"})
    docstring = agents.__doc__
    assert docstring is not None
    assert "pi-extensions" not in docstring


def test_every_pi_seed_source_exists_in_the_real_checkout() -> None:
    """Every seed source the activation resolves exists in this repository."""
    missing = [
        source
        for source in (agents._pi_source(entry) for entry in agents._PI_SEEDS)
        if not (_REPO_ROOT / source).exists()
    ]
    assert missing == []


def test_the_pi_source_is_spelled_posix_on_every_host() -> None:
    """The reported seed path carries ``/`` separators, whoever asks for it."""
    for entry in (*agents._PI_SEEDS, (agents._WEB_SEARCH,)):
        source = agents._pi_source(entry)
        assert (
            source == PurePosixPath("src", "users", "default", "pi", *entry).as_posix()
        )
        assert "\\" not in source


def test_an_unknown_verb_exits_non_zero(capsys: pytest.CaptureFixture[str]) -> None:
    """A mistyped verb reports itself instead of converging nothing."""
    assert invoke_utils(agents, ("sync-pi-agent",)) == 2
    assert "unknown command 'sync-pi-agent'" in capsys.readouterr().err


def test_a_verb_without_its_arguments_is_refused(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A missing argument refuses the verb rather than guessing a path."""
    assert invoke_utils(agents, ("sync-config", "only-one")) == 2
    assert "usage: nucleus utils agents sync-config" in capsys.readouterr().err
