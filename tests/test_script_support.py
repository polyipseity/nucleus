"""Tests for the shared script-suite process and environment helpers.

``tests/scripts_support.py`` isolates a child's home and repository roots,
configures safe-rm with the fixture config and a scratch trash, and runs
``project_python`` and ``nucleus_command`` under locked uv without a leaked
``VIRTUAL_ENV``.
"""

import os
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from nucleus.core.command import command_argv, command_driver
from tests import scripts_support
from tests.scripts_support import (
    REPO_ROOT,
    environment,
    isolated_test_environment,
    nucleus_command,
    project_python,
    safe_rm_environment,
)

"""Public API of this test module (empty)."""
__all__ = ()

"""The safe-rm fixture config the helper selects."""
_SAFE_RM_CONFIG_FIXTURE = (REPO_ROOT / "tests/fixtures/safe-rm/config").resolve()

"""The Windows executable extension list the isolated environment declares."""
_ISOLATED_PATHEXT = ".COM;.EXE;.BAT;.CMD"

"""A stand-in uv path so the command-helper tests need no host tool lookup."""
_FAKE_UV = "/fake/bin/uv"


def _record_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> list[tuple[tuple[str, ...], dict[str, str] | None, str | None]]:
    """Replace the shared subprocess seam and return recorded child invocations."""

    def fake_require_tool(name: str) -> str:
        """Answer the uv lookup without depending on the host PATH."""
        assert name == "uv", f"unexpected tool lookup: {name}"
        return _FAKE_UV

    def fake_capture(
        argv: Sequence[str],
        *,
        cwd: Path = REPO_ROOT,
        env: Mapping[str, str] | None = None,
        input_text: str | None = None,
    ) -> subprocess.CompletedProcess[str]:
        """Record the child invocation and report an empty successful run."""
        del cwd
        recorded = None if env is None else dict(env)
        calls.append((tuple(argv), recorded, input_text))
        return subprocess.CompletedProcess[str](list(argv), 0, "", "")

    calls: list[tuple[tuple[str, ...], dict[str, str] | None, str | None]] = []
    monkeypatch.setattr(scripts_support, "require_tool", fake_require_tool)
    monkeypatch.setattr(scripts_support, "capture", fake_capture)
    return calls


def test_environment_overrides_and_removes_variables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Overrides replace set values, ``None`` removes them, and the process is untouched."""
    monkeypatch.setenv("NUCLEUS_TEST_HELPER_PRESENT", "base")
    monkeypatch.setenv("NUCLEUS_TEST_HELPER_REMOVED", "value")
    result = environment(
        NUCLEUS_TEST_HELPER_PRESENT="override",
        NUCLEUS_TEST_HELPER_REMOVED=None,
        NUCLEUS_TEST_HELPER_ABSENT=None,
        NUCLEUS_TEST_HELPER_ADDED="new",
    )
    assert result["NUCLEUS_TEST_HELPER_PRESENT"] == "override"
    assert "NUCLEUS_TEST_HELPER_REMOVED" not in result
    assert "NUCLEUS_TEST_HELPER_ABSENT" not in result
    assert result["NUCLEUS_TEST_HELPER_ADDED"] == "new"
    assert os.environ["NUCLEUS_TEST_HELPER_PRESENT"] == "base"
    assert os.environ["NUCLEUS_TEST_HELPER_REMOVED"] == "value"


def test_isolated_test_environment_isolates_home_repo_and_xdg(tmp_path: Path) -> None:
    """Every root points under the test home and the directories are created."""
    home = tmp_path / "home"
    user_root = home / ".local/share/nucleus"
    result = isolated_test_environment(home)
    assert result["HOME"] == str(home)
    assert result["USERPROFILE"] == str(home)
    assert result["LOCALAPPDATA"] == str(home / "AppData/Local")
    assert result["APPDATA"] == str(home / "AppData/Roaming")
    assert result["NUCLEUS_USER_ROOT"] == str(user_root)
    assert result["NUCLEUS_REPO_ROOT"] == str(home / ".repo")
    assert result["PATH"] == str(home / "bin")
    assert result["PATHEXT"] == _ISOLATED_PATHEXT
    assert result["XDG_CONFIG_HOME"] == str(home / ".config")
    assert result["XDG_DATA_HOME"] == str(home / ".local/share")
    assert (user_root / "state/service-stats").is_dir()
    assert (home / ".repo").is_dir()
    assert (home / "AppData/Local").is_dir()
    assert (home / "AppData/Roaming").is_dir()
    assert (home / "bin").is_dir()


def test_isolated_test_environment_honours_explicit_roots(tmp_path: Path) -> None:
    """Caller-named repository and XDG roots win over the home defaults."""
    home = tmp_path / "home"
    repo_root = tmp_path / "repo"
    config_home = tmp_path / "config"
    data_home = tmp_path / "data"
    result = isolated_test_environment(
        home,
        repo_root=repo_root,
        xdg_config_home=config_home,
        xdg_data_home=data_home,
    )
    assert result["NUCLEUS_REPO_ROOT"] == str(repo_root)
    assert result["XDG_CONFIG_HOME"] == str(config_home)
    assert result["XDG_DATA_HOME"] == str(data_home)
    assert repo_root.is_dir()


def test_safe_rm_environment_keeps_a_complete_pair(tmp_path: Path) -> None:
    """A caller-supplied config and trash pair is returned unchanged."""
    original = {
        "SAFE_RM_CONFIG": "/sentinel/config",
        "SAFE_RM_TRASH": "/sentinel/trash",
        "KEEP": "yes",
    }
    result = safe_rm_environment(original, tmp_path)
    assert result == original
    assert result is not original


@pytest.mark.parametrize(
    "initial",
    ({}, {"SAFE_RM_CONFIG": "", "SAFE_RM_TRASH": ""}),
    ids=("absent", "empty"),
)
def test_safe_rm_environment_sets_both_when_unset(
    tmp_path: Path, initial: dict[str, str]
) -> None:
    """With neither variable set, the fixture config and a scratch trash are chosen."""
    result = safe_rm_environment(initial, tmp_path)
    config = Path(result["SAFE_RM_CONFIG"])
    trash = Path(result["SAFE_RM_TRASH"])
    assert config == _SAFE_RM_CONFIG_FIXTURE
    assert config.is_file()
    assert trash == tmp_path / "safe-rm-trash"
    assert trash.is_dir()
    assert trash != Path.home() / ".Trash"


def test_safe_rm_environment_completes_a_half_pair(tmp_path: Path) -> None:
    """Each supplied half survives while the missing half is filled in."""
    config_only = safe_rm_environment({"SAFE_RM_CONFIG": "/sentinel/config"}, tmp_path)
    assert config_only["SAFE_RM_CONFIG"] == "/sentinel/config"
    trash = Path(config_only["SAFE_RM_TRASH"])
    assert trash == tmp_path / "safe-rm-trash"
    assert trash.is_dir()

    trash_only = safe_rm_environment({"SAFE_RM_TRASH": "/sentinel/trash"}, tmp_path)
    assert trash_only["SAFE_RM_TRASH"] == "/sentinel/trash"
    config = Path(trash_only["SAFE_RM_CONFIG"])
    assert config == _SAFE_RM_CONFIG_FIXTURE


def test_safe_rm_environment_reuses_one_scratch_trash(tmp_path: Path) -> None:
    """Repeated calls for one scratch directory pick the same trash, not one per call."""
    first = safe_rm_environment({}, tmp_path)
    second = safe_rm_environment({}, tmp_path)
    assert first["SAFE_RM_TRASH"] == second["SAFE_RM_TRASH"]
    assert first["SAFE_RM_CONFIG"] == second["SAFE_RM_CONFIG"]
    assert Path(first["SAFE_RM_TRASH"]).is_dir()
    other = safe_rm_environment({}, tmp_path / "other")
    assert other["SAFE_RM_TRASH"] != first["SAFE_RM_TRASH"]


def test_project_python_strips_virtual_env_from_an_explicit_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The locked project interpreter child drops VIRTUAL_ENV and keeps other vars."""
    calls = _record_calls(monkeypatch)
    completed = project_python(
        ("-c", "pass"),
        env={"VIRTUAL_ENV": "/sentinel/venv", "KEEP": "yes"},
        input_text="payload",
    )
    assert completed.returncode == 0
    assert len(calls) == 1
    argv, env, input_text = calls[0]
    assert argv == (
        "uv",
        "run",
        "--locked",
        "--project",
        str(REPO_ROOT),
        "python",
        "-c",
        "pass",
    )
    assert env is not None and "VIRTUAL_ENV" not in env
    assert env is not None and env["KEEP"] == "yes"
    assert input_text == "payload"


def test_project_python_strips_inherited_virtual_env_when_env_is_omitted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An omitted environment copies the process environment without VIRTUAL_ENV."""
    calls = _record_calls(monkeypatch)
    monkeypatch.setenv("VIRTUAL_ENV", "/sentinel/venv")
    monkeypatch.setenv("NUCLEUS_TEST_HELPER_KEEP", "yes")
    project_python(("--version",))
    assert len(calls) == 1
    _argv, env, _input_text = calls[0]
    assert env is not None and "VIRTUAL_ENV" not in env
    assert env is not None and env["NUCLEUS_TEST_HELPER_KEEP"] == "yes"


def test_nucleus_command_strips_virtual_env_from_the_command_child(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A nucleus command child runs under uv with no inherited VIRTUAL_ENV."""
    calls = _record_calls(monkeypatch)
    completed = nucleus_command(
        "gc",
        ("--dry-run",),
        env={"VIRTUAL_ENV": "/sentinel/venv", "KEEP": "yes"},
    )
    assert completed.returncode == 0
    assert len(calls) == 1
    argv, env, input_text = calls[0]
    assert argv[:7] == (
        "uv",
        "run",
        "--locked",
        "--project",
        str(REPO_ROOT),
        "python",
        "-c",
    )
    assert argv[8] == str(REPO_ROOT / "src")
    assert argv[9:] == ("gc", "--dry-run")
    assert env is not None and "VIRTUAL_ENV" not in env
    assert env is not None and env["KEEP"] == "yes"
    assert input_text is None


def test_nucleus_command_strips_inherited_virtual_env_when_env_is_omitted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An omitted environment copies the process environment without VIRTUAL_ENV."""
    calls = _record_calls(monkeypatch)
    monkeypatch.setenv("VIRTUAL_ENV", "/sentinel/venv")
    nucleus_command("utils", ("--help",))
    assert len(calls) == 1
    _argv, env, _input_text = calls[0]
    assert env is not None and "VIRTUAL_ENV" not in env


def test_nucleus_command_argv_uses_the_shared_checkout_driver(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The helper wraps the shared driver program for the locked project python."""
    monkeypatch.setattr(scripts_support, "require_tool", lambda _name: _FAKE_UV)
    argv = scripts_support.nucleus_command_argv("gc", ("--dry-run",))
    assert argv == (
        "uv",
        "run",
        "--locked",
        "--project",
        str(REPO_ROOT),
        "python",
        *command_argv(REPO_ROOT / "src", "gc", "--dry-run")[1:],
    )
    assert argv[7] == command_driver()
