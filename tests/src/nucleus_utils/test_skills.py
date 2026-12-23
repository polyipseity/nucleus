"""Behaviour of ``skills``: the fetched-skill verb the activation calls."""

import json
import stat
import sys
from pathlib import Path

import pytest

from nucleus_utils import skills
from tests.scripts_support import REPO_ROOT
from tests.src.nucleus_utils.support import point_home

"""Public API of this test module (empty)."""
__all__: tuple[str, ...] = ()

"""The harness reference recording project skill scope."""
_SKILL_GUIDANCE = (
    REPO_ROOT / ".agents/skills/nucleus-harness/references/agents-and-skills.md"
)


def _checkout(root: Path, slugs: list[str]) -> Path:
    """Write the default overlay manifest under ``root`` and return that root."""
    manifest = root / "src" / "users" / "default" / "agents" / "clawhub-skills.json"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps({"skills": slugs}), encoding="utf-8")
    return root


def _home(monkeypatch: pytest.MonkeyPatch, root: Path) -> Path:
    """Point the home at ``root`` so the verb converges a temporary profile."""
    point_home(monkeypatch, root)
    return root / ".agents" / "skills"


def _writable(root: Path) -> None:
    """Restore owner write permission so the temporary profile can be cleaned up."""
    for path in (root, *root.rglob("*")):
        path.chmod(path.stat().st_mode | stat.S_IWUSR)


def _clawhub(monkeypatch: pytest.MonkeyPatch, bin_dir: Path) -> None:
    """Put a ``clawhub`` stub first on ``PATH`` that writes the skill it is given."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    stub = bin_dir / "clawhub"
    stub.write_text(
        "#!/bin/sh\n"
        'workdir=""\n'
        'previous=""\n'
        'slug=""\n'
        "for argument do\n"
        '  if [ "$previous" = "--workdir" ]; then workdir="$argument"; fi\n'
        '  previous="$argument"\n'
        '  slug="$argument"\n'
        "done\n"
        'mkdir -p "$workdir/$slug/.clawhub"\n'
        'printf "{}" >"$workdir/$slug/.clawhub/origin.json"\n'
    )
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")


@pytest.mark.skipif(
    sys.platform == "win32", reason="the clawhub stub is a POSIX shell script"
)
def test_the_verb_installs_each_listed_slug_read_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every listed slug is fetched, and the installed tree is write-locked."""
    checkout = _checkout(tmp_path / "repo", ["alpha"])
    install_dir = _home(monkeypatch, tmp_path)
    _clawhub(monkeypatch, tmp_path / "bin")
    assert skills.run(("clawhub", str(checkout), "test-user")) == 0
    marker = install_dir / "alpha" / ".clawhub" / "origin.json"
    assert marker.is_file()
    assert not stat.S_IMODE(marker.stat().st_mode) & stat.S_IWUSR
    _writable(install_dir)


@pytest.mark.skipif(
    sys.platform == "win32", reason="the clawhub stub is a POSIX shell script"
)
def test_the_verb_removes_a_dropped_fetched_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A marked directory the manifest no longer lists is pruned."""
    checkout = _checkout(tmp_path / "repo", ["alpha"])
    install_dir = _home(monkeypatch, tmp_path)
    _clawhub(monkeypatch, tmp_path / "bin")
    dropped = install_dir / "dropped" / ".clawhub"
    dropped.mkdir(parents=True)
    (dropped / "origin.json").write_text("{}")
    unmarked = install_dir / "unmarked"
    unmarked.mkdir(parents=True)
    assert skills.run(("clawhub", str(checkout), "test-user")) == 0
    assert not dropped.parent.exists()
    assert unmarked.is_dir()
    _writable(install_dir)


def test_an_unknown_verb_exits_non_zero(capsys: pytest.CaptureFixture[str]) -> None:
    """A mistyped verb reports itself instead of converging nothing."""
    assert skills.run(("fetched",)) == 1
    captured = capsys.readouterr()
    assert "unknown verb: fetched" in captured.err
    assert captured.out == ""


def test_the_manifest_verb_needs_a_checkout_and_a_user(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A missing argument refuses the verb rather than guessing the paths."""
    assert skills.run(("clawhub", "only-one-argument")) == 1
    assert "usage: nucleus utils skills" in capsys.readouterr().err


def _overlay(root: Path, names: tuple[str, ...]) -> Path:
    """Create a checkout whose agents overlay carries one skill per name."""
    for name in names:
        (root / "src" / "users" / "default" / "agents" / "skills" / name).mkdir(
            parents=True
        )
    (root / "src" / "flake.nix").write_text("{}")
    return root


def test_committed_links_each_overlay_skill(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each committed skill directory becomes one link in the profile."""
    checkout = _overlay(tmp_path / "repo", ("humanizer", "writing-lint"))
    install_dir = _home(monkeypatch, tmp_path)
    monkeypatch.delenv("NUCLEUS_REPO_ROOT", raising=False)
    assert skills.run(("committed", str(checkout), "test-user")) == 0
    assert (install_dir / "humanizer").resolve() == (
        checkout / "src/users/default/agents/skills/humanizer"
    ).resolve()
    assert (install_dir / "writing-lint").is_symlink()


def test_committed_layers_an_extra_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The extra source's skills land beside the overlay's own."""
    checkout = _overlay(tmp_path / "repo", ("humanizer",))
    extra = tmp_path / "superpowers" / "skills"
    (extra / "brainstorming").mkdir(parents=True)
    install_dir = _home(monkeypatch, tmp_path)
    assert skills.run(("committed", str(checkout), "test-user", str(extra))) == 0
    assert (install_dir / "brainstorming").resolve() == (
        extra / "brainstorming"
    ).resolve()


def test_committed_refuses_a_real_directory_in_the_way(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A fetched download is never overwritten by a committed link."""
    checkout = _overlay(tmp_path / "repo", ("humanizer",))
    install_dir = _home(monkeypatch, tmp_path)
    (install_dir / "humanizer").mkdir(parents=True)
    assert skills.run(("committed", str(checkout), "test-user")) == 1
    assert "is a real directory" in capsys.readouterr().err
    assert not (install_dir / "humanizer").is_symlink()


def test_workspace_skill_scope_guidance_is_recorded() -> None:
    """The harness guide keeps workspace-scoped skills in project scope."""
    text = _SKILL_GUIDANCE.read_text(encoding="utf-8")
    assert "Workspace-scoped skills belong to project scope" in text, (
        "missing workspace skill scope guidance"
    )
