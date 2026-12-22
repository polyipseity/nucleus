"""Shared process and environment helpers for script test suites."""

import os
import re
import shutil
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path

"""Public API of this helper module."""
__all__ = (
    "REPO_ROOT",
    "bun_test_suites",
    "capture",
    "environment",
    "isolated_test_environment",
    "nucleus_command",
    "nucleus_command_argv",
    "project_python",
    "project_tool",
    "require_tool",
    "safe_rm_environment",
    "uv_cache_dir",
)

"""The repository root, from this file's location."""
REPO_ROOT = Path(__file__).resolve().parents[1]

"""The pattern that recognizes a non-zero Bun test pass count."""
_BUN_PASS_COUNT = re.compile(r"(^|[^0-9])[1-9][0-9]* pass", re.MULTILINE)

"""The safe-rm configuration fixture the script tests use."""
_SAFE_RM_CONFIG_FIXTURE = REPO_ROOT / "tests/fixtures/safe-rm/config"

"""The child driver that runs one nucleus command from this checkout."""
_NUCLEUS_COMMAND_DRIVER = (
    "import sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from importlib import import_module\n"
    "from nucleus import Invocation\n"
    "command = sys.argv[2]\n"
    "raise SystemExit(import_module(f'nucleus_{command}').main("
    "Invocation(command, tuple(sys.argv[3:]), frozenset(), {})))\n"
)


def require_tool(name: str) -> str:
    """Return the path of ``name`` or fail the test when the tool is absent."""
    found = shutil.which(name)
    if found is None:
        raise AssertionError(f"required tool not found in PATH: {name}")
    return found


def environment(**overrides: str | None) -> dict[str, str]:
    """Copy this process environment with ``overrides`` applied and ``None`` removed."""
    result = dict(os.environ)
    for name, value in overrides.items():
        if value is None:
            result.pop(name, None)
        else:
            result[name] = value
    return result


def capture(
    argv: Sequence[str],
    *,
    cwd: Path = REPO_ROOT,
    env: Mapping[str, str] | None = None,
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run ``argv`` without a shell and capture its exit status and output."""
    return subprocess.run(
        list(argv),
        cwd=cwd,
        env=None if env is None else dict(env),
        input=input_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def isolated_test_environment(
    home: Path,
    *,
    repo_root: Path | None = None,
    xdg_config_home: Path | None = None,
    xdg_data_home: Path | None = None,
) -> dict[str, str]:
    """Return an environment isolated from the operator's home and repository."""
    home.mkdir(parents=True, exist_ok=True)
    user_root = home / ".local/share/nucleus"
    (user_root / "state/service-stats").mkdir(parents=True, exist_ok=True)
    isolated_repo = home / ".repo" if repo_root is None else repo_root
    isolated_repo.mkdir(parents=True, exist_ok=True)
    config_home = home / ".config" if xdg_config_home is None else xdg_config_home
    data_home = home / ".local/share" if xdg_data_home is None else xdg_data_home
    local_app_data = home / "AppData/Local"
    roaming_app_data = home / "AppData/Roaming"
    isolated_bin = home / "bin"
    local_app_data.mkdir(parents=True, exist_ok=True)
    roaming_app_data.mkdir(parents=True, exist_ok=True)
    isolated_bin.mkdir(parents=True, exist_ok=True)
    result = environment(
        HOME=str(home),
        USERPROFILE=str(home),
        LOCALAPPDATA=str(local_app_data),
        APPDATA=str(roaming_app_data),
        NUCLEUS_USER_ROOT=str(user_root),
        NUCLEUS_REPO_ROOT=str(isolated_repo),
        PATH=str(isolated_bin),
        PATHEXT=".COM;.EXE;.BAT;.CMD",
        XDG_CONFIG_HOME=str(config_home),
        XDG_DATA_HOME=str(data_home),
    )
    return result


def safe_rm_environment(env: dict[str, str], tmp_path: Path) -> dict[str, str]:
    """Point safe-rm at the fixture config and a scratch trash in ``tmp_path``."""
    result = dict(env)
    config = result.get("SAFE_RM_CONFIG")
    trash = result.get("SAFE_RM_TRASH")
    if config is not None and config != "" and trash is not None and trash != "":
        return result
    if config is None or config == "":
        result["SAFE_RM_CONFIG"] = str(_SAFE_RM_CONFIG_FIXTURE.resolve())
    if trash is None or trash == "":
        trash_path = tmp_path / "safe-rm-trash"
        trash_path.mkdir(parents=True, exist_ok=True)
        result["SAFE_RM_TRASH"] = str(trash_path)
    return result


def _project_env(env: Mapping[str, str] | None) -> dict[str, str]:
    """Return the child environment for ``uv run`` without a leaking VIRTUAL_ENV."""
    result = dict(os.environ if env is None else env)
    result.pop("VIRTUAL_ENV", None)
    return result


def bun_test_suites(*suites: Path) -> None:
    """Run Bun test files and require a zero exit with a non-zero pass count."""
    bun = require_tool("bun")
    completed = capture((bun, "test", *(str(suite) for suite in suites)), cwd=REPO_ROOT)
    output = completed.stdout + completed.stderr
    assert completed.returncode == 0, output
    assert _BUN_PASS_COUNT.search(output), f"no non-zero pass count in: {output}"


def nucleus_command_argv(
    command: str, arguments: Sequence[str] = ()
) -> tuple[str, ...]:
    """Return the locked-uv argv that runs ``command`` from this checkout.

    Callers invoking the argv directly strip ``VIRTUAL_ENV`` themselves.
    """
    require_tool("uv")
    return (
        "uv",
        "run",
        "--locked",
        "--project",
        str(REPO_ROOT),
        "python",
        "-c",
        _NUCLEUS_COMMAND_DRIVER,
        str(REPO_ROOT / "src"),
        command,
        *arguments,
    )


def nucleus_command(
    command: str,
    arguments: Sequence[str] = (),
    *,
    cwd: Path = REPO_ROOT,
    env: Mapping[str, str] | None = None,
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run one nucleus command from this checkout and capture its output."""
    return capture(
        nucleus_command_argv(command, arguments),
        cwd=cwd,
        env=_project_env(env),
        input_text=input_text,
    )


def project_python(
    arguments: Sequence[str],
    *,
    cwd: Path = REPO_ROOT,
    env: Mapping[str, str] | None = None,
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run the locked project interpreter with ``arguments``."""
    require_tool("uv")
    return capture(
        ("uv", "run", "--locked", "--project", str(REPO_ROOT), "python", *arguments),
        cwd=cwd,
        env=_project_env(env),
        input_text=input_text,
    )


def project_tool(
    name: str,
    arguments: Sequence[str],
    *,
    cwd: Path = REPO_ROOT,
    env: Mapping[str, str] | None = None,
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run the locked project tool ``name`` with ``arguments``."""
    require_tool("uv")
    return capture(
        ("uv", "run", "--locked", "--project", str(REPO_ROOT), name, *arguments),
        cwd=cwd,
        env=_project_env(env),
        input_text=input_text,
    )


def uv_cache_dir() -> Path:
    """Return uv's cache directory from the active user's environment."""
    require_tool("uv")
    completed = capture(("uv", "cache", "dir"))
    if completed.returncode != 0:
        raise AssertionError(
            f"uv cache dir failed with {completed.returncode}: {completed.stderr}"
        )
    return Path(completed.stdout.strip())
