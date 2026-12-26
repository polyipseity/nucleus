"""Behaviour of ``user-config``: the three resolving verbs activation calls."""

import sys
from pathlib import Path

import pytest

from nucleus_utils import user_config
from tests.src.nucleus_utils.support import invoke_utils

"""Public API of this test module (empty)."""
__all__ = ()

"""A store path is POSIX, so the store arm of the refusal cannot fire on Windows.

WHY: the refusal matches ``/nix/store`` in the spelling of the root, and Windows
has neither Nix nor that anchor.
"""
_store_path = pytest.mark.skipif(
    sys.platform == "win32", reason="a Nix store path is POSIX"
)


def _overlay(root: Path, relative: str, text: str = "x") -> Path:
    """Write a file under the fixture's ``src/users`` and return the root."""
    path = root / "src" / "users" / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return root


def test_file_prints_the_per_user_path(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A per-user file is the source, and the verb prints one path."""
    root = _overlay(tmp_path / "repo", "test-user/starship/starship.toml")
    assert (
        invoke_utils(
            user_config, ("file", str(root), "test-user", "starship", "starship.toml")
        )
        == 0
    )
    assert capsys.readouterr().out == (
        f"{root / 'src/users/test-user/starship/starship.toml'}\n"
    )


def test_file_falls_back_to_the_default_path(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A user without the file deploys the default one."""
    root = _overlay(tmp_path / "repo", "default/starship/starship.toml")
    assert (
        invoke_utils(
            user_config, ("file", str(root), "test-user", "starship", "starship.toml")
        )
        == 0
    )
    assert capsys.readouterr().out == (
        f"{root / 'src/users/default/starship/starship.toml'}\n"
    )


def test_file_without_a_source_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing source exits non-zero so the caller's assignment fails."""
    root = _overlay(tmp_path / "repo", "default/starship/starship.toml")
    assert (
        invoke_utils(
            user_config, ("file", str(root), "test-user", "starship", "missing.toml")
        )
        == 1
    )
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Resolve-UserConfigFile" in captured.err
    assert "missing.toml" in captured.err


def test_entry_prints_the_resolved_directory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The entry verb selects the per-user directory whole."""
    root = _overlay(tmp_path / "repo", "test-user/agents/skills/one/SKILL.md")
    assert (
        invoke_utils(user_config, ("entry", str(root), "test-user", "agents", "skills"))
        == 0
    )
    assert capsys.readouterr().out == (
        f"{root / 'src/users/test-user/agents/skills'}\n"
    )


def test_list_prints_the_merged_names(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Both directories contribute names, deduplicated case-insensitively."""
    root = _overlay(tmp_path / "repo", "test-user/picard/Picard.ini")
    _overlay(root, "default/picard/presets/preset.json")
    _overlay(root, "default/picard/desktop.ini")
    _overlay(root, "test-user/picard/Desktop.ini")
    assert invoke_utils(user_config, ("list", str(root), "test-user", "picard")) == 0
    assert sorted(capsys.readouterr().out.splitlines()) == [
        "Desktop.ini",
        "Picard.ini",
        "presets",
    ]


@_store_path
def test_a_store_root_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    """A Nix store snapshot is read-only, so it is never a deploy source."""
    assert (
        invoke_utils(
            user_config,
            ("entry", "/nix/store/snapshot", "test-user", "agents", "skills"),
        )
        == 1
    )
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "refusing Nix store repo-root" in captured.err


def test_help_prints_the_usage(capsys: pytest.CaptureFixture[str]) -> None:
    """A bare help request is harmless and names every verb."""
    assert invoke_utils(user_config, ("-h",)) == 0
    output = capsys.readouterr().out
    assert "user-config" in output
    assert "entry" in output and "file" in output and "list" in output


def test_a_wrong_argument_count_prints_the_usage(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A malformed call exits non-zero rather than resolving something else."""
    assert invoke_utils(user_config, ("file", "only-root")) == 2
    assert "user-config" in capsys.readouterr().err
