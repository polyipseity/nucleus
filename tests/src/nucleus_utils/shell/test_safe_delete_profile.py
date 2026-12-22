"""Unit tests for Invoke-SafeDelete in ``src/nucleus_utils/shell/profile.ps1.in``.

Focus: argument shaping. On POSIX the function delegates to safe-rm; on Windows
it falls back to ``$script:OriginalRemoveItem`` for non-filesystem targets.
"""

import json
from pathlib import Path

import pytest

from tests.scripts_support import REPO_ROOT, capture, require_tool

"""Public API of this test module (empty)."""
__all__ = ()

"""The shared PowerShell profile template holding Invoke-SafeDelete."""
_PROFILE = REPO_ROOT / "src/nucleus_utils/shell/profile.ps1.in"

"""The PowerShell probe harness with placeholders for the template and missing paths."""
_HARNESS = r"""
$ErrorActionPreference = 'Stop'
$profilePath = __PROFILE__
$tokens = $null
$errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($profilePath, [ref]$tokens, [ref]$errors)
if ($errors.Count -gt 0) {
  throw ($errors | ForEach-Object Message | Join-String -Separator '; ')
}
$fn = $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Invoke-SafeDelete' }, $true) | Select-Object -First 1
if (-not $fn) { throw 'Invoke-SafeDelete not found in profile.ps1.in' }
. ([scriptblock]::Create($fn.Extent.Text))

$script:SafeRmCalls = @()
$safeRmStub = {
  [CmdletBinding()]
  param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [object[]]$CapturedArgs
  )
  $script:SafeRmCalls += , @($CapturedArgs)
}
Set-Item -Path 'function:global:safe-rm' -Value $safeRmStub

$script:OriginalRemoveItemCalls = @()
function Get-OriginalRemoveItemStub {
  return {
    [CmdletBinding()]
    param(
      [Parameter(ValueFromPipeline = $true, ValueFromPipelineByPropertyName = $true)]
      [string[]]$Path,
      [Parameter(ValueFromPipelineByPropertyName = $true)]
      [string[]]$LiteralPath,
      [Switch]$Recurse,
      [Switch]$Force,
      [string]$Filter,
      [string[]]$Include,
      [string[]]$Exclude,
      [Switch]$WhatIf,
      [Switch]$Confirm
    )
    process {
      $script:OriginalRemoveItemCalls += , [pscustomobject]@{
        Path        = @($Path)
        LiteralPath = @($LiteralPath)
        Recurse     = [bool]$Recurse
        Force       = [bool]$Force
        Filter      = $Filter
        Include     = @($Include)
        Exclude     = @($Exclude)
        WhatIf      = [bool]$WhatIf
        Confirm     = [bool]$Confirm
      }
    }
  }
}

function Invoke-SafeDeleteProbe {
  param([Parameter(Mandatory)][scriptblock]$Expression)
  $script:SafeRmCalls = @()
  $script:OriginalRemoveItemCalls = @()
  $script:OriginalRemoveItem = $null
  if ($IsWindows) {
    $script:OriginalRemoveItem = Get-OriginalRemoveItemStub
  }
  try {
    & $Expression
  }
  finally {
    $script:OriginalRemoveItem = $null
  }
  if ($IsWindows) {
    return [pscustomobject]@{
      Backend = 'windows-fallback'
      Calls   = @($script:OriginalRemoveItemCalls)
    }
  }
  return [pscustomobject]@{
    Backend = 'posix-safe-rm'
    Calls   = @($script:SafeRmCalls)
  }
}

$results = [ordered]@{}
$results['single-path-not-char-splatted'] = Invoke-SafeDeleteProbe -Expression { Invoke-SafeDelete __MISSING_AB__ }
$results['multiple-paths-preserved'] = Invoke-SafeDeleteProbe -Expression { Invoke-SafeDelete -Path @(__MISSING_AB__, __MISSING_CD__) }
$results['literalpath-single-path'] = Invoke-SafeDeleteProbe -Expression { Invoke-SafeDelete -LiteralPath __MISSING_AB__ }
$results['recurse-force-still-bind'] = Invoke-SafeDeleteProbe -Expression { Invoke-SafeDelete -Recurse -Force __MISSING_AB__ }
$results | ConvertTo-Json -Depth 10 -Compress
"""


def _ps_quote(text: str) -> str:
    """Return ``text`` as a single-quoted PowerShell string literal."""
    return "'" + text.replace("'", "''") + "'"


def _as_list(value: object, label: str) -> list[object]:
    """Return ``value`` as a list or fail with the field name."""
    assert isinstance(value, list), f"{label}: expected a JSON array, got {value!r}"
    return list(value)


def _string_list(value: object, label: str) -> list[str]:
    """Return non-null strings from a PowerShell string array field."""
    items = _as_list(value, label)
    result: list[str] = []
    for item in items:
        if item is None:
            continue
        assert isinstance(item, str), f"{label}: expected a string, got {item!r}"
        result.append(item)
    return result


@pytest.fixture(scope="module")
def profile_probes(
    tmp_path_factory: pytest.TempPathFactory,
) -> tuple[dict[str, dict[str, object]], Path]:
    """Run the real profile's Invoke-SafeDelete harness once and return its output."""
    pwsh = require_tool("pwsh")
    root = tmp_path_factory.mktemp("safe-delete-profile")
    missing_ab = root / "missing-ab"
    missing_cd = root / "missing-cd"
    script = (
        _HARNESS.replace("__PROFILE__", _ps_quote(str(_PROFILE)))
        .replace("__MISSING_AB__", _ps_quote(str(missing_ab)))
        .replace("__MISSING_CD__", _ps_quote(str(missing_cd)))
    )
    harness = root / "probe.ps1"
    harness.write_text(script, encoding="utf-8")
    completed = capture(
        (pwsh, "-NoLogo", "-NoProfile", "-NonInteractive", "-File", str(harness)),
        cwd=root,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    parsed = json.loads(completed.stdout.strip())
    assert isinstance(parsed, dict), f"probe output is not an object: {parsed!r}"
    probes: dict[str, dict[str, object]] = {}
    for name, value in parsed.items():
        assert isinstance(name, str) and isinstance(value, dict), (
            f"unexpected probe entry: {name!r}: {value!r}"
        )
        probes[name] = value
    return probes, root


def _assert_posix_call(name: str, calls: list[object], expected: list[str]) -> None:
    """Assert one safe-rm invocation carried exactly the expected arguments."""
    assert len(calls) == 1, f"{name}: expected 1 safe-rm call, got {len(calls)}"
    actual = _string_list(calls[0], f"{name} safe-rm args")
    assert actual == expected, (
        f"expected [{', '.join(expected)}], got [{', '.join(actual)}]"
    )


def _assert_windows_call(
    name: str,
    calls: list[object],
    expected_path: list[str],
    expected_literal: list[str],
    expected_recurse: bool,
    expected_force: bool,
) -> None:
    """Assert one OriginalRemoveItem invocation carried the expected parameter shape."""
    assert len(calls) == 1, (
        f"{name}: expected 1 OriginalRemoveItem call, got {len(calls)}"
    )
    call = calls[0]
    assert isinstance(call, dict), f"{name}: unexpected call shape {call!r}"
    actual_path = _string_list(call.get("Path"), f"{name} Path")
    actual_literal = _string_list(call.get("LiteralPath"), f"{name} LiteralPath")
    assert actual_path == expected_path, (
        f"expected Path [{', '.join(expected_path)}], got [{', '.join(actual_path)}]"
    )
    assert actual_literal == expected_literal, (
        f"expected LiteralPath [{', '.join(expected_literal)}], "
        f"got [{', '.join(actual_literal)}]"
    )
    assert call.get("Recurse") is expected_recurse, (
        f"expected Recurse={expected_recurse}, got {call.get('Recurse')}"
    )
    assert call.get("Force") is expected_force, (
        f"expected Force={expected_force}, got {call.get('Force')}"
    )


@pytest.mark.parametrize(
    ("case", "path_leaves", "literal_leaves", "recurse", "force"),
    (
        ("single-path-not-char-splatted", ("missing-ab",), (), False, False),
        ("multiple-paths-preserved", ("missing-ab", "missing-cd"), (), False, False),
        ("literalpath-single-path", (), ("missing-ab",), False, False),
        ("recurse-force-still-bind", ("missing-ab",), (), True, True),
    ),
)
def test_invoke_safe_delete_argument_shaping(
    profile_probes: tuple[dict[str, dict[str, object]], Path],
    case: str,
    path_leaves: tuple[str, ...],
    literal_leaves: tuple[str, ...],
    recurse: bool,
    force: bool,
) -> None:
    """Each invocation shape reaches the host backend's call unchanged."""
    probes, root = profile_probes
    probe = probes[case]
    calls = _as_list(probe.get("Calls"), f"{case} Calls")
    expected_path = [str(root / leaf) for leaf in path_leaves]
    expected_literal = [str(root / leaf) for leaf in literal_leaves]
    if probe.get("Backend") == "posix-safe-rm":
        expected = expected_literal if literal_leaves else expected_path
        _assert_posix_call(case, calls, expected)
        return
    assert probe.get("Backend") == "windows-fallback", (
        f"{case}: unexpected backend {probe.get('Backend')!r}"
    )
    _assert_windows_call(case, calls, expected_path, expected_literal, recurse, force)
