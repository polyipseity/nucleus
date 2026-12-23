"""Pin config deployment and the per-user DSC file discovery."""

import json
import stat
from pathlib import Path

import pytest

from nucleus.core.user_overlay import ConfigResolveError
from nucleus_windows.config_deploy import (
    ConfigDeployError,
    config_files,
    deploy_merge,
    deploy_read_only,
    deploy_user_writable_symlink,
    deploy_writable_symlink,
)
from nucleus_windows.user_registry import UserRecord

"""Public API of this test module (empty)."""
__all__ = ()


def _repo(tmp_path: Path, relative: str = "configs/app/app.toml") -> Path:
    """Write a source file under a repository root and return that root."""
    root = tmp_path / "repo"
    source = root / relative
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text("setting=1\n", encoding="utf-8")
    return root


def test_a_writable_symlink_points_at_the_live_repository_file(
    tmp_path: Path,
) -> None:
    """The link is bidirectional, so it names the repository file itself."""
    repo = _repo(tmp_path)
    target = tmp_path / "target" / "app.toml"
    result = deploy_writable_symlink("app", repo, "configs/app/app.toml", target)
    assert target.is_symlink()
    assert target.resolve() == (repo / "configs/app/app.toml").resolve()
    assert result.changed
    assert result.message == (
        f"app: symlinked {target} → {repo / 'configs/app/app.toml'}"
    )


def test_a_writable_symlink_replaces_an_existing_directory(tmp_path: Path) -> None:
    """An app-created directory at the target does not stop the link."""
    repo = _repo(tmp_path)
    target = tmp_path / "target" / "app.toml"
    target.mkdir(parents=True)
    (target / "stale").write_text("x", encoding="utf-8")
    deploy_writable_symlink("app", repo, "configs/app/app.toml", target)
    assert target.is_symlink()
    assert not (target / "stale").exists()


def test_a_writable_symlink_without_a_source_is_an_error_naming_it(
    tmp_path: Path,
) -> None:
    """A missing source is a hard error."""
    repo = _repo(tmp_path)
    with pytest.raises(ConfigDeployError) as raised:
        deploy_writable_symlink(
            "app", repo, "configs/app/missing.toml", tmp_path / "target.toml"
        )
    assert str(raised.value) == (
        "Deploy-WritableSymlink (app): source not found at "
        f"{repo / 'configs/app/missing.toml'}"
    )


def test_a_directory_is_not_a_source(tmp_path: Path) -> None:
    """Only a leaf file satisfies the source check."""
    repo = _repo(tmp_path)
    with pytest.raises(ConfigDeployError) as raised:
        deploy_writable_symlink("app", repo, "configs/app", tmp_path / "target")
    assert str(raised.value) == (
        f"Deploy-WritableSymlink (app): source not found at {repo / 'configs/app'}"
    )


def _record(name: str, files: tuple[str, ...] = ()) -> UserRecord:
    """Return one managed user record carrying ``files``."""
    return UserRecord(name=name, home=Path("C:/Users") / name, dsc_config_files=files)


def test_a_user_with_no_declared_file_adds_nothing() -> None:
    """A user whose entry declares no DSC file leaves the host set alone."""
    records = (_record("admin"),)
    assert config_files(records, ("admin",), ("system/env.dsc.yml",)) == (
        "system/env.dsc.yml",
    )


def test_a_per_user_file_is_named_under_the_user_directory_once() -> None:
    """Two records naming the same file add it once, under ``user/``."""
    records = (
        _record("admin", ("env.dsc.yml",)),
        _record("guest", ("env.dsc.yml",)),
    )
    files = config_files(records, ("admin", "guest"), ("system/env.dsc.yml",))
    assert files == ("system/env.dsc.yml", "user/env.dsc.yml")


def test_a_blank_user_file_is_skipped() -> None:
    """A whitespace-only entry adds no file to the applied set."""
    records = (_record("admin", ("   ",)),)
    assert config_files(records, ("admin",), ()) == ()


def test_a_separator_or_dotdot_in_a_user_file_is_refused() -> None:
    """A registry entry may not name a file outside the user directory."""
    for name in ("../escape.dsc.yml", "sub/env.dsc.yml", "sub\\env.dsc.yml"):
        records = (_record("admin", (name,)),)
        with pytest.raises(ConfigDeployError, match="path separators"):
            config_files(records, ("admin",), ())


def test_an_unselected_user_contributes_no_file() -> None:
    """Only the users this run configures contribute their declared files."""
    records = (_record("admin", ("env.dsc.yml",)),)
    assert config_files(records, ("guest",), ()) == ()


def test_a_read_only_deployment_copies_and_locks_the_target(tmp_path: Path) -> None:
    """A read-only deployment copies the file and clears its write bit."""
    repo = _repo(tmp_path)
    target = tmp_path / "target" / "app.toml"
    result = deploy_read_only("app", repo, "configs/app/app.toml", target)
    assert not target.is_symlink()
    assert target.read_text(encoding="utf-8") == "setting=1\n"
    assert not target.stat().st_mode & stat.S_IWUSR
    assert result.changed
    assert result.message == f"app: deployed read-only {target}"


def test_an_identical_target_is_left_alone(tmp_path: Path) -> None:
    """``SkipIfIdentical`` reports no change and leaves the file's mode alone."""
    repo = _repo(tmp_path)
    target = tmp_path / "app.toml"
    target.write_text("setting=1\n", encoding="utf-8")
    target.chmod(stat.S_IRUSR | stat.S_IWUSR)
    result = deploy_read_only(
        "app", repo, "configs/app/app.toml", target, skip_if_identical=True
    )
    assert not result.changed
    assert result.message == f"app: no change needed at {target}"
    assert target.stat().st_mode & stat.S_IWUSR


def test_a_differing_target_is_overwritten_and_locked(tmp_path: Path) -> None:
    """A differing target is replaced even when the skip is requested."""
    repo = _repo(tmp_path)
    target = tmp_path / "app.toml"
    target.write_text("setting=2\n", encoding="utf-8")
    result = deploy_read_only(
        "app", repo, "configs/app/app.toml", target, skip_if_identical=True
    )
    assert result.changed
    assert target.read_text(encoding="utf-8") == "setting=1\n"
    assert not target.stat().st_mode & stat.S_IWUSR


def test_a_read_only_deployment_rewrites_a_locked_target(tmp_path: Path) -> None:
    """A previous read-only deployment is writable before it is replaced."""
    repo = _repo(tmp_path)
    target = tmp_path / "app.toml"
    target.write_text("setting=2\n", encoding="utf-8")
    target.chmod(0o444)
    deploy_read_only("app", repo, "configs/app/app.toml", target)
    assert target.read_text(encoding="utf-8") == "setting=1\n"


def test_a_read_only_deployment_without_a_source_is_an_error_naming_it(
    tmp_path: Path,
) -> None:
    """A missing source is a hard error."""
    repo = _repo(tmp_path)
    with pytest.raises(ConfigDeployError) as raised:
        deploy_read_only("app", repo, "configs/app/missing.toml", tmp_path / "target")
    assert str(raised.value) == (
        f"Deploy-ReadOnly (app): source not found at {repo / 'configs/app/missing.toml'}"
    )


def test_a_user_writable_symlink_resolves_the_overlay_file(tmp_path: Path) -> None:
    """The link names the per-user overlay file, never a hardcoded default."""
    repo = _repo(tmp_path, "src/users/test-user/starship/starship.toml")
    target = tmp_path / "target" / "starship.toml"
    result = deploy_user_writable_symlink(
        "starship", "test-user", "starship", "starship.toml", repo, target
    )
    source = repo / "src/users/test-user/starship/starship.toml"
    assert target.is_symlink()
    assert target.resolve() == source.resolve()
    assert result.changed
    assert result.message == f"starship: symlinked {target} → {source}"


def test_a_user_writable_symlink_falls_back_to_the_default_overlay(
    tmp_path: Path,
) -> None:
    """A user without the file links the default one."""
    repo = _repo(tmp_path, "src/users/default/starship/starship.toml")
    target = tmp_path / "starship.toml"
    deploy_user_writable_symlink(
        "starship", "test-user", "starship", "starship.toml", repo, target
    )
    source = repo / "src/users/default/starship/starship.toml"
    assert target.resolve() == source.resolve()


def test_a_user_writable_symlink_without_a_source_keeps_the_resolver_error(
    tmp_path: Path,
) -> None:
    """The resolver's error names both overlays and is not rewritten."""
    repo = _repo(tmp_path, "src/users/default/starship/starship.toml")
    with pytest.raises(ConfigResolveError) as raised:
        deploy_user_writable_symlink(
            "starship",
            "test-user",
            "starship",
            "missing.toml",
            repo,
            tmp_path / "starship.toml",
        )
    user_entry = repo / "src/users/test-user/starship/missing.toml"
    default_entry = repo / "src/users/default/starship/missing.toml"
    assert str(raised.value) == (
        "Resolve-UserConfigFile: no first-level entry for user 'test-user', "
        "config 'starship', relative path 'missing.toml' "
        f"(tried '{user_entry}' and '{default_entry}')"
    )


def test_a_json_merge_replaces_managed_keys_and_keeps_unmanaged_ones(
    tmp_path: Path,
) -> None:
    """The app keeps ownership of every key the overlay does not manage."""
    target = tmp_path / "obsidian.json"
    target.write_text('{"app": 1, "managed": "old"}', encoding="utf-8")
    result = deploy_merge("obsidian", target, {"managed": "new"}, "json")
    assert json.loads(target.read_text(encoding="utf-8")) == {
        "app": 1,
        "managed": "new",
    }
    assert result.changed
    assert result.message == f"obsidian: merged JSON keys into {target}"


def test_a_json_merge_starts_from_an_absent_or_empty_file(tmp_path: Path) -> None:
    """A missing or blank target is created holding only the managed keys."""
    absent = tmp_path / "absent.json"
    blank = tmp_path / "blank.json"
    blank.write_text("  \n", encoding="utf-8")
    for target in (absent, blank):
        deploy_merge("app", target, {"managed": "new"}, "json")
        assert json.loads(target.read_text(encoding="utf-8")) == {"managed": "new"}


def test_a_json_merge_of_a_non_object_target_is_an_error(tmp_path: Path) -> None:
    """A target that is not a JSON object cannot be merged into."""
    target = tmp_path / "app.json"
    target.write_text("[1]", encoding="utf-8")
    with pytest.raises(ValueError) as raised:
        deploy_merge("app", target, {"managed": "new"}, "json")
    assert str(raised.value) == (
        f"Deploy-Merge: JSON target is not an object at {target}"
    )


def test_a_json_merge_of_a_malformed_target_raises(tmp_path: Path) -> None:
    """Malformed JSON raises ``json.JSONDecodeError``."""
    target = tmp_path / "app.json"
    target.write_text("{not json", encoding="utf-8")
    with pytest.raises(json.JSONDecodeError):
        deploy_merge("app", target, {"managed": "new"}, "json")


def test_an_ini_merge_rewrites_the_setting_section_in_place(tmp_path: Path) -> None:
    """The section keeps its position and every other section survives."""
    target = tmp_path / "app.ini"
    target.write_text(
        "[other]\nkeep=1\n[setting]\nmanaged=old\n[solved]\nkeep=2\n",
        encoding="utf-8",
    )
    result = deploy_merge("app", target, {"managed": "new"}, "ini")
    assert target.read_text(encoding="utf-8") == (
        "[other]\nkeep=1\n[setting]\nmanaged=new\n[solved]\nkeep=2\n"
    )
    assert result.changed
    assert result.message == f"app: merged INI [setting] into {target}"


def test_an_ini_merge_appends_the_section_when_it_is_absent(tmp_path: Path) -> None:
    """A file without the section gains one at its end after a blank line."""
    target = tmp_path / "app.ini"
    target.write_text("[other]\nkeep=1", encoding="utf-8")
    deploy_merge("app", target, {"managed": "new"}, "ini")
    assert target.read_text(encoding="utf-8") == (
        "[other]\nkeep=1\n\n[setting]\nmanaged=new\n"
    )


def test_an_ini_merge_renders_booleans_and_nulls(
    tmp_path: Path,
) -> None:
    """``true``/``false`` and an empty value, not Python's ``True``/``None``."""
    target = tmp_path / "app.ini"
    deploy_merge(
        "app", target, {"enabled": True, "disabled": False, "blank": None}, "ini"
    )
    assert target.read_text(encoding="utf-8") == (
        "[setting]\nenabled=true\ndisabled=false\nblank=\n"
    )
