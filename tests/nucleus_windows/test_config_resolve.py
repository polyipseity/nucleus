"""Pin the overlay resolvers ported from ``ConfigHelpers.ps1``."""

from pathlib import Path

import pytest

from nucleus_windows.config_resolve import (
    ConfigResolveError,
    is_wallpaper_image_name,
    resolve_user_config_file,
    resolve_user_config_first_level_entry,
    resolve_user_config_source,
    resolve_wallpaper_encrypted_blob,
    resolve_wallpaper_unencrypted_file,
    user_config_first_level_entry_list,
    wallpaper_encrypted_blob_list,
    wallpaper_unencrypted_file_list,
)

"""Public API of this test module (empty)."""
__all__ = ()


def _overlay(tmp_path: Path, relative: str, text: str = "x") -> Path:
    """Write a file under the repository's ``src/users`` and return the repo root."""
    root = tmp_path / "repo"
    path = root / "src" / "users" / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return root


def _wallpapers(tmp_path: Path) -> Path:
    """Write the user and default wallpaper overlays and return the repo root."""
    root = _overlay(tmp_path, "polyipseity/wallpapers/encrypted/b.sops")
    _overlay(tmp_path, "polyipseity/wallpapers/encrypted/a.sops")
    _overlay(tmp_path, "polyipseity/wallpapers/encrypted/notes.txt")
    _overlay(tmp_path, "polyipseity/wallpapers/wallpapers/peak.JPG")
    _overlay(tmp_path, "polyipseity/wallpapers/wallpapers/sky.webp")
    _overlay(tmp_path, "polyipseity/wallpapers/wallpapers/theme.xml")
    return root


def test_the_per_user_source_wins_over_the_default_one(tmp_path: Path) -> None:
    """The per-user overlay is the source whenever it has the host file."""
    root = _overlay(tmp_path, "polyipseity/git/Windows.gitconfig")
    _overlay(tmp_path, "default/git/Windows.gitconfig")
    resolved = resolve_user_config_source(
        "polyipseity", "git", "gitconfig", "Windows", root
    )
    assert resolved == (root / "src/users/polyipseity/git/Windows.gitconfig")


def test_a_source_falls_back_to_the_default_overlay(tmp_path: Path) -> None:
    """A user without the host file deploys the default one."""
    root = _overlay(tmp_path, "default/git/Windows.gitconfig")
    resolved = resolve_user_config_source(
        "polyipseity", "git", "gitconfig", "Windows", root
    )
    assert resolved == root / "src/users/default/git/Windows.gitconfig"


def test_a_source_without_either_overlay_is_an_error_naming_both(
    tmp_path: Path,
) -> None:
    """No silent fallback: a missing source is a hard error listing the tries."""
    root = _overlay(tmp_path, "default/git/Windows.gitconfig")
    with pytest.raises(ConfigResolveError) as raised:
        resolve_user_config_source("polyipseity", "git", "gitconfig", "NixOS", root)
    assert str(raised.value) == (
        "Resolve-UserConfigSource: no source found for user 'polyipseity', "
        "config 'git', extension 'gitconfig' (tried "
        f"'{root / 'src/users/polyipseity/git/NixOS.gitconfig'}' and "
        f"'{root / 'src/users/default/git/NixOS.gitconfig'}')"
    )


def test_a_directory_is_not_a_source(tmp_path: Path) -> None:
    """Only a leaf file satisfies the host-file lookup."""
    root = _overlay(tmp_path, "polyipseity/git/Windows.gitconfig/nested")
    with pytest.raises(ConfigResolveError):
        resolve_user_config_source("polyipseity", "git", "gitconfig", "Windows", root)


def test_a_relative_path_resolves_inside_the_per_user_entry(tmp_path: Path) -> None:
    """The first segment selects the entry and the rest resolves inside it."""
    root = _overlay(tmp_path, "polyipseity/starship/starship.toml")
    resolved = resolve_user_config_file(
        "polyipseity", "starship", "starship.toml", root
    )
    assert resolved == root / "src/users/polyipseity/starship/starship.toml"


def test_a_relative_path_resolves_inside_the_default_entry(tmp_path: Path) -> None:
    """The default entry supplies the file when the per-user entry is absent."""
    root = _overlay(tmp_path, "default/picard/Picard.ini")
    resolved = resolve_user_config_file("polyipseity", "picard", "Picard.ini", root)
    assert resolved == root / "src/users/default/picard/Picard.ini"


def test_only_the_first_segment_is_overlay_merged(tmp_path: Path) -> None:
    """A per-user entry wins whole, so its missing child is not filled in."""
    root = _overlay(tmp_path, "polyipseity/app/presets/other.json")
    _overlay(tmp_path, "default/app/presets/preset.json")
    with pytest.raises(ConfigResolveError) as raised:
        resolve_user_config_file("polyipseity", "app", "presets/preset.json", root)
    assert str(raised.value) == (
        "Resolve-UserConfigFile: no source found for user 'polyipseity', "
        "config 'app', relative path 'presets/preset.json' (resolved "
        f"'{root / 'src/users/polyipseity/app/presets/preset.json'}')"
    )


def test_a_backslash_separated_relative_path_resolves(tmp_path: Path) -> None:
    """Windows-style separators name the same nested file."""
    root = _overlay(tmp_path, "polyipseity/app/presets/preset.json")
    resolved = resolve_user_config_file(
        "polyipseity", "app", "presets\\preset.json", root
    )
    assert resolved == root / "src/users/polyipseity/app/presets/preset.json"


def test_a_relative_path_without_any_entry_is_an_error_naming_both(
    tmp_path: Path,
) -> None:
    """A missing first-level entry is a hard error listing the tried entries."""
    root = _overlay(tmp_path, "default/app/settings.json")
    with pytest.raises(ConfigResolveError) as raised:
        resolve_user_config_file("polyipseity", "app", "missing/settings.json", root)
    assert str(raised.value) == (
        "Resolve-UserConfigFile: no first-level entry for user 'polyipseity', "
        "config 'app', relative path 'missing/settings.json' (tried "
        f"'{root / 'src/users/polyipseity/app/missing'}' and "
        f"'{root / 'src/users/default/app/missing'}')"
    )


def test_a_first_level_entry_prefers_the_per_user_directory(tmp_path: Path) -> None:
    """The per-user entry wins over the default one."""
    root = _overlay(tmp_path, "polyipseity/wallpapers/encrypted/a.sops")
    _overlay(tmp_path, "default/wallpapers/encrypted/b.sops")
    resolved = resolve_user_config_first_level_entry(
        "polyipseity", "wallpapers", "encrypted", root
    )
    assert resolved == root / "src/users/polyipseity/wallpapers/encrypted"


def test_a_first_level_entry_falls_back_to_the_default_directory(
    tmp_path: Path,
) -> None:
    """A user without the entry takes the default one."""
    root = _overlay(tmp_path, "polyipseity/wallpapers/encrypted/a.sops")
    _overlay(tmp_path, "default/wallpapers/wallpapers/sky.png")
    resolved = resolve_user_config_first_level_entry(
        "polyipseity", "wallpapers", "wallpapers", root
    )
    assert resolved == root / "src/users/default/wallpapers/wallpapers"


def test_a_missing_first_level_entry_is_an_error_naming_both(tmp_path: Path) -> None:
    """Neither entry existing is a hard error, not an empty directory."""
    root = _overlay(tmp_path, "default/wallpapers/encrypted/a.sops")
    with pytest.raises(ConfigResolveError) as raised:
        resolve_user_config_first_level_entry(
            "polyipseity", "wallpapers", "missing", root
        )
    assert str(raised.value) == (
        "Resolve-UserConfigFirstLevelEntry: no source found for user "
        "'polyipseity', config 'wallpapers', entry 'missing' (tried "
        f"'{root / 'src/users/polyipseity/wallpapers/missing'}' and "
        f"'{root / 'src/users/default/wallpapers/missing'}')"
    )


def test_entry_names_merge_both_directories(tmp_path: Path) -> None:
    """Every entry of both directories is listed once."""
    root = _overlay(tmp_path, "polyipseity/picard/Picard.ini")
    _overlay(tmp_path, "default/picard/presets/preset.json")
    assert sorted(
        user_config_first_level_entry_list("polyipseity", "picard", root)
    ) == ["Picard.ini", "presets"]


def test_entry_names_deduplicate_case_insensitively(tmp_path: Path) -> None:
    """Two entries differing only in case are one entry, the per-user one."""
    root = _overlay(tmp_path, "polyipseity/picard/Desktop.ini")
    _overlay(tmp_path, "default/picard/desktop.ini")
    assert user_config_first_level_entry_list("polyipseity", "picard", root) == (
        "Desktop.ini",
    )


def test_a_missing_entry_directory_lists_nothing(tmp_path: Path) -> None:
    """A config with neither directory has no entries rather than an error."""
    root = _overlay(tmp_path, "default/picard/Picard.ini")
    assert user_config_first_level_entry_list("polyipseity", "absent", root) == ()


@pytest.mark.parametrize(
    "file_name", ["a.gif", "a.jpg", "a.jpeg", "a.png", "a.webp", "a.PNG"]
)
def test_the_wallpaper_image_names_are_accepted(file_name: str) -> None:
    """The five extensions are wallpapers whatever their case."""
    assert is_wallpaper_image_name(file_name)


@pytest.mark.parametrize(
    "file_name", ["a.xml", "a.png.xml", "a.bmp", "a.svg", "png", "a.pngg"]
)
def test_other_wallpaper_names_are_rejected(file_name: str) -> None:
    """Only the five extensions are wallpapers."""
    assert not is_wallpaper_image_name(file_name)


def test_encrypted_blobs_are_listed_sorted(tmp_path: Path) -> None:
    """``*.sops`` files are listed in name order, other files in the entry are not."""
    root = _wallpapers(tmp_path)
    assert wallpaper_encrypted_blob_list("polyipseity", root) == ("a.sops", "b.sops")


def test_unencrypted_wallpapers_are_listed_sorted(tmp_path: Path) -> None:
    """Plain images are listed in name order and theme metadata is not one."""
    root = _wallpapers(tmp_path)
    assert wallpaper_unencrypted_file_list("polyipseity", root) == (
        "peak.JPG",
        "sky.webp",
    )


def test_a_wallpaper_list_without_its_entry_is_an_error(tmp_path: Path) -> None:
    """The wallpaper list needs its entry, as the original's resolve call did."""
    root = _overlay(tmp_path, "polyipseity/wallpapers/encrypted/a.sops")
    with pytest.raises(ConfigResolveError) as raised:
        wallpaper_unencrypted_file_list("polyipseity", root)
    assert str(raised.value) == (
        "Resolve-UserConfigFirstLevelEntry: no source found for user "
        "'polyipseity', config 'wallpapers', entry 'wallpapers' (tried "
        f"'{root / 'src/users/polyipseity/wallpapers/wallpapers'}' and "
        f"'{root / 'src/users/default/wallpapers/wallpapers'}')"
    )


def test_an_encrypted_blob_resolves_through_the_encrypted_entry(
    tmp_path: Path,
) -> None:
    """The blob name resolves inside the encrypted entry."""
    root = _wallpapers(tmp_path)
    assert resolve_wallpaper_encrypted_blob("polyipseity", "b.sops", root) == (
        root / "src/users/polyipseity/wallpapers/encrypted/b.sops"
    )


def test_a_missing_encrypted_blob_is_an_error_naming_the_resolution(
    tmp_path: Path,
) -> None:
    """A blob the entry does not hold is a hard error."""
    root = _wallpapers(tmp_path)
    with pytest.raises(ConfigResolveError) as raised:
        resolve_wallpaper_encrypted_blob("polyipseity", "missing.sops", root)
    assert str(raised.value) == (
        "Resolve-UserConfigFile: no source found for user 'polyipseity', "
        "config 'wallpapers', relative path 'encrypted/missing.sops' (resolved "
        f"'{root / 'src/users/polyipseity/wallpapers/encrypted/missing.sops'}')"
    )


def test_an_unencrypted_wallpaper_resolves_through_the_plain_entry(
    tmp_path: Path,
) -> None:
    """The file name resolves inside the plain wallpapers entry, default included."""
    root = _overlay(tmp_path, "default/wallpapers/wallpapers/sky.webp")
    assert resolve_wallpaper_unencrypted_file("polyipseity", "sky.webp", root) == (
        root / "src/users/default/wallpapers/wallpapers/sky.webp"
    )


def test_a_missing_unencrypted_wallpaper_is_an_error_naming_the_resolution(
    tmp_path: Path,
) -> None:
    """A file the entry does not hold is a hard error."""
    root = _wallpapers(tmp_path)
    with pytest.raises(ConfigResolveError) as raised:
        resolve_wallpaper_unencrypted_file("polyipseity", "missing.png", root)
    assert str(raised.value) == (
        "Resolve-UserConfigFile: no source found for user 'polyipseity', "
        "config 'wallpapers', relative path 'wallpapers/missing.png' (resolved "
        f"'{root / 'src/users/polyipseity/wallpapers/wallpapers/missing.png'}')"
    )
