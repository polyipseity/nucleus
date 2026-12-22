"""Tests for the per-app managed merges."""

import json
import pathlib

import pytest

from nucleus_windows import app_configs, service_entries

"""Public API of this module."""
__all__: tuple[str, ...] = ()

"""The keys each declared app owns in a test."""
_MANAGED: dict[str, dict[str, object] | tuple[str, ...]] = {
    "obsidian": {"advanced": {"show": True}},
    "picard": {"check_updates": "0"},
    "rimsort": ("game_folder",),
}


def _repo(tmp_path: pathlib.Path) -> pathlib.Path:
    """Write the overlay files ``converge`` reads for each declared app."""
    root = tmp_path / "repo" / "src" / "users" / "default"
    (root / "obsidian").mkdir(parents=True, exist_ok=True)
    (root / "obsidian" / "obsidian.json").write_text(
        json.dumps({"advanced": {"show": True}})
    )
    (root / "picard").mkdir(exist_ok=True)
    (root / "picard" / "Picard.ini").write_text("[setting]\ncheck_updates=0\n")
    (root / "rimsort").mkdir(exist_ok=True)
    (root / "rimsort" / "rimsort.json").write_text(
        json.dumps({"game_folder": "/games"})
    )
    return tmp_path / "repo"


def _home(tmp_path: pathlib.Path) -> pathlib.Path:
    """Return a user home the merges write under."""
    return tmp_path / "home"


def _user_record(repo: pathlib.Path, home: pathlib.Path, user: str = "u") -> None:
    """Write the user registry record ``app_configs_main`` reads."""
    default = repo / "src" / "users" / "default"
    default.mkdir(parents=True, exist_ok=True)
    (default / "profile.json").write_text(
        json.dumps(
            {
                "homeDirectory": {
                    "MacBook": "/Users/shared",
                    "NixOS": "/home/shared",
                    "Windows": "C:\\Users\\shared",
                }
            }
        ),
        encoding="utf-8",
    )
    path = repo / "src" / "users" / user / "profile.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "isPrimary": True,
                "homeDirectory": {
                    "MacBook": str(home),
                    "NixOS": str(home),
                    "Windows": str(home),
                },
            }
        ),
        encoding="utf-8",
    )


def test_every_declared_app_is_merged(tmp_path: pathlib.Path) -> None:
    """Each row writes its keys into the file its destination names."""
    home = _home(tmp_path)
    changed = app_configs.converge(
        _MANAGED, enabled=True, user="u", home=home, repo_root=_repo(tmp_path)
    )
    assert len(changed) == len(app_configs.MERGES)
    assert all(path.is_file() for path in changed)
    obsidian = json.loads((home / "AppData/Roaming/obsidian/obsidian.json").read_text())
    assert obsidian["advanced"] == {"show": True}
    assert "[setting]" in (home / "AppData/Roaming/MusicBrainz/Picard.ini").read_text()


def test_rimsort_merges_under_its_nested_default_instance(
    tmp_path: pathlib.Path,
) -> None:
    """RimSort's keys live under ``instances/Default``, not at the top level."""
    home = _home(tmp_path)
    app_configs.converge(
        _MANAGED, enabled=True, user="u", home=home, repo_root=_repo(tmp_path)
    )
    written = json.loads((home / "AppData/Local/RimSort/settings.json").read_text())
    assert written == {"instances": {"Default": {"game_folder": "/games"}}}


def test_a_host_overlay_wins_over_the_base(tmp_path: pathlib.Path) -> None:
    """The host's overlay is merged over the base, so its value is written."""
    repo = _repo(tmp_path)
    overlay = repo / "src" / "users" / "default" / "rimsort" / "Windows.rimsort.json"
    overlay.write_text(json.dumps({"game_folder": "/host-games"}))
    home = _home(tmp_path)
    app_configs.converge(
        _MANAGED, enabled=True, user="u", home=home, repo_root=repo, host="Windows"
    )
    written = json.loads((home / "AppData/Local/RimSort/settings.json").read_text())
    assert written["instances"]["Default"]["game_folder"] == "/host-games"


def test_unmanaged_keys_survive(tmp_path: pathlib.Path) -> None:
    """The app's own keys are left alone."""
    home = _home(tmp_path)
    target = home / "AppData/Roaming/obsidian/obsidian.json"
    target.parent.mkdir(parents=True)
    target.write_text(json.dumps({"vaults": {"one": "a"}}))
    app_configs.converge(
        _MANAGED, enabled=True, user="u", home=home, repo_root=_repo(tmp_path)
    )
    written = json.loads(target.read_text())
    assert written["vaults"] == {"one": "a"}
    assert written["advanced"] == {"show": True}


def test_an_absent_file_is_created(tmp_path: pathlib.Path) -> None:
    """A config the app has never written is created."""
    home = _home(tmp_path)
    app_configs.converge(
        _MANAGED, enabled=True, user="u", home=home, repo_root=_repo(tmp_path)
    )
    assert (home / "AppData/Roaming/MusicBrainz/Picard.ini").is_file()


def test_disabling_removes_only_the_managed_keys(tmp_path: pathlib.Path) -> None:
    """Cleanup deletes the managed keys and leaves the app's own state in place."""
    home = _home(tmp_path)
    target = home / "AppData/Roaming/obsidian/obsidian.json"
    target.parent.mkdir(parents=True)
    target.write_text(json.dumps({"vaults": {"one": "a"}, "advanced": {"show": True}}))
    app_configs.converge(
        _MANAGED, enabled=False, user="u", home=home, repo_root=_repo(tmp_path)
    )
    written = json.loads(target.read_text())
    assert "advanced" not in written
    assert written["vaults"] == {"one": "a"}


def test_disabling_removes_a_file_it_emptied(tmp_path: pathlib.Path) -> None:
    """A target holding nothing else goes with the keys it lost."""
    home = _home(tmp_path)
    target = home / "AppData/Roaming/obsidian/obsidian.json"
    target.parent.mkdir(parents=True)
    target.write_text(json.dumps({"advanced": {"show": True}}))
    app_configs.converge(
        _MANAGED, enabled=False, user="u", home=home, repo_root=_repo(tmp_path)
    )
    assert not target.exists()


def test_disabling_is_idempotent(tmp_path: pathlib.Path) -> None:
    """A second cleanup reports the same destinations and changes nothing."""
    home = _home(tmp_path)
    app_configs.converge(
        _MANAGED, enabled=False, user="u", home=home, repo_root=_repo(tmp_path)
    )
    assert app_configs.converge(
        _MANAGED, enabled=False, user="u", home=home, repo_root=_repo(tmp_path)
    )


def test_an_app_without_keys_is_an_error(tmp_path: pathlib.Path) -> None:
    """An empty declaration cannot name what to manage."""
    with pytest.raises(app_configs.MergeError):
        app_configs.converge(
            {**_MANAGED, "obsidian": {}},
            enabled=True,
            user="u",
            home=_home(tmp_path),
            repo_root=_repo(tmp_path),
        )


def test_app_configs_main_merges_only_the_selected_app(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Selecting one app writes its target and leaves the other apps untouched."""
    repo = _repo(tmp_path)
    home = _home(tmp_path)
    _user_record(repo, home)
    assert (
        service_entries.app_configs_main(
            ["--repo-root", str(repo), "--enabled", "true", "--app", "obsidian"]
        )
        == 0
    )
    target = home / "AppData/Roaming/obsidian/obsidian.json"
    assert json.loads(target.read_text()) == {"advanced": {"show": True}}
    assert not (home / "AppData/Roaming/MusicBrainz/Picard.ini").exists()
    assert not (home / "AppData/Local/RimSort/settings.json").exists()
    assert capsys.readouterr().err == ""


def test_app_configs_main_reports_a_missing_overlay(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An app whose overlay is absent fails as exit 1 with the app named."""
    repo = _repo(tmp_path)
    home = _home(tmp_path)
    _user_record(repo, home)
    (repo / "src" / "users" / "default" / "obsidian" / "obsidian.json").unlink()
    assert (
        service_entries.app_configs_main(
            ["--repo-root", str(repo), "--enabled", "true", "--app", "obsidian"]
        )
        == 1
    )
    err = capsys.readouterr().err
    assert "obsidian" in err
    assert "cannot read overlay" in err
    assert not (home / "AppData/Roaming/obsidian/obsidian.json").exists()


def test_app_configs_main_reports_a_malformed_overlay(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An overlay that is not valid JSON fails as exit 1 instead of escaping."""
    repo = _repo(tmp_path)
    home = _home(tmp_path)
    _user_record(repo, home)
    overlay = repo / "src" / "users" / "default" / "obsidian" / "obsidian.json"
    overlay.write_text("{not json", encoding="utf-8")
    assert (
        service_entries.app_configs_main(
            ["--repo-root", str(repo), "--enabled", "true", "--app", "obsidian"]
        )
        == 1
    )
    err = capsys.readouterr().err
    assert "obsidian" in err
    assert "cannot read overlay" in err
    assert not (home / "AppData/Roaming/obsidian/obsidian.json").exists()


def test_a_partial_declaration_touches_only_the_selected_app(
    tmp_path: pathlib.Path,
) -> None:
    """A merge name absent from the declaration is skipped entirely."""
    home = _home(tmp_path)
    changed = app_configs.converge(
        {"picard": {"check_updates": "0"}},
        enabled=True,
        user="u",
        home=home,
        repo_root=_repo(tmp_path),
    )
    assert changed == (home / "AppData/Roaming/MusicBrainz/Picard.ini",)
    assert not (home / "AppData/Roaming/obsidian/obsidian.json").exists()
    assert not (home / "AppData/Local/RimSort/settings.json").exists()


def test_disabling_none_removes_every_overlay_key(
    tmp_path: pathlib.Path,
) -> None:
    """A ``None`` declaration removes all overlay keys and keeps unmanaged ones."""
    home = _home(tmp_path)
    target = home / "AppData/Roaming/obsidian/obsidian.json"
    target.parent.mkdir(parents=True)
    target.write_text(
        json.dumps({"vaults": {"one": "a"}, "advanced": {"show": True}}),
        encoding="utf-8",
    )
    changed = app_configs.converge(
        {"obsidian": None},
        enabled=False,
        user="u",
        home=home,
        repo_root=_repo(tmp_path),
    )
    assert changed == (target,)
    assert json.loads(target.read_text()) == {"vaults": {"one": "a"}}
    assert not (home / "AppData/Roaming/MusicBrainz/Picard.ini").exists()
    assert not (home / "AppData/Local/RimSort/settings.json").exists()


def test_a_name_list_becomes_an_empty_mapping() -> None:
    """A declaration of names only carries no values."""
    assert app_configs.keys_for(("vaults",)) == {"vaults": None}


def test_a_nested_non_object_target_is_a_merge_error(
    tmp_path: pathlib.Path,
) -> None:
    """A nested target node that is not an object fails as a MergeError."""
    repo = _repo(tmp_path)
    home = _home(tmp_path)
    _user_record(repo, home)
    rim = home / "AppData" / "Local" / "RimSort" / "settings.json"
    rim.parent.mkdir(parents=True)
    rim.write_text(json.dumps({"instances": 1}))
    with pytest.raises(app_configs.MergeError, match="not an object"):
        app_configs.converge(
            _MANAGED, enabled=True, user="u", home=home, repo_root=repo
        )


def test_app_configs_main_reports_a_malformed_user_record(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A registry record missing its home directory fails as exit 1."""
    repo = _repo(tmp_path)
    user_record = repo / "src" / "users" / "u" / "profile.json"
    user_record.parent.mkdir(parents=True)
    user_record.write_text(json.dumps({"isPrimary": True}))
    assert (
        service_entries.app_configs_main(
            ["--repo-root", str(repo), "--enabled", "true", "--app", "rimsort"]
        )
        == 1
    )
    assert "homeDirectory" in capsys.readouterr().err
