"""Pin the Cursor bridges: the three link classes, the suffix map, and the skips.

The link writing runs in process and keeps three classes apart: the shared
agents bridges, the per-user overlay entries, and the IDE settings file that the
overlay owns but ``~/.cursor`` must not receive. The cases prove the IDE settings
link and the overlay skip.
"""

import sys
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from nucleus.core import process, symlinks
from nucleus_utils import editors
from tests.src.nucleus_utils.support import invoke_utils

"""Public API of this test module (empty)."""
__all__ = ()

"""The verb refuses a platform whose Cursor User directory it does not know."""
pytestmark = pytest.mark.skipif(
    not (sys.platform == "darwin" or sys.platform.startswith("linux")),
    reason="the Cursor User directory is known on Darwin and Linux only",
)


def _recorder(calls: list[tuple[str, ...]]) -> Callable[..., process.Completed]:
    """Return a ``stream.run`` stand-in that records the argv and answers zero."""

    def run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Record one command and answer it."""
        calls.append(tuple(argv))
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    return run


@pytest.fixture(autouse=True)
def flag_calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    """Record the Darwin flag commands instead of running them.

    WHY: protect sets ``uchg`` on every link it creates, and an immutable link in
    a temporary directory survives the cleanup that removes it.
    """
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(symlinks.stream, "run", _recorder(calls))
    return calls


def _home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Return a temporary home holding the shared agents tree, and point HOME at it."""
    home = tmp_path / "home"
    agents = home / ".agents"
    for name in ("agents", "instructions", "prompts", "skills"):
        (agents / name).mkdir(parents=True)
    (agents / "skills" / "writing").mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    return home


def _repo(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Write a checkout with a default cursor overlay and return its root."""
    repo = tmp_path / "repo"
    config = repo / "src" / "users" / "default" / "cursor"
    config.mkdir(parents=True)
    (repo / "src" / "flake.nix").write_text("", encoding="utf-8")
    for name in ("hooks.json", "mcp.json", "settings.json"):
        (config / name).write_text("{}\n", encoding="utf-8")
    monkeypatch.setattr(editors.repo, "repository_root", lambda: repo)
    # WHY: the verb exports the live root it resolved, and setting the same value
    # through monkeypatch is what restores the process environment afterwards.
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", str(repo))
    return repo


def _arguments(repo: Path) -> tuple[str, ...]:
    """Return the sync-cursor argv for one checkout."""
    return ("sync-cursor", "--repo-root", str(repo), "--user", "default")


def _overlay(repo: Path) -> Path:
    """Return the default cursor overlay directory under ``repo``."""
    return repo / "src" / "users" / "default" / "cursor"


def _sources(home: Path) -> None:
    """Write one mapped source file per bridged agents directory."""
    agents = home / ".agents"
    (agents / "instructions" / "one.instructions.md").write_text("a", encoding="utf-8")
    (agents / "agents" / "two.agent.md").write_text("b", encoding="utf-8")
    (agents / "prompts" / "three.prompt.md").write_text("c", encoding="utf-8")


def test_the_three_link_classes_converge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Skills, each suffix-mapped file, every overlay entry, and the IDE settings."""
    home = _home(monkeypatch, tmp_path)
    repo = _repo(monkeypatch, tmp_path)
    _sources(home)
    agents = home / ".agents"
    cursor = home / ".cursor"

    assert invoke_utils(editors, _arguments(repo)) == 0

    assert (cursor / "skills").readlink() == agents / "skills"
    assert (cursor / "rules" / "one.mdc").readlink() == (
        agents / "instructions" / "one.instructions.md"
    )
    assert (cursor / "agents" / "two.md").readlink() == (
        agents / "agents" / "two.agent.md"
    )
    assert (cursor / "commands" / "three.md").readlink() == (
        agents / "prompts" / "three.prompt.md"
    )
    assert (cursor / "mcp.json").readlink() == _overlay(repo) / "mcp.json"
    assert (cursor / "hooks.json").readlink() == _overlay(repo) / "hooks.json"


def test_the_ide_settings_link_lands_in_the_user_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The overlay settings.json is linked where the IDE reads it, not into ~/.cursor."""
    home = _home(monkeypatch, tmp_path)
    repo = _repo(monkeypatch, tmp_path)

    assert invoke_utils(editors, _arguments(repo)) == 0

    ide_settings = editors._ide_user_dir() / "settings.json"
    assert ide_settings.readlink() == _overlay(repo) / "settings.json"
    assert not (home / ".cursor" / "settings.json").is_symlink()


def test_a_second_apply_reports_no_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every class converges a second time without writing or reporting a link."""
    home = _home(monkeypatch, tmp_path)
    repo = _repo(monkeypatch, tmp_path)
    _sources(home)
    assert invoke_utils(editors, _arguments(repo)) == 0
    capsys.readouterr()

    assert invoke_utils(editors, _arguments(repo)) == 0
    assert "linked" not in capsys.readouterr().out


def test_a_mapped_link_is_dropped_when_its_source_is_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A bridge whose agents file is gone is removed, so the IDE reads no stale rule."""
    home = _home(monkeypatch, tmp_path)
    repo = _repo(monkeypatch, tmp_path)
    _sources(home)
    source = home / ".agents" / "instructions" / "one.instructions.md"
    link = home / ".cursor" / "rules" / "one.mdc"
    assert invoke_utils(editors, _arguments(repo)) == 0
    assert link.is_symlink()
    capsys.readouterr()

    source.unlink()

    assert invoke_utils(editors, _arguments(repo)) == 0
    assert not link.is_symlink()
    assert "removed stale symlink for one.mdc" in capsys.readouterr().out


def test_a_mapped_link_to_a_live_source_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same sweep leaves a bridge whose agents file still exists."""
    home = _home(monkeypatch, tmp_path)
    repo = _repo(monkeypatch, tmp_path)
    _sources(home)
    link = home / ".cursor" / "rules" / "one.mdc"
    assert invoke_utils(editors, _arguments(repo)) == 0

    assert invoke_utils(editors, _arguments(repo)) == 0
    assert link.readlink() == (
        home / ".agents" / "instructions" / "one.instructions.md"
    )


def test_a_real_file_at_a_mapped_link_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unmanaged file is never replaced, and the operator is told how to clear it."""
    home = _home(monkeypatch, tmp_path)
    repo = _repo(monkeypatch, tmp_path)
    _sources(home)
    occupied = home / ".cursor" / "rules" / "one.mdc"
    occupied.parent.mkdir(parents=True)
    occupied.write_text("mine\n", encoding="utf-8")

    assert invoke_utils(editors, _arguments(repo)) == 1
    assert occupied.read_text(encoding="utf-8") == "mine\n"
    assert "remove it and re-run apply" in capsys.readouterr().err


def test_a_real_file_at_an_overlay_link_is_refused_with_the_merge_advice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An overlay entry's content can be merged into the source, so that is the advice."""
    home = _home(monkeypatch, tmp_path)
    repo = _repo(monkeypatch, tmp_path)
    occupied = home / ".cursor" / "mcp.json"
    occupied.parent.mkdir(parents=True)
    occupied.write_text("mine\n", encoding="utf-8")

    assert invoke_utils(editors, _arguments(repo)) == 1
    assert occupied.read_text(encoding="utf-8") == "mine\n"
    assert "merge any wanted content into the source entry" in capsys.readouterr().err


def test_a_missing_agents_tree_fails_the_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The bridges read the shared tree, so its absence is a failed step."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    repo = _repo(monkeypatch, tmp_path)

    assert invoke_utils(editors, _arguments(repo)) == 1
    # WHY the new name: the agents tree is converged by ``nucleus utils agents
    # sync-config`` now, and a hint naming a retired script sends the reader nowhere.
    assert "nucleus utils agents sync-config" in capsys.readouterr().err


def test_a_file_at_the_cursor_directory_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A real file where ~/.cursor belongs is not replaced by a directory."""
    home = _home(monkeypatch, tmp_path)
    repo = _repo(monkeypatch, tmp_path)
    (home / ".cursor").write_text("mine\n", encoding="utf-8")

    assert invoke_utils(editors, _arguments(repo)) == 1
    assert "exists but is not a directory" in capsys.readouterr().err


def test_a_symlinked_mapped_directory_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A symlink where a real rules directory belongs would write through it."""
    home = _home(monkeypatch, tmp_path)
    repo = _repo(monkeypatch, tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (home / ".cursor").mkdir()
    (home / ".cursor" / "rules").symlink_to(elsewhere)

    assert invoke_utils(editors, _arguments(repo)) == 1
    assert "expected a real directory for managed file symlinks" in (
        capsys.readouterr().err
    )
    assert not (elsewhere / "one.mdc").exists()


def test_an_unknown_platform_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The IDE settings link is not deployed where the IDE has no known directory."""
    _home(monkeypatch, tmp_path)
    repo = _repo(monkeypatch, tmp_path)
    monkeypatch.setattr(editors.sys, "platform", "win32")

    assert invoke_utils(editors, _arguments(repo)) == 1
    assert "unsupported platform for the Cursor IDE settings symlink" in (
        capsys.readouterr().err
    )


def test_every_written_link_is_protected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, flag_calls: list[tuple[str, ...]]
) -> None:
    """A fresh link is hardened on Darwin, so a later apply must clear it first."""
    home = _home(monkeypatch, tmp_path)
    repo = _repo(monkeypatch, tmp_path)
    _sources(home)
    monkeypatch.setattr(symlinks.sys, "platform", "darwin")

    assert invoke_utils(editors, _arguments(repo)) == 0
    assert len(flag_calls) == 7
    assert all(call[2] == "uchg" for call in flag_calls)


def test_a_missing_option_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    """A partial request is never converged."""
    assert invoke_utils(editors, ("sync-cursor", "--repo-root", "/tmp")) == 2
    assert "missing required option: --user" in capsys.readouterr().err
