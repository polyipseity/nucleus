"""The PowerShell profile resolves the checkout through the installed command."""

import os
import re
import shlex
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

import pytest

from nucleus.core import repo, stream
from nucleus_windows import shell_profile
from tests.scripts_support import REPO_ROOT, capture, environment, require_tool

"""Public API of this test module (empty)."""
__all__ = ()

"""The shared profile template rendered into each case."""
_PROFILE_TEMPLATE = REPO_ROOT / "src/nucleus_utils/shell/profile.ps1.in"

"""The Python source the stub installed command runs."""
_LAUNCHER_SOURCE = (
    "import sys\n"
    "from nucleus import Invocation\n"
    "from nucleus_utils.cli import main\n"
    "args = tuple(sys.argv[1:])\n"
    "raise SystemExit(main(Invocation(args[0], args[1:], frozenset(), {})))\n"
)

"""A store path no case accepts, matching the core resolver's own guard."""
_STORE = "/nix/store/nonexistent-source"

"""The store-path arm is POSIX, because only a POSIX host has a Nix store."""
_posix = pytest.mark.skipif(sys.platform == "win32", reason="a Nix store path is POSIX")


def _render_profile(directory: Path) -> Path:
    """Render the shared template into a temporary profile file."""
    shared = _PROFILE_TEMPLATE.read_text(encoding="utf-8")
    lines = shell_profile.block(shared, (), (), "")
    profile = directory / "profile.ps1"
    profile.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return profile


def _installed_command(directory: Path, *, failing: bool = False) -> Path:
    """Create the stub installed command and return its directory."""
    directory.mkdir(parents=True, exist_ok=True)
    python = sys.executable
    if failing:
        if sys.platform == "win32":
            command = directory / "nucleus.cmd"
            command.write_text(
                "@echo off\r\nexit /b 3\r\n", encoding="utf-8", newline=""
            )
        else:
            command = directory / "nucleus"
            command.write_text("#!/bin/sh\nexit 3\n", encoding="utf-8")
            command.chmod(0o755)
        return directory
    launcher = directory / "nucleus_launcher.py"
    launcher.write_text(_LAUNCHER_SOURCE, encoding="utf-8")
    if sys.platform == "win32":
        command = directory / "nucleus.cmd"
        command.write_text(
            f'@echo off\r\n"{python}" "{launcher}" %*\r\nexit /b %errorlevel%\r\n',
            encoding="utf-8",
            newline="",
        )
    else:
        command = directory / "nucleus"
        command.write_text(
            f'#!/bin/sh\nexec {shlex.quote(python)} {shlex.quote(str(launcher))} "$@"\n',
            encoding="utf-8",
        )
        command.chmod(0o755)
    return directory


def _checkout(root: Path) -> Path:
    """Create the minimum checkout the resolver accepts and return it resolved."""
    (root / "src").mkdir(parents=True)
    (root / "src" / "flake.nix").write_text("{}", encoding="utf-8")
    return root.resolve()


def _run_resolver(
    profile: Path,
    command_directory: Path,
    cwd: Path,
    overrides: Mapping[str, str | None] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run the profile's resolver in pwsh with the stub command first on PATH."""
    pwsh = require_tool("pwsh")
    escaped = str(profile).replace("'", "''")
    command = (
        "$PSStyle.OutputRendering = 'PlainText'; "
        f". '{escaped}'; "
        "$root = Resolve-NucleusRepoRoot; "
        'Write-Output "root=$root"'
    )
    inherited = os.environ.get("PATH", "")
    path_value = (
        str(command_directory)
        if not inherited
        else f"{command_directory}{os.pathsep}{inherited}"
    )
    env = environment(
        PATH=path_value,
        PYTHONPATH=str(REPO_ROOT / "src"),
        VIRTUAL_ENV=None,
        NUCLEUS_REPO_ROOT=None,
        NUCLEUS_REPO_ROOT_SYSTEM_FILE=str(profile.parent / "absent-repo-root"),
    )
    for name, value in (overrides or {}).items():
        if value is None:
            env.pop(name, None)
        else:
            env[name] = value
    return capture(
        (pwsh, "-NoProfile", "-NonInteractive", "-Command", command),
        cwd=cwd,
        env=env,
        input_text="",
    )


def _reported_root(completed: subprocess.CompletedProcess[str]) -> Path:
    """Return the root the case printed, failing when it reported none."""
    assert completed.returncode == 0, (
        f"status={completed.returncode} stdout={completed.stdout!r} "
        f"stderr={completed.stderr!r}"
    )
    values = [
        line.removeprefix("root=")
        for line in completed.stdout.splitlines()
        if line.startswith("root=")
    ]
    assert len(values) == 1, completed.stdout + completed.stderr
    return Path(values[0]).resolve()


def test_profile_delegates_checkout_resolution_to_the_installed_command() -> None:
    """The profile carries no separate env or git resolver of its own."""
    template = _PROFILE_TEMPLATE.read_text(encoding="utf-8")
    start = template.index("function Resolve-NucleusRepoRoot {")
    function_text = template[start : template.index("\n}", start)]
    assert "utils shell repo-root" in function_text
    assert "git rev-parse" not in function_text
    assert "NUCLEUS_REPO_ROOT" not in function_text


def test_resolver_returns_the_environment_checkout(tmp_path: Path) -> None:
    """The installed command resolves ``NUCLEUS_REPO_ROOT`` and returns it."""
    profile = _render_profile(tmp_path)
    command_directory = _installed_command(tmp_path / "bin")
    root = _checkout(tmp_path / "checkout")

    completed = _run_resolver(
        profile,
        command_directory,
        tmp_path,
        {"NUCLEUS_REPO_ROOT": str(root)},
    )
    assert _reported_root(completed) == root.resolve()


def test_resolver_reads_the_system_repo_root_file(tmp_path: Path) -> None:
    """The installed command resolves the SYSTEM repo-root file."""
    profile = _render_profile(tmp_path)
    command_directory = _installed_command(tmp_path / "bin")
    root = _checkout(tmp_path / "checkout")
    record = tmp_path / "repo-root"
    record.write_text(f"{root}\n", encoding="utf-8")

    completed = _run_resolver(
        profile,
        command_directory,
        tmp_path,
        {repo.REPO_ROOT_FILE_ENV: str(record)},
    )
    assert _reported_root(completed) == root.resolve()


def test_resolver_uses_the_git_checkout(tmp_path: Path) -> None:
    """The installed command resolves a checkout discovered by git."""
    profile = _render_profile(tmp_path)
    command_directory = _installed_command(tmp_path / "bin")
    root = _checkout(tmp_path / "checkout")
    stream.run(
        (require_tool("git"), "init", "-q", str(root)),
        display=stream.Display.HIDDEN,
        label="test",
        reason=stream.HiddenReason.BACKGROUND,
        check=True,
    )

    completed = _run_resolver(profile, command_directory, root)
    assert _reported_root(completed) == root.resolve()


@_posix
def test_resolver_refuses_a_store_override_and_falls_back_to_git(
    tmp_path: Path,
) -> None:
    """A store snapshot in the env is warned about and git still resolves."""
    profile = _render_profile(tmp_path)
    command_directory = _installed_command(tmp_path / "bin")
    root = _checkout(tmp_path / "checkout")
    stream.run(
        (require_tool("git"), "init", "-q", str(root)),
        display=stream.Display.HIDDEN,
        label="test",
        reason=stream.HiddenReason.BACKGROUND,
        check=True,
    )

    completed = _run_resolver(
        profile,
        command_directory,
        root,
        {"NUCLEUS_REPO_ROOT": _STORE},
    )
    assert _reported_root(completed) == root.resolve()
    assert "Nix store path" in completed.stderr


def test_resolver_fails_without_an_installed_command(tmp_path: Path) -> None:
    """No installed command fails with the shell bootstrap error."""
    profile = _render_profile(tmp_path)
    empty = tmp_path / "empty-bin"
    empty.mkdir()

    completed = _run_resolver(profile, empty, tmp_path, {"PATH": str(empty)})
    assert completed.returncode != 0
    flattened = " ".join(re.sub(r"\s*\|\s*", " ", completed.stderr).split())
    assert (
        "shell integration: error: nucleus command not found; run via nucleus apply"
        in flattened
    )


def test_resolver_reports_a_failing_installed_command(tmp_path: Path) -> None:
    """A non-zero resolver call fails with the shell bootstrap error."""
    profile = _render_profile(tmp_path)
    command_directory = _installed_command(tmp_path / "bin", failing=True)

    completed = _run_resolver(profile, command_directory, tmp_path)
    assert completed.returncode != 0
    flattened = " ".join(re.sub(r"\s*\|\s*", " ", completed.stderr).split())
    assert "shell integration: error: cannot determine the nucleus repository root" in (
        flattened
    )
    assert "run via nucleus apply" in flattened
