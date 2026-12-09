#Requires -Version 7.4
# WHY: the ai command is one Python module, so the manifest it declares is the
# only copy of that path. The divergence the old twin comparison caught was
# exactly a second entry point that named its own manifest.
#
# The real command is also run against a read-only action, so a module that stops
# answering fails here rather than silently owning a second implementation again.
# Windows twin of ai-manifest-parity-tests.sh.

[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$script:PassCount = 0
$script:FailCount = 0

$repoRoot = (Resolve-Path -Path (Join-Path -Path $PSScriptRoot -ChildPath '../..')).Path
$aiPy = Join-Path -Path $repoRoot -ChildPath 'src/nucleus_ai/context.py'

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

$output = (& uv run --locked --project $repoRoot nucleus ai list --json 2>&1) -join "`n"
$parsed = $null
try {
  $parsed = $output | ConvertFrom-Json -AsHashtable
} catch {
  $parsed = $null
}
if ($null -ne $parsed -and $parsed.ContainsKey('profiles')) {
  Assert-Pass 'nucleus ai list --json answers through the nucleus_ai module'
} else {
  Assert-Fail 'nucleus ai list --json answers through the nucleus_ai module' "output: $output"
}

Write-Output ''
Write-Output ("{0} passed, {1} failed" -f $script:PassCount, $script:FailCount)
if ($script:FailCount -gt 0) { exit 1 }
exit 0
