"""Tests for the user-scope config deployment."""

import pathlib

import pytest

from nucleus_windows import user_configs

"""Public API of this module."""
__all__: tuple[str, ...] = ()


def _repo(tmp_path: pathlib.Path, *configs: str) -> pathlib.Path:
    """Return a repository root holding the given per-user config files."""
    for config in configs:
        entry = next(c for c in user_configs.CONFIGS if c.config == config)
        directory = tmp_path / "src" / "users" / "poly" / config
        directory.mkdir(parents=True, exist_ok=True)
        for relative, _target in ((entry.source, entry.target), *entry.extra):
            path = directory / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"# {relative}\n")
    default = tmp_path / "src" / "users" / "default"
    default.mkdir(parents=True, exist_ok=True)
    return tmp_path


def test_every_declared_config_is_deployed(tmp_path: pathlib.Path) -> None:
    """Each row becomes a link at the destination its variable names."""
    profile = tmp_path / "profile"
    profile.mkdir()
    appdata = tmp_path / "appdata"
    appdata.mkdir()
    repo = _repo(tmp_path, *(config.config for config in user_configs.CONFIGS))
    changed = user_configs.sync_all(
        "poly",
        repo,
        enabled=True,
        environ={"USERPROFILE": str(profile), "APPDATA": str(appdata)},
    )
    assert len(changed) == len(user_configs.CONFIGS)
    assert (profile / ".bunfig.toml").is_symlink()
    assert (profile / ".config" / "direnv" / "direnvrc").is_symlink()
    assert (profile / ".config" / "starship.toml").is_symlink()
    assert (appdata / "uv" / "uv.toml").is_symlink()


def test_direnv_deploys_direnvrc_to_its_config_path(tmp_path: pathlib.Path) -> None:
    """The direnv row links the shared direnvrc, not a nonexistent direnv.toml."""
    profile = tmp_path / "profile"
    profile.mkdir()
    repo = _repo(tmp_path, "direnv")
    config = next(c for c in user_configs.CONFIGS if c.name == "direnv")
    assert (config.source, config.target) == (
        "direnvrc",
        ".config/direnv/direnvrc",
    )
    target = user_configs.sync_one(
        config,
        "poly",
        repo,
        enabled=True,
        environ={"USERPROFILE": str(profile)},
    )
    assert target == profile / ".config" / "direnv" / "direnvrc"
    assert target.is_symlink()
    assert target.resolve() == (repo / "src" / "users" / "poly" / "direnv" / "direnvrc")
    assert not (profile / ".config" / "direnv" / "direnv.toml").exists()


def test_the_per_user_file_wins_over_the_default(tmp_path: pathlib.Path) -> None:
    """The resolver prefers the user's own file, so no path is hardcoded."""
    profile = tmp_path / "profile"
    profile.mkdir()
    repo = _repo(tmp_path, "starship")
    default = repo / "src" / "users" / "default" / "starship"
    default.mkdir(parents=True)
    (default / "starship.toml").write_text("# default\n")
    (repo / "src" / "users" / "poly" / "starship" / "starship.toml").write_text(
        "# per user\n"
    )
    config = next(c for c in user_configs.CONFIGS if c.name == "starship")
    user_configs.sync_one(
        config,
        "poly",
        repo,
        enabled=True,
        environ={"USERPROFILE": str(profile)},
    )
    assert (
        profile / ".config" / "starship.toml"
    ).resolve().read_text() == "# per user\n"


def test_disabling_removes_the_links(tmp_path: pathlib.Path) -> None:
    """A disabled config leaves nothing pointing at the repository."""
    profile = tmp_path / "profile"
    profile.mkdir()
    repo = _repo(tmp_path, "bun")
    config = next(c for c in user_configs.CONFIGS if c.name == "bun")
    environ = {"USERPROFILE": str(profile), "APPDATA": str(profile)}
    user_configs.sync_one(config, "poly", repo, enabled=True, environ=environ)
    removed = user_configs.sync_all("poly", repo, enabled=False, environ=environ)
    assert (profile / ".bunfig.toml") in removed
    assert not (profile / ".bunfig.toml").exists()


def test_disabling_a_missing_link_changes_nothing(tmp_path: pathlib.Path) -> None:
    """Removal is idempotent, so a second apply reports nothing."""
    profile = tmp_path / "profile"
    profile.mkdir()
    repo = _repo(tmp_path, "bun")
    config = next(c for c in user_configs.CONFIGS if c.name == "bun")
    environ = {"USERPROFILE": str(profile), "APPDATA": str(profile)}
    user_configs.sync_one(config, "poly", repo, enabled=True, environ=environ)
    removed = user_configs.sync_one(
        config, "poly", repo, enabled=False, environ=environ
    )
    assert removed is not None
    again = user_configs.sync_one(config, "poly", repo, enabled=False, environ=environ)
    assert again is not None
    assert not (profile / ".bunfig.toml").exists()


def test_an_unset_profile_variable_is_an_error(tmp_path: pathlib.Path) -> None:
    """A missing destination is named, not replaced with the current profile."""
    repo = _repo(tmp_path, "bun")
    with pytest.raises(user_configs.ConfigError, match="USERPROFILE is unset"):
        user_configs.sync_all("poly", repo, enabled=True, environ={})


def test_a_missing_source_is_an_error(tmp_path: pathlib.Path) -> None:
    """A declaration with no file behind it fails loudly."""
    profile = tmp_path / "profile"
    profile.mkdir()
    repo = _repo(tmp_path)
    with pytest.raises(user_configs.ConfigError, match="could not deploy"):
        user_configs.sync_all(
            "poly",
            repo,
            enabled=True,
            environ={"USERPROFILE": str(profile), "APPDATA": str(profile)},
        )


def test_one_config_can_be_deployed_alone(tmp_path: pathlib.Path) -> None:
    """The single form touches only its own destination."""
    profile = tmp_path / "profile"
    profile.mkdir()
    repo = _repo(tmp_path, "starship")
    config = next(c for c in user_configs.CONFIGS if c.name == "starship")
    target = user_configs.sync_one(
        config,
        "poly",
        repo,
        enabled=True,
        environ={"USERPROFILE": str(profile)},
    )
    assert target == profile / ".config" / "starship.toml"
    assert target is not None and target.is_symlink()
    assert not (profile / ".bunfig.toml").exists()
