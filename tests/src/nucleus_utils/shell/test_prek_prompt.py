"""The PowerShell profile prompt hook memoizes checked directories per session.

The profile's ``Invoke-NucleusHookIfNeeded`` calls the shared ``nucleus utils
shell hook`` verb, so zsh and PowerShell share one Git hook implementation.
"""

import json
from pathlib import Path

from tests.scripts_support import REPO_ROOT, capture, require_tool

"""Public API of this test module (empty)."""
__all__ = ()

"""The managed profile template containing the function under test."""
_PROFILE = REPO_ROOT / "src" / "nucleus_utils" / "shell" / "profile.ps1.in"


def _ps_quote(value: str) -> str:
    """Return ``value`` as a single-quoted PowerShell string."""
    return "'" + value.replace("'", "''") + "'"


def _build_case_script(scratch: Path) -> str:
    """Return a PowerShell harness running the prompt hook memoization cases."""
    first_dir = scratch / "first"
    second_dir = scratch / "second"
    for directory in (first_dir, second_dir):
        directory.mkdir(parents=True)
    return (
        "Set-StrictMode -Version Latest\n"
        "$ErrorActionPreference = 'Stop'\n"
        f"$profilePath = {_ps_quote(str(_PROFILE))}\n"
        "$tokens = $null; $errors = $null\n"
        "$ast = [System.Management.Automation.Language.Parser]::ParseFile("
        "$profilePath, [ref]$tokens, [ref]$errors)\n"
        "if ($errors.Count -gt 0) {\n"
        "  throw ($errors | ForEach-Object Message | Join-String -Separator '; ')\n"
        "}\n"
        "$fn = $ast.FindAll({ param($n) "
        "$n -is [System.Management.Automation.Language.FunctionDefinitionAst] "
        "-and $n.Name -eq 'Invoke-NucleusHookIfNeeded' }, $true) "
        "| Select-Object -First 1\n"
        "if (-not $fn) { throw 'Invoke-NucleusHookIfNeeded not found in profile.ps1.in' }\n"
        ". ([scriptblock]::Create($fn.Extent.Text))\n"
        "$script:__nucleusHookCheckedDirs = @{}\n"
        "$script:calls = @()\n"
        f"$firstDir = {_ps_quote(str(first_dir))}\n"
        f"$secondDir = {_ps_quote(str(second_dir))}\n"
        "$originalLocation = Get-Location\n"
        "try {\n"
        "  Set-Location $firstDir\n"
        "  function global:nucleus { param([Parameter(ValueFromRemainingArguments = $true)]"
        "[string[]]$CommandArgs) $script:calls += ($CommandArgs -join '|') }\n"
        "  Invoke-NucleusHookIfNeeded\n"
        "  Invoke-NucleusHookIfNeeded\n"
        "  Set-Location $secondDir\n"
        "  Invoke-NucleusHookIfNeeded\n"
        "  Invoke-NucleusHookIfNeeded\n"
        "} finally {\n"
        "  Set-Location $originalLocation\n"
        "  if (Test-Path Function:\\nucleus) { Remove-Item -Path 'function:nucleus' -Force }\n"
        "}\n"
        "$script:calls | ConvertTo-Json -Compress\n"
    )


def test_hook_prompt_memoizes_directories_and_calls_generic_hook(
    tmp_path: Path,
) -> None:
    """A directory already checked stays silent while a new directory calls the hook."""
    pwsh = require_tool("pwsh")
    script_path = tmp_path / "cases.ps1"
    script_path.write_text(_build_case_script(tmp_path), encoding="utf-8")
    completed = capture(
        (pwsh, "-NoProfile", "-NonInteractive", "-File", str(script_path)),
        cwd=tmp_path,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    parsed: object = json.loads(completed.stdout)
    assert isinstance(parsed, list), completed.stdout
    assert parsed == [
        f"utils|shell|hook|chpwd|{tmp_path / 'first'}",
        f"utils|shell|hook|chpwd|{tmp_path / 'second'}",
    ]
