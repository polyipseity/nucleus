"""The prompt hook installer's directory memo, repository memo, and opt-out.

The profile's ``Invoke-PrekHookInstallIfNeeded`` runs on every prompt, so the
suite pins that the directory probe, the repository install, and the missing
``prek.toml`` opt-out each keep their observable child-process counts.
"""

import json
from collections.abc import Mapping
from pathlib import Path
from typing import cast

import pytest

from tests.scripts_support import REPO_ROOT, capture, require_tool

"""Public API of this test module (empty)."""
__all__ = ()

"""The managed profile template containing the function under test."""
_PROFILE = REPO_ROOT / "src/nucleus_utils/shell/profile.ps1.in"


def _ps_quote(value: str) -> str:
    """Return ``value`` as a single-quoted PowerShell string."""
    return "'" + value.replace("'", "''") + "'"


def _build_case_script(scratch: Path) -> str:
    """Return a PowerShell harness that runs all four install cases."""
    repo_with_config = scratch / "with-config"
    repo_without_config = scratch / "without-config"
    first_dir = scratch / "first"
    second_dir = scratch / "second"
    for directory in (repo_with_config, repo_without_config, first_dir, second_dir):
        directory.mkdir(parents=True)
    (repo_with_config / "prek.toml").write_text("", encoding="utf-8")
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
        "-and $n.Name -eq 'Invoke-PrekHookInstallIfNeeded' }, $true) "
        "| Select-Object -First 1\n"
        "if (-not $fn) { throw 'Invoke-PrekHookInstallIfNeeded not found in profile.ps1.in' }\n"
        ". ([scriptblock]::Create($fn.Extent.Text))\n"
        "function global:git { $script:gitCalls++; $global:LASTEXITCODE = 0; return $script:FakeRepo }\n"
        "function global:prek { $script:prekCalls++; Write-Output 'prek-stdout-marker'; Write-Warning 'prek-warning-marker'; $global:LASTEXITCODE = 0 }\n"
        "function Initialize-PrekCase([string]$Repo) {\n"
        "  $script:gitCalls = 0\n"
        "  $script:prekCalls = 0\n"
        "  $script:FakeRepo = $Repo\n"
        "  $script:__nucleusPrekCheckedDirs = @{}\n"
        "  $script:__nucleusPrekCheckedRepos = @{}\n"
        "  $script:__nucleusPrekInstallInProgress = $false\n"
        "}\n"
        f"$repoWithConfig = {_ps_quote(str(repo_with_config))}\n"
        f"$repoWithoutConfig = {_ps_quote(str(repo_without_config))}\n"
        f"$firstDir = {_ps_quote(str(first_dir))}\n"
        f"$secondDir = {_ps_quote(str(second_dir))}\n"
        "$results = [ordered]@{}\n"
        "function Record-Count([string]$Name, [int]$Actual) { $results[$Name] = $Actual }\n"
        "$originalLocation = Get-Location\n"
        "try {\n"
        "  Initialize-PrekCase $repoWithConfig\n"
        "  Set-Location $firstDir\n"
        "  Invoke-PrekHookInstallIfNeeded\n"
        "  Invoke-PrekHookInstallIfNeeded\n"
        "  Record-Count 'same directory twice probes git once' $script:gitCalls\n"
        "  Record-Count 'same directory twice installs once' $script:prekCalls\n"
        "  Invoke-PrekHookInstallIfNeeded\n"
        "  Set-Location $secondDir\n"
        "  Invoke-PrekHookInstallIfNeeded\n"
        "  Record-Count 'a second directory probes git again' $script:gitCalls\n"
        "  Record-Count 'a second directory does not reinstall' $script:prekCalls\n"
        "  Initialize-PrekCase $repoWithoutConfig\n"
        "  Set-Location $firstDir\n"
        "  Invoke-PrekHookInstallIfNeeded\n"
        "  Invoke-PrekHookInstallIfNeeded\n"
        "  Record-Count 'a repository without prek.toml probes git once' $script:gitCalls\n"
        "  Record-Count 'a repository without prek.toml never installs' $script:prekCalls\n"
        "  Initialize-PrekCase $repoWithConfig\n"
        "  $env:NUCLEUS_NONINTERACTIVE = '1'\n"
        "  Set-Location $firstDir\n"
        "  Invoke-PrekHookInstallIfNeeded\n"
        "  Record-Count 'strict mode still probes git' $script:gitCalls\n"
        "  Record-Count 'strict mode still installs' $script:prekCalls\n"
        "  Remove-Item Env:NUCLEUS_NONINTERACTIVE\n"
        "  Initialize-PrekCase $repoWithConfig\n"
        "  Remove-Item -Path 'function:git' -Force\n"
        "  Set-Location $firstDir\n"
        "  Invoke-PrekHookInstallIfNeeded\n"
        "  Invoke-PrekHookInstallIfNeeded\n"
        "  Record-Count 'an absent git never probes' $script:gitCalls\n"
        "  Record-Count 'an absent git never installs' $script:prekCalls\n"
        "} finally {\n"
        "  Set-Location $originalLocation\n"
        "  if (Test-Path Function:\\prek) { Remove-Item -Path 'function:prek' -Force }\n"
        "  if (Test-Path Function:\\git) { Remove-Item -Path 'function:git' -Force }\n"
        "}\n"
        "$results | ConvertTo-Json -Compress\n"
    )


@pytest.fixture(scope="module")
def prek_counts(tmp_path_factory: pytest.TempPathFactory) -> Mapping[str, int]:
    """Run the PowerShell prompt-hook cases once and return their counts."""
    pwsh = require_tool("pwsh")
    scratch = tmp_path_factory.mktemp("prek-prompt")
    script_path = scratch / "cases.ps1"
    script_path.write_text(_build_case_script(scratch), encoding="utf-8")
    completed = capture(
        (pwsh, "-NoProfile", "-NonInteractive", "-File", str(script_path)),
        cwd=scratch,
    )
    output = completed.stdout + completed.stderr
    assert completed.returncode == 0, output
    assert "prek-stdout-marker" not in output
    assert "prek-warning-marker" not in output
    parsed: object = json.loads(completed.stdout)
    assert isinstance(parsed, Mapping), output
    typed = cast("Mapping[str, object]", parsed)
    assert all(isinstance(value, int) for value in typed.values()), output
    return cast("Mapping[str, int]", typed)


def test_same_directory_probes_git_once(prek_counts: Mapping[str, int]) -> None:
    """The directory memo prevents a second git probe in the same directory."""
    assert prek_counts["same directory twice probes git once"] == 1


def test_same_directory_installs_once(prek_counts: Mapping[str, int]) -> None:
    """Two prompts in one directory install hooks only once."""
    assert prek_counts["same directory twice installs once"] == 1


def test_second_directory_probes_git_again(prek_counts: Mapping[str, int]) -> None:
    """A new directory performs its own repository-membership probe."""
    assert prek_counts["a second directory probes git again"] == 2


def test_second_directory_does_not_reinstall(prek_counts: Mapping[str, int]) -> None:
    """The repository memo keeps installation to one run across directories."""
    assert prek_counts["a second directory does not reinstall"] == 1


def test_repository_without_prek_toml_probes_once(
    prek_counts: Mapping[str, int],
) -> None:
    """A missing ``prek.toml`` still memoises the directory probe."""
    assert prek_counts["a repository without prek.toml probes git once"] == 1


def test_repository_without_prek_toml_never_installs(
    prek_counts: Mapping[str, int],
) -> None:
    """A missing ``prek.toml`` opts the repository out of installation."""
    assert prek_counts["a repository without prek.toml never installs"] == 0


def test_absent_git_never_probes(prek_counts: Mapping[str, int]) -> None:
    """A missing git short-circuits before the repository probe."""
    assert prek_counts["an absent git never probes"] == 0


def test_absent_git_never_installs(prek_counts: Mapping[str, int]) -> None:
    """A missing git never invokes ``prek install``."""
    assert prek_counts["an absent git never installs"] == 0


def test_strict_mode_still_probes_git(prek_counts: Mapping[str, int]) -> None:
    """Strict non-interactive mode keeps the prek hook directory probe active."""
    assert prek_counts["strict mode still probes git"] == 1


def test_strict_mode_still_installs(prek_counts: Mapping[str, int]) -> None:
    """Strict non-interactive mode keeps the prek startup hook active."""
    assert prek_counts["strict mode still installs"] == 1
