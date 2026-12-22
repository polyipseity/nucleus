#!/usr/bin/env pwsh
# Hands nucleus bootstrap to Python. Kept because the machine this runs on has
# no Nix and may have no packaged nucleus command yet.

# WHY: bootstrap.sh refuses a bash below its floor before installing anything,
# so this PowerShell entry point checks the shell floor the same way.
. (Join-Path $PSScriptRoot '..\src\nucleus_utils\shell\pwsh-guard.ps1')
Assert-NucleusPowerShell -Minimum '7.0'

$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$src = Join-Path $PSScriptRoot "..\src"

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
        & $uv.Source run --locked --project $root nucleus bootstrap @args
        exit $LASTEXITCODE
    }
    Write-Error "bootstrap: error: nucleus bootstrap needs Python 3.14 or newer, and uv is not available either."
    Write-Error "hint: install Python 3.14 or uv, then re-run this script."
    exit 1
}

$code = @'
import sys
sys.path.insert(0, sys.argv[1])
from nucleus import Invocation
from nucleus_bootstrap import main
raise SystemExit(main(Invocation("bootstrap", tuple(sys.argv[2:]), frozenset(), {})))
'@

& $python -c $code $src @args
exit $LASTEXITCODE
