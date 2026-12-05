#!/usr/bin/env pwsh
# Hands nucleus check to Python. Both hosts run the same pipeline; step 02's
# PSScriptAnalyzer pass is the one child that still needs pwsh. No POSIX shim
# beside this file: POSIX reaches the same command through ./src#check.
$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
# The interpreter receives this on sys.path, so it must be an absolute path;
# GetFullPath collapses the ".." segment the join leaves behind.
$src = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot "..\src"))

$python = $null
foreach ($candidate in @("python3.14", "python3.13", "python3.12", "python3", "python")) {
    # check-suppress:suppression_doc: probing candidate interpreters; a missing one is expected and the next candidate is tried
    $resolved = Get-Command $candidate -ErrorAction SilentlyContinue
    if (-not $resolved) { continue }
    # check-suppress:suppression_doc: probing the candidate's version; an old interpreter is expected and the next candidate is tried
    & $resolved.Source -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 14) else 1)" 2>$null
    if ($LASTEXITCODE -eq 0) { $python = $resolved.Source; break }
}

if (-not $python) {
    # check-suppress:suppression_doc: probing for uv; an absent uv is expected and handled by the explicit error below
    $uv = Get-Command uv -ErrorAction SilentlyContinue
    if ($uv) {
        & $uv.Source run --locked --project $root nucleus check @args
        exit $LASTEXITCODE
    }
    # WHY -ErrorAction Continue: $ErrorActionPreference = "Stop" makes the first
    # Write-Error terminating, which would drop the hint line. Both lines are
    # written, then the script exits 1.
    Write-Error "check: error: nucleus check needs Python 3.14 or newer, and uv is not available either." -ErrorAction Continue
    Write-Error "hint: install Python 3.14 or uv, then re-run this script." -ErrorAction Continue
    exit 1
}

$code = @'
import sys
sys.path.insert(0, sys.argv[1])
from nucleus import Invocation
from nucleus_check import main
raise SystemExit(main(Invocation("check", tuple(sys.argv[2:]), frozenset(), {})))
'@

& $python -c $code $src @args
exit $LASTEXITCODE
