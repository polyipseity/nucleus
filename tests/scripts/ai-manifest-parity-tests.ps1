#Requires -Version 7.4
# WHY: the ai command is one Python module now, and both entry points hand over
# to it, so the drift this suite guards has moved. The module's declared model
# manifest must still resolve and be tracked, and scripts/ai.ps1 must carry no
# second copy of that path: the divergence the old twin comparison caught was
# exactly a Windows script that named its own manifest.
#
# The Windows entry point is also run against a read-only action, so a shim that
# stops reaching the module fails here rather than silently owning a second
# implementation again.
# Windows twin of ai-manifest-parity-tests.sh.

[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$script:PassCount = 0
$script:FailCount = 0

$repoRoot = (Resolve-Path -Path (Join-Path -Path $PSScriptRoot -ChildPath '../..')).Path
$aiPy = Join-Path -Path $repoRoot -ChildPath 'src/nucleus_ai/context.py'
$aiPs1 = Join-Path -Path $repoRoot -ChildPath 'scripts/ai.ps1'

$git = Get-Command -Name git -ErrorAction SilentlyContinue  # check-suppress:suppression_doc: git may be absent; explicit throw below
if (-not $git) {
  throw 'git is required to run ai-manifest-parity-tests.ps1 (the tracked-file assertion runs git ls-files)'
}

function Assert-Pass {
  param([string]$Name)
  Write-Output "PASS $Name"
  $script:PassCount++
}

function Assert-Fail {
  param([string]$Name, [string]$Reason)
  Write-Output "FAIL $Name : $Reason"
  $script:FailCount++
}

# The manifest paths the module declares, forward slashes as written. An empty
# result means the assignment shape changed and nothing is being guarded.
function Get-AiPythonManifestList {
  $text = Get-Content -LiteralPath $aiPy -Raw
  $found = [regex]::Matches($text, '(?m)^MODELS_MANIFEST = "([^"]+)"')
  return @($found | ForEach-Object { $_.Groups[1].Value })
}

$manifestList = @(Get-AiPythonManifestList)
if ($manifestList.Count -eq 0) {
  Assert-Fail 'nucleus_ai declares a manifest path' 'no MODELS_MANIFEST = "..." assignment'
} else {
  foreach ($manifestPath in $manifestList) {
    $absolute = Join-Path -Path $repoRoot -ChildPath $manifestPath
    if (Test-Path -LiteralPath $absolute -PathType Leaf) {
      Assert-Pass "nucleus_ai manifest path resolves ($manifestPath)"
    } else {
      Assert-Fail 'nucleus_ai manifest path resolves' "no such file: $manifestPath"
    }
    & $git.Source -C $repoRoot ls-files --error-unmatch -- $manifestPath > $null 2>&1
    if ($LASTEXITCODE -eq 0) {
      Assert-Pass "ai manifest path is tracked ($manifestPath)"
    } else {
      Assert-Fail 'ai manifest path is tracked' "untracked: $manifestPath"
    }
  }
}

$ps1Text = (Get-Content -LiteralPath $aiPs1 -Raw) -replace "`r`n", "`n"
$declared = @([regex]::Matches($ps1Text, '(?m)^[ \t]*\$ModelsJson[ \t]*=[ \t]*Join-Path'))
if ($declared.Count -eq 0) {
  Assert-Pass 'ai.ps1 declares no manifest path of its own'
} else {
  Assert-Fail 'ai.ps1 declares no manifest path of its own' 'the shim carries a $ModelsJson assignment; delete it and let the module resolve the manifest'
}

$handsOver = $ps1Text.Contains('Invoke-NucleusPythonHandover') -and
  $ps1Text.Contains('-Module') -and
  $ps1Text.Contains("'nucleus_ai'")
if ($handsOver) {
  Assert-Pass 'ai.ps1 hands over to the nucleus_ai module'
} else {
  Assert-Fail 'ai.ps1 hands over to the nucleus_ai module' 'no Invoke-NucleusPythonHandover -Module nucleus_ai call'
}

$output = (& pwsh -NoLogo -NoProfile -NonInteractive -File $aiPs1 list --json 2>&1) -join "`n"
$parsed = $null
try {
  $parsed = $output | ConvertFrom-Json -AsHashtable
} catch {
  $parsed = $null
}
if ($null -ne $parsed -and $parsed.ContainsKey('profiles')) {
  Assert-Pass 'ai.ps1 list --json answers through the nucleus_ai module'
} else {
  Assert-Fail 'ai.ps1 list --json answers through the nucleus_ai module' "output: $output"
}

Write-Output ''
Write-Output ("{0} passed, {1} failed" -f $script:PassCount, $script:FailCount)
if ($script:FailCount -gt 0) { exit 1 }
exit 0
