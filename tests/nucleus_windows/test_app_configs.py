"""Tests for the per-app managed merges."""

import json
import pathlib

import pytest

from nucleus_windows import app_configs

"""Public API of this module."""
__all__: tuple[str, ...] = ()

"""The keys each declared app owns in a test."""
_MANAGED = {
    "obsidian": {"advanced": {"show": True}},
    "picard": {"check_updates": "0"},
    "rimsort": {"instances": {"Default": {"game_folder": "/games"}}},
}


def test_every_declared_app_is_merged(tmp_path: pathlib.Path) -> None:
    """Each row writes its keys into the file its variable names."""
    environ = {"APPDATA": str(tmp_path), "LOCALAPPDATA": str(tmp_path)}
    changed = app_configs.converge(_MANAGED, enabled=True, environ=environ)
    assert len(changed) == len(app_configs.MERGES)
    obsidian = json.loads((tmp_path / "obsidian" / "obsidian.json").read_text())
    assert obsidian["advanced"] == {"show": True}
    assert "[setting]" in (tmp_path / "MusicBrainz" / "Picard.ini").read_text()


def test_unmanaged_keys_survive(tmp_path: pathlib.Path) -> None:
    """The app owns the rest of the file, so a merge must not drop it."""
    target = tmp_path / "obsidian" / "obsidian.json"
    target.parent.mkdir(parents=True)
    target.write_text(json.dumps({"vaults": {"one": "a"}, "advanced": {"old": 1}}))
    app_configs.converge(
        _MANAGED,
        enabled=True,
        environ={"APPDATA": str(tmp_path), "LOCALAPPDATA": str(tmp_path)},
    )
    written = json.loads(target.read_text())
    assert written["vaults"] == {"one": "a"}
    assert written["advanced"] == {"show": True}


def test_an_absent_file_is_created(tmp_path: pathlib.Path) -> None:
    """The first apply makes the config rather than failing on it."""
    environ = {"APPDATA": str(tmp_path), "LOCALAPPDATA": str(tmp_path)}
    app_configs.converge(_MANAGED, enabled=True, environ=environ)
    assert (tmp_path / "RimSort" / "settings.json").is_file()


def test_disabling_clears_only_the_managed_keys(tmp_path: pathlib.Path) -> None:
    """Cleanup leaves the app's own state in place."""
    target = tmp_path / "obsidian" / "obsidian.json"
    target.parent.mkdir(parents=True)
    target.write_text(json.dumps({"vaults": {"one": "a"}, "advanced": {"show": True}}))
    app_configs.converge(
        _MANAGED,
        enabled=False,
        environ={"APPDATA": str(tmp_path), "LOCALAPPDATA": str(tmp_path)},
    )
    written = json.loads(target.read_text())
    assert written["advanced"] is None
    assert written["vaults"] == {"one": "a"}


def test_disabling_a_missing_file_changes_nothing(tmp_path: pathlib.Path) -> None:
    """Removal is idempotent, so a second apply reports nothing."""
    assert (
        app_configs.converge(
            _MANAGED,
            enabled=False,
            environ={"APPDATA": str(tmp_path), "LOCALAPPDATA": str(tmp_path)},
        )
        == ()
    )


def test_an_unset_variable_is_an_error(tmp_path: pathlib.Path) -> None:
    """A missing destination is named rather than guessed."""
    with pytest.raises(app_configs.MergeError, match="APPDATA is unset"):
        app_configs.converge(_MANAGED, enabled=True, environ={})


def test_an_app_without_keys_is_an_error(tmp_path: pathlib.Path) -> None:
    """A declared app with nothing to manage is a declaration bug."""
    with pytest.raises(app_configs.MergeError, match="no managed keys"):
        app_configs.converge(
            {"obsidian": {}},
            enabled=True,
            environ={"APPDATA": str(tmp_path), "LOCALAPPDATA": str(tmp_path)},
        )


def test_a_name_list_becomes_an_empty_mapping() -> None:
    """A declaration of names only clears those keys."""
    assert app_configs.keys_for(["a", "b"]) == {"a": None, "b": None}
