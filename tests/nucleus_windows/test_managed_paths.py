"""Pin the managed PATH getters against unset environment variables."""

import pytest

from nucleus_windows import managed_paths

"""Public API of this test module (empty)."""
__all__ = ()

"""A profile environment every getter can answer from."""
_PROFILE = {
    "USERPROFILE": "C:\\Users\\admin",
    "LOCALAPPDATA": "C:\\Users\\admin\\AppData\\Local",
}


def test_managed_bin_dir_joins_the_component_below_the_profile() -> None:
    """The component name is the short name: the leading dot and suffix are added."""
    for name in managed_paths.MANAGED_BIN_COMPONENTS:
        assert managed_paths.managed_bin_dir(name, _PROFILE) == (
            f"C:\\Users\\admin\\.{name}\\bin"
        )


def test_managed_bin_dir_falls_back_to_userprofile_when_home_is_unset() -> None:
    """``HOME`` names the profile when a native process leaves it unset."""
    environ = {"HOME": "C:\\Users\\admin", **_PROFILE}
    assert managed_paths.managed_bin_dir("bun", environ) == (
        "C:\\Users\\admin\\.bun\\bin"
    )


def test_managed_bin_dir_rejects_an_unknown_component() -> None:
    """The original's ``ValidateSet`` rejected any other name."""
    with pytest.raises(managed_paths.ManagedPathError, match="'deno' is not one of"):
        managed_paths.managed_bin_dir("deno", _PROFILE)


def test_managed_bin_dir_errors_when_no_profile_variable_is_set() -> None:
    """A null ``-Path`` threw instead of returning a relative path."""
    with pytest.raises(managed_paths.ManagedPathError, match="because it is null"):
        managed_paths.managed_bin_dir("bun", {})


def test_scoop_shims_dir_joins_shims_below_userprofile() -> None:
    """Scoop installs to ``%USERPROFILE%\\scoop\\shims``."""
    assert managed_paths.scoop_shims_dir(_PROFILE) == "C:\\Users\\admin\\scoop\\shims"


def test_scoop_shims_dir_errors_when_userprofile_is_unset() -> None:
    """An unset ``USERPROFILE`` was a null ``-Path``, not a relative path."""
    with pytest.raises(managed_paths.ManagedPathError, match="because it is null"):
        managed_paths.scoop_shims_dir({})


def test_llvm_bin_dir_is_constant() -> None:
    """The LLVM directory is fixed, so no environment variable can change it."""
    assert managed_paths.llvm_bin_dir() == "C:\\Program Files\\LLVM\\bin"


def test_user_root_joins_nucleus_below_localappdata() -> None:
    """The USER root is ``%LOCALAPPDATA%\\nucleus``."""
    assert managed_paths.user_root(_PROFILE) == (
        "C:\\Users\\admin\\AppData\\Local\\nucleus"
    )


def test_user_root_errors_when_localappdata_is_unset() -> None:
    """The original threw its own message because the root is undefined."""
    with pytest.raises(
        managed_paths.ManagedPathError,
        match=r"%LOCALAPPDATA% is unset; the nucleus USER root is undefined",
    ):
        managed_paths.user_root({"USERPROFILE": "C:\\Users\\admin"})


def test_user_root_errors_when_localappdata_is_blank() -> None:
    """A whitespace value was unset to the original's whitespace test."""
    with pytest.raises(managed_paths.ManagedPathError, match="is unset"):
        managed_paths.user_root({"LOCALAPPDATA": "  "})


def test_harness_python_exe_joins_the_venv_below_the_user_root() -> None:
    """The interpreter lives in the uv venv under the USER root."""
    assert managed_paths.harness_python_exe(_PROFILE) == (
        "C:\\Users\\admin\\AppData\\Local\\nucleus"
        "\\envs\\harness-python\\Scripts\\python.exe"
    )


def test_harness_python_exe_honours_the_root_override() -> None:
    """An explicit root is the caller's decision, as ``-UserRoot`` was."""
    assert managed_paths.harness_python_exe({}, "D:\\root") == (
        "D:\\root\\envs\\harness-python\\Scripts\\python.exe"
    )


def test_harness_python_exe_errors_when_localappdata_is_unset() -> None:
    """Without a root override the USER root error surfaces unchanged."""
    with pytest.raises(managed_paths.ManagedPathError, match="is unset"):
        managed_paths.harness_python_exe({})


def test_harness_python_exe_errors_on_an_empty_root() -> None:
    """An empty root was an empty ``-Path``, not a relative path."""
    with pytest.raises(managed_paths.ManagedPathError, match="an empty string"):
        managed_paths.harness_python_exe({}, "")


def test_host_path_keeps_the_drive_root_separator() -> None:
    """A bare ``C:`` segment is drive-relative, so the root keeps its separator."""
    assert managed_paths.host_path("C:\\Users\\admin\\nucleus").parts[:2] == (
        "C:\\",
        "Users",
    )


def test_host_path_splits_a_posix_path_unchanged() -> None:
    """A value with no separator stays one component, as a POSIX root answers."""
    assert managed_paths.host_path("/local/nucleus").parts == (
        "/",
        "local",
        "nucleus",
    )
