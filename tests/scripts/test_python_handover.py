"""The Python handover bridge's return-versus-exit contract and profile wiring."""

import os
import re
import sys
from pathlib import Path

from tests.scripts_support import REPO_ROOT, capture, environment, require_tool

"""Public API of this test module (empty)."""
__all__ = ()

"""The shared PowerShell handover helper."""
_HANDOVER = REPO_ROOT / "src/scripts/lib/python-handover.ps1"

"""The managed PowerShell profile template."""
_PROFILE = REPO_ROOT / "src/scripts/shell/profile.ps1.in"


def _ps_quote(value: str) -> str:
    """Return ``value`` as a single-quoted PowerShell string."""
    return "'" + value.replace("'", "''") + "'"


def _stub_path(tmp_path: Path) -> str:
    """Create the stand-in that exits 7 and return the PATH that finds it."""
    stub_dir = tmp_path / "stub"
    stub_dir.mkdir()
    if sys.platform == "win32":
        # WHY the batch uv stand-in: Windows batch argument handling breaks on
        # the helper's multiline python -c payload, while the uv fallback argv
        # is single-line and exercises the same return-versus-exit contract.
        (stub_dir / "uv.cmd").write_text(
            "@echo off\r\nexit /b 7\r\n", encoding="utf-8", newline=""
        )
        system32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
        return f"{stub_dir}{os.pathsep}{system32}"
    marker = tmp_path / "python-probe.marker"
    stub = stub_dir / "python3.14"
    stub.write_text(
        f'#!/bin/sh\nif [ -f "{marker}" ]; then exit 7; fi\n: > "{marker}"\nexit 0\n',
        encoding="utf-8",
    )
    stub.chmod(0o755)
    base = os.environ.get("PATH", "")
    return f"{stub_dir}{os.pathsep}{base}" if base else str(stub_dir)


def _run_handover(
    tmp_path: Path, case: str, script: str, path_value: str
) -> tuple[int, str, str]:
    """Run one generated PowerShell case with a PATH and return status and streams."""
    pwsh = require_tool("pwsh")
    case_script = tmp_path / f"{case}.ps1"
    case_script.write_text(script, encoding="utf-8")
    env = environment(PATH=path_value)
    completed = capture(
        (pwsh, "-NoProfile", "-NonInteractive", "-File", str(case_script)),
        cwd=tmp_path,
        env=env,
    )
    return completed.returncode, completed.stdout, completed.stderr


def test_handover_no_exit_returns_the_commands_code_to_the_caller(
    tmp_path: Path,
) -> None:
    """``-NoExit`` returns the handover command's status in ``$LASTEXITCODE``."""
    script = (
        "$ErrorActionPreference = 'Stop'\n"
        "$PSStyle.OutputRendering = 'PlainText'\n"
        f". {_ps_quote(str(_HANDOVER))}\n"
        "Invoke-NucleusPythonHandover -Command 'gc' -Module 'nucleus_gc' "
        f"-RepoRoot {_ps_quote(str(REPO_ROOT))} -Arguments @('--help') -NoExit\n"
        'Write-Output "marker=$LASTEXITCODE"\n'
    )
    status, out, err = _run_handover(tmp_path, "no-exit", script, _stub_path(tmp_path))
    assert status == 0 and out.rstrip("\r\n") == "marker=7", (
        f"status={status} out={out!r} err={err}"
    )


def test_handover_without_no_exit_ends_the_process_with_the_code(
    tmp_path: Path,
) -> None:
    """Without ``-NoExit``, the handover process ends with the command's code."""
    script = (
        "$ErrorActionPreference = 'Stop'\n"
        "$PSStyle.OutputRendering = 'PlainText'\n"
        f". {_ps_quote(str(_HANDOVER))}\n"
        "Invoke-NucleusPythonHandover -Command 'gc' -Module 'nucleus_gc' "
        f"-RepoRoot {_ps_quote(str(REPO_ROOT))} -Arguments @('--help')\n"
        "Write-Output 'marker=after'\n"
    )
    status, out, err = _run_handover(tmp_path, "exiting", script, _stub_path(tmp_path))
    assert status == 7 and out == "", f"status={status} out={out!r} err={err}"


def test_handover_reports_missing_interpreter_and_returns_one(
    tmp_path: Path,
) -> None:
    """With neither interpreter nor uv, ``-NoExit`` reports both and returns 1."""
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    script = (
        "$ErrorActionPreference = 'Stop'\n"
        "$PSStyle.OutputRendering = 'PlainText'\n"
        f". {_ps_quote(str(_HANDOVER))}\n"
        "Invoke-NucleusPythonHandover -Command 'gc' -Module 'nucleus_gc' "
        f"-RepoRoot {_ps_quote(str(REPO_ROOT))} -Arguments @() -NoExit\n"
        'Write-Output "marker=$LASTEXITCODE"\n'
    )
    status, out, err = _run_handover(tmp_path, "missing", script, str(empty_dir))
    flattened = re.sub(r"(?m)^\s*\|\s*", " ", err)
    flattened = re.sub(r"\s+", " ", flattened)
    assert status == 0 and out.rstrip("\r\n") == "marker=1", (
        f"status={status} out={out!r} err={err}"
    )
    assert "needs Python 3.14 or newer, and uv is not available either" in flattened, (
        flattened
    )
    assert "hint: install Python 3.14 or uv, then re-run this script." in flattened


def test_profile_every_handover_call_passes_no_exit() -> None:
    """Every managed-profile handover call takes the returning half."""
    lines = _PROFILE.read_text(encoding="utf-8").splitlines()
    calls = [line for line in lines if "Invoke-NucleusPythonHandover -Command" in line]
    returning = [
        line
        for line in calls
        if re.search(r"Invoke-NucleusPythonHandover -Command.*-NoExit\s*$", line)
    ]
    assert len(calls) > 0 and len(calls) == len(returning), (
        f"{len(calls)} call(s), {len(returning)} with -NoExit"
    )


def test_profile_every_handover_module_exists_under_src() -> None:
    """Every module named by a profile handover wrapper exists under ``src``."""
    text = _PROFILE.read_text(encoding="utf-8")
    modules = re.findall(r"Invoke-NucleusPythonCommand .*-Module '([a-z_]+)'", text)
    missing = [
        module
        for module in modules
        if not (REPO_ROOT / "src" / module / "__init__.py").is_file()
    ]
    assert modules and missing == [], f"read {modules} missing: {missing or 'none'}"
