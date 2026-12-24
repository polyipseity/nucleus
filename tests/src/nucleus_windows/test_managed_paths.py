"""Pin the managed PATH getters against unset environment variables."""

from pathlib import Path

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
    """An unknown component name is rejected."""
    with pytest.raises(managed_paths.ManagedPathError, match="'deno' is not one of"):
        managed_paths.managed_bin_dir("deno", _PROFILE)


def test_managed_bin_dir_errors_when_no_profile_variable_is_set() -> None:
    """A profile-less environment is an error, not a relative path."""
    with pytest.raises(managed_paths.ManagedPathError, match="because it is null"):
        managed_paths.managed_bin_dir("bun", {})


def test_scoop_shims_dir_joins_shims_below_userprofile() -> None:
    """Scoop installs to ``%USERPROFILE%\\scoop\\shims``."""
    assert managed_paths.scoop_shims_dir(_PROFILE) == "C:\\Users\\admin\\scoop\\shims"


def test_scoop_shims_dir_errors_when_userprofile_is_unset() -> None:
    """An unset ``USERPROFILE`` is an error, not a relative path."""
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
    """An unset ``LOCALAPPDATA`` raises the undefined-root error."""
    with pytest.raises(
        managed_paths.ManagedPathError,
        match=r"%LOCALAPPDATA% is unset; the nucleus USER root is undefined",
    ):
        managed_paths.user_root({"USERPROFILE": "C:\\Users\\admin"})


def test_user_root_errors_when_localappdata_is_blank() -> None:
    """A whitespace ``LOCALAPPDATA`` is treated as unset."""
    with pytest.raises(managed_paths.ManagedPathError, match="is unset"):
        managed_paths.user_root({"LOCALAPPDATA": "  "})


def test_harness_python_exe_joins_the_venv_below_the_user_root() -> None:
    """The interpreter lives in the uv venv under the USER root."""
    assert managed_paths.harness_python_exe(_PROFILE) == (
        "C:\\Users\\admin\\AppData\\Local\\nucleus"
        "\\envs\\harness-python\\Scripts\\python.exe"
    )


def test_harness_python_exe_honours_the_root_override() -> None:
    """An explicit root overrides the environment."""
    assert managed_paths.harness_python_exe({}, "D:\\root") == (
        "D:\\root\\envs\\harness-python\\Scripts\\python.exe"
    )


def test_harness_python_exe_errors_when_localappdata_is_unset() -> None:
    """Without a root override the USER root error surfaces unchanged."""
    with pytest.raises(managed_paths.ManagedPathError, match="is unset"):
        managed_paths.harness_python_exe({})


def test_harness_python_exe_errors_on_an_empty_root() -> None:
    """An empty root is an error, not a relative path."""
    with pytest.raises(managed_paths.ManagedPathError, match="an empty string"):
        managed_paths.harness_python_exe({}, "")


def test_host_path_keeps_the_drive_root_separator() -> None:
    """A bare ``C:`` segment is drive-relative, so the root keeps its separator."""
    assert managed_paths.host_path("C:\\Users\\admin\\nucleus").parts[:2] == (
        "C:\\",
        "Users",
    )


def test_host_path_splits_a_posix_path_unchanged() -> None:
    """A value with no backslash is the host's own parsing of the same path."""
    assert managed_paths.host_path("/local/nucleus") == Path("/local/nucleus")


def test_managed_path_directories_keeps_the_managed_bin_entries() -> None:
    """Only entries naming a ``nucleus\\bin`` directory survive, in PATH order."""
    environ = {
        "PATH": (
            r"C:\Users\me\.local\bin;C:\Users\me\AppData\Local\nucleus\bin;"
            r"C:\ProgramData\nucleus\bin;C:\Windows\System32"
        )
    }
    assert managed_paths.managed_path_directories(environ) == (
        r"C:\Users\me\AppData\Local\nucleus\bin;C:\ProgramData\nucleus\bin"
    )


def test_managed_path_directories_matches_case_insensitively() -> None:
    """Windows PATH matching ignores case, as the managed filter always has."""
    environ = {"PATH": r"D:\NUCLEUS\BIN;C:\nucleus\BIN;C:\nucleus\bin"}
    assert managed_paths.managed_path_directories(environ) == (
        r"D:\NUCLEUS\BIN;C:\nucleus\BIN;C:\nucleus\bin"
    )


def test_managed_path_directories_answers_empty_without_a_managed_entry() -> None:
    """An unset or unmatched PATH keeps nothing."""
    assert managed_paths.managed_path_directories({}) == ""
    assert managed_paths.managed_path_directories({"PATH": r"C:\Windows"}) == ""


def test_profile_dir_prefers_userprofile_then_home() -> None:
    """USERPROFILE answers first and HOME names the profile when it is unset."""
    assert (
        managed_paths.profile_dir(
            {"USERPROFILE": "C:\\Users\\win", "HOME": "/home/posix"}
        )
        == "C:\\Users\\win"
    )
    assert managed_paths.profile_dir({"HOME": "/home/posix"}) == "/home/posix"


def test_profile_dir_errors_when_no_profile_variable_is_set() -> None:
    """A profile-less environment is an error, not an invented directory."""
    with pytest.raises(
        managed_paths.ManagedPathError, match="neither USERPROFILE nor HOME"
    ):
        managed_paths.profile_dir({})
    with pytest.raises(
        managed_paths.ManagedPathError, match="neither USERPROFILE nor HOME"
    ):
        managed_paths.profile_dir({"USERPROFILE": "  ", "HOME": ""})


def test_program_data_answers_the_environment_value() -> None:
    """The machine ProgramData directory comes from PROGRAMDATA."""
    assert (
        managed_paths.program_data({"PROGRAMDATA": "C:\\ProgramData"})
        == "C:\\ProgramData"
    )


def test_program_data_errors_when_unset_or_blank() -> None:
    """Without PROGRAMDATA the machine directory is undefined."""
    with pytest.raises(managed_paths.ManagedPathError, match="PROGRAMDATA is unset"):
        managed_paths.program_data({})
    with pytest.raises(managed_paths.ManagedPathError, match="PROGRAMDATA is unset"):
        managed_paths.program_data({"PROGRAMDATA": "  "})


def test_host_path_normalizes_a_user_root_below_a_posix_localappdata() -> None:
    """The USER root composes with host_path for an environment's own separator."""
    environ = {"LOCALAPPDATA": "/tmp/local"}
    assert managed_paths.host_path(managed_paths.user_root(environ)) == (
        Path("/tmp/local") / "nucleus"
    )
