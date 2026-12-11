"""Tests that the completion generator reproduces the committed tree exactly."""

import json
from pathlib import Path

import pytest

from nucleus_check.completions import generate

"""Public API of this test module (empty)."""
__all__ = ()

"""The repository root, from this file's location."""
_REPO_ROOT = Path(__file__).resolve().parents[3]

"""The managed completion directory."""
_ZSH_DIR = _REPO_ROOT / "src/modules/completions/zsh"


def test_render_reproduces_every_committed_file() -> None:
    """Regenerating emits exactly the bytes the tree carries, and no fewer."""
    rendered = generate.render_all(_REPO_ROOT)
    committed = {path.name for path in _ZSH_DIR.iterdir() if path.is_file()}
    assert set(rendered) == committed
    for name, text in rendered.items():
        assert (_ZSH_DIR / name).read_text(encoding="utf-8") == text, name


def test_check_passes_and_names_nothing(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The tree is current, so check mode reports success."""
    assert generate.main(("--check",)) == 0
    assert "all generated completion files match the tree" in capsys.readouterr().out


def _copy_tree(tmp_path: Path) -> Path:
    """Copy the committed spec, manifest, profile, and completions into a scratch root."""
    for relative in (
        "src/modules/completions/nucleus-cli-spec.json",
        "src/modules/completions/nucleus-apps.json",
        "src/scripts/shell/profile.ps1.in",
    ):
        source = _REPO_ROOT / relative
        destination = tmp_path / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    zsh = tmp_path / "src/modules/completions/zsh"
    zsh.mkdir(parents=True)
    for path in _ZSH_DIR.iterdir():
        if path.is_file():
            (zsh / path.name).write_bytes(path.read_bytes())
    return tmp_path


def test_render_inventory_reproduces_the_profile_region() -> None:
    """Regenerating emits exactly the inventory bytes the profile carries."""
    profile = (_REPO_ROOT / "src/scripts/shell/profile.ps1.in").read_text(
        encoding="utf-8"
    )
    begin = profile.index(generate._INVENTORY_BEGIN) + len(generate._INVENTORY_BEGIN)
    end = profile.index(generate._INVENTORY_END)

    assert profile[begin:end] == "\n" + generate.render_inventory(_REPO_ROOT, "\n")


def test_check_reports_a_stale_flag_value(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """One flag the spec no longer implies fails check mode and names the profile."""
    root = _copy_tree(tmp_path)
    profile = root / "src/scripts/shell/profile.ps1.in"
    text = profile.read_text(encoding="utf-8")
    assert "'--ai-profile'," in text
    profile.write_text(
        text.replace("'--ai-profile',", "'--ai-profile-retired',", 1), encoding="utf-8"
    )
    monkeypatch.setattr(generate, "_root", lambda: root)

    assert generate.main(("--check",)) == 1
    assert "flag inventory differs" in capsys.readouterr().err


def test_generate_refreshes_the_inventory_in_the_profile_line_endings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Generation rewrites the region and leaves the file's CRLF endings alone."""
    root = _copy_tree(tmp_path)
    profile = root / "src/scripts/shell/profile.ps1.in"
    stale = f"{generate._INVENTORY_BEGIN}\r\n# stale\r\n{generate._INVENTORY_END}\r\n"
    profile.write_bytes(stale.encode("utf-8"))
    monkeypatch.setattr(generate, "_root", lambda: root)

    assert generate.main(("generate",)) == 0
    refreshed = profile.read_bytes().decode("utf-8")
    assert "# stale" not in refreshed
    assert "$nucleusAiFlags = @(" in refreshed
    assert refreshed.count("\n") == refreshed.count("\r\n")


def test_generate_refuses_a_profile_without_markers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A profile that carries no region fails before any file is written."""
    root = _copy_tree(tmp_path)
    (root / "src/scripts/shell/profile.ps1.in").write_text(
        "# no region\n", encoding="utf-8"
    )
    (root / "src/modules/completions/zsh").rename(root / "zsh-arrived")
    monkeypatch.setattr(generate, "_root", lambda: root)

    with pytest.raises(ValueError, match="inventory markers not found"):
        generate.main(("generate",))
    assert not (root / "src/modules/completions/zsh").exists()


def test_check_reports_a_stale_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A file whose bytes drifted is named and fails the check."""
    root = _copy_tree(tmp_path)
    victim = sorted(generate.render_all(root))[0]
    (root / "src/modules/completions/zsh" / victim).write_text(
        "drift\n", encoding="utf-8"
    )
    monkeypatch.setattr(generate, "_root", lambda: root)
    assert generate.main(("--check",)) == 1
    assert victim in capsys.readouterr().err


def test_check_reports_a_file_the_generator_does_not_produce(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An extra file in the managed directory is named as unproduced."""
    root = _copy_tree(tmp_path)
    (root / "src/modules/completions/zsh/_nucleus-orphan").write_text(
        "# stale\n", encoding="utf-8"
    )
    monkeypatch.setattr(generate, "_root", lambda: root)
    assert generate.main(("--check",)) == 1
    assert "_nucleus-orphan" in capsys.readouterr().err


def test_unknown_argument_is_a_usage_error(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unsupported flag exits 2 and says which one."""
    assert generate.main(("--nope",)) == 2
    assert "--nope" in capsys.readouterr().err


def test_a_malformed_spec_raises_rather_than_writing(tmp_path: Path) -> None:
    """A spec whose shapes are wrong is an error, never a silent default."""
    (tmp_path / "src/modules/completions").mkdir(parents=True)
    (tmp_path / "src/modules/completions/nucleus-cli-spec.json").write_text(
        json.dumps({"apps": "not-a-list"}), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="'apps' must be a list"):
        generate.read_spec(tmp_path)
