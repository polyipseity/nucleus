"""The Python handover bridge's return-versus-exit contract and profile wiring."""

import os
import re
import sys
from pathlib import Path

from tests.scripts_support import REPO_ROOT, capture, environment, require_tool

"""Public API of this test module (empty)."""
__all__ = ()

"""The shared PowerShell handover helper."""
_HANDOVER = REPO_ROOT / "src/nucleus_utils/shell/python-handover.ps1"

"""The managed PowerShell profile template."""
_PROFILE = REPO_ROOT / "src/nucleus_utils/shell/profile.ps1.in"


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


def _uv_only_path(tmp_path: Path) -> str:
    """Create a uv stub that prints its arguments and exit 7; return the PATH."""
    stub_dir = tmp_path / "uv-stub"
    stub_dir.mkdir()
    if sys.platform == "win32":
        lines = ["@echo off"]
        lines.extend(f"echo %~{index}" for index in range(1, 8))
        lines.append("exit /b 7")
        (stub_dir / "uv.cmd").write_text(
            "\r\n".join(lines) + "\r\n", encoding="utf-8", newline=""
        )
        system32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
        return f"{stub_dir}{os.pathsep}{system32}"
    stub = stub_dir / "uv"
    stub.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\"\nexit 7\n", encoding="utf-8")
    stub.chmod(0o755)
    return str(stub_dir)


def _module_exists(module: str) -> bool:
    """Return whether ``module`` resolves to a source file under ``src``."""
    base = REPO_ROOT / "src"
    parts = module.split(".")
    target = base.joinpath(*parts)
    return target.with_suffix(".py").is_file() or (target / "__init__.py").is_file()


def _run_handover(
    tmp_path: Path,
    case: str,
    script: str,
    path_value: str,
    **env_overrides: str,
) -> tuple[int, str, str]:
    """Run one generated PowerShell case with a PATH and return status and streams."""
    pwsh = require_tool("pwsh")
    case_script = tmp_path / f"{case}.ps1"
    case_script.write_text(script, encoding="utf-8")
    env = environment(PATH=path_value, **env_overrides)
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
    assert (
        "nucleus gc: error: needs Python 3.14 or newer, and uv is not available either"
        in flattened
    ), flattened
    assert "error: nucleus gc needs" not in flattened
    assert "hint: install Python 3.14 or uv, then re-run this script." in flattened


def test_handover_uv_fallback_store_dispatch_passes_arguments_without_duplicating_nucleus(
    tmp_path: Path,
) -> None:
    """The uv fallback runs ``nucleus <subcommand>`` once for store dispatch."""
    script = (
        "$ErrorActionPreference = 'Stop'\n"
        "$PSStyle.OutputRendering = 'PlainText'\n"
        f". {_ps_quote(str(_HANDOVER))}\n"
        "Invoke-NucleusPythonHandover -Command 'nucleus' -Module 'nucleus.store' "
        f"-RepoRoot {_ps_quote(str(REPO_ROOT))} -Arguments @('gc', '--help') -NoExit\n"
        'Write-Output "marker=$LASTEXITCODE"\n'
    )
    status, out, err = _run_handover(
        tmp_path, "uv-store", script, _uv_only_path(tmp_path)
    )
    assert status == 0 and err == "", f"status={status} out={out!r} err={err}"
    assert out.splitlines() == [
        "run",
        "--locked",
        "--project",
        str(REPO_ROOT),
        "nucleus",
        "gc",
        "--help",
        "marker=7",
    ], out


def test_handover_uv_fallback_direct_module_keeps_command_before_arguments(
    tmp_path: Path,
) -> None:
    """The uv fallback passes ``$Command`` once before the caller arguments."""
    script = (
        "$ErrorActionPreference = 'Stop'\n"
        "$PSStyle.OutputRendering = 'PlainText'\n"
        f". {_ps_quote(str(_HANDOVER))}\n"
        "Invoke-NucleusPythonHandover -Command 'gc' -Module 'nucleus_gc' "
        f"-RepoRoot {_ps_quote(str(REPO_ROOT))} -Arguments @('--help') -NoExit\n"
        'Write-Output "marker=$LASTEXITCODE"\n'
    )
    status, out, err = _run_handover(
        tmp_path, "uv-direct", script, _uv_only_path(tmp_path)
    )
    assert status == 0 and err == "", f"status={status} out={out!r} err={err}"
    assert out.splitlines() == [
        "run",
        "--locked",
        "--project",
        str(REPO_ROOT),
        "nucleus",
        "gc",
        "--help",
        "marker=7",
    ], out


def test_handover_header_names_live_callers_not_removed_scripts() -> None:
    """The handover header names its live callers, not removed scripts."""
    text = _HANDOVER.read_text(encoding="utf-8")
    assert "scripts/<command>.ps1" not in text
    header = "\n".join(text.splitlines()[:8])
    assert "profile.ps1.in" in header
    assert "scripts/bootstrap.ps1" in header
    assert "task and service wrappers" in header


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
    modules = re.findall(r"Invoke-NucleusPythonCommand .*-Module '([a-z_.]+)'", text)
    missing = [module for module in modules if not _module_exists(module)]
    assert modules and missing == [], f"read {modules} missing: {missing or 'none'}"


def _uv_env_path(tmp_path: Path) -> str:
    """Create a uv stub that prints the strict variable and succeeds."""
    stub_dir = tmp_path / "uv-env-stub"
    stub_dir.mkdir()
    if sys.platform == "win32":
        (stub_dir / "uv.cmd").write_text(
            "@echo off\r\necho strict=%NUCLEUS_NONINTERACTIVE%\r\nexit /b 0\r\n",
            encoding="utf-8",
            newline="",
        )
        system32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
        return f"{stub_dir}{os.pathsep}{system32}"
    stub = stub_dir / "uv"
    stub.write_text(
        '#!/bin/sh\nprintf "strict=%s\\n" "$NUCLEUS_NONINTERACTIVE"\nexit 0\n',
        encoding="utf-8",
    )
    stub.chmod(0o755)
    return str(stub_dir)


def test_handover_inherits_strict_mode_without_clearing_it(tmp_path: Path) -> None:
    """The Python handover passes NUCLEUS_NONINTERACTIVE through to its child."""
    script = (
        "$ErrorActionPreference = 'Stop'\n"
        "$PSStyle.OutputRendering = 'PlainText'\n"
        f". {_ps_quote(str(_HANDOVER))}\n"
        "Invoke-NucleusPythonHandover -Command 'gc' -Module 'nucleus_gc' "
        f"-RepoRoot {_ps_quote(str(REPO_ROOT))} -Arguments @('--help') -NoExit\n"
        'Write-Output "marker=$LASTEXITCODE"\n'
    )
    status, out, err = _run_handover(
        tmp_path,
        "strict-env",
        script,
        _uv_env_path(tmp_path),
        NUCLEUS_NONINTERACTIVE="1",
    )
    assert status == 0, f"status={status} out={out!r} err={err}"
    assert "strict=1" in out.splitlines(), f"out={out!r} err={err}"
    assert "marker=0" in out.splitlines(), f"out={out!r} err={err}"
