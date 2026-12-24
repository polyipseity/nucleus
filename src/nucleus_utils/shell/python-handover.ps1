#Requires -Version 7.0
# python-handover.ps1 - hand a nucleus command from a live checkout to Python.
#
# Dot-source from the managed PowerShell profile (profile.ps1.in),
# scripts/bootstrap.ps1, and generated Windows task and service wrappers. Each
# caller keeps only its host-specific entry details; every argument reaches the
# Python command unchanged, so there is one implementation on every host.

function Find-NucleusPythonInterpreter {
  <#
  .SYNOPSIS
    Return the first Python 3.14 or newer on PATH, or $null when none qualifies.
  .DESCRIPTION
    Candidates are probed newest first, because a checkout's requirements are
    pinned to 3.14 and an older interpreter has no fallback: it is skipped and
    the next candidate is tried. The version probe runs in the candidate itself,
    so a shim that answers to the name but is not a working interpreter is
    rejected the same way an old one is.
  .OUTPUTS
    The resolved interpreter path, or $null.
  #>
  [CmdletBinding()]
  param()

  foreach ($candidate in @("python3.14", "python3", "python")) {
    # check-suppress:suppression_doc: probing candidate interpreters; a missing one is expected and the next candidate is tried
    $resolved = Get-Command $candidate -CommandType Application -ErrorAction SilentlyContinue |
      Select-Object -First 1
    if (-not $resolved) { continue }
    # check-suppress:suppression_doc: probing the candidate's version; an old interpreter is expected and the next candidate is tried
    & $resolved.Source -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 14) else 1)" 2>$null
    if ($LASTEXITCODE -eq 0) { return $resolved.Source }
  }
  return $null
}

function Invoke-NucleusPythonHandover {
  <#
  .SYNOPSIS
    Run one nucleus command from the checkout's own package, then exit.
  .DESCRIPTION
    With an interpreter on PATH this runs the checkout's `src` directory through
    one `-c` driver: it puts `src` on sys.path, imports the command module, and
    calls its `main` with the caller's arguments verbatim. Without one it falls
    back to `uv run --locked --project <root> nucleus ...`, which builds the
    pinned environment instead of borrowing an installed one. The store module
    receives the caller's arguments directly because its first argument is the
    subcommand; every other module receives `$Command` before them. With neither
    it reports both requirements and exits 1; nothing is swallowed.
  .PARAMETER Command
    The command word for a direct module, or the `nucleus` binary name for the
    store module.
  .PARAMETER Module
    The Python module that owns the command, such as `nucleus_cloud`.
  .PARAMETER RepoRoot
    The checkout root. Its `src` directory becomes sys.path[0].
  .PARAMETER Arguments
    Every argument the caller passed, forwarded unchanged.
  .PARAMETER NoExit
    Return the exit code in $LASTEXITCODE instead of ending the process.
  .EXAMPLE
    Invoke-NucleusPythonHandover -Command 'config' -Module 'nucleus_config' -RepoRoot $root -Arguments $args
  .EXAMPLE
    Invoke-NucleusPythonHandover -Command 'gc' -Module 'nucleus_gc' -RepoRoot $root -Arguments $args -NoExit
  #>
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)]
    [string]$Command,

    [Parameter(Mandatory)]
    [string]$Module,

    [Parameter(Mandatory)]
    [string]$RepoRoot,

    [Parameter(Mandatory)]
    [AllowEmptyCollection()]
    [string[]]$Arguments,

    [Switch]$NoExit
  )

  $store = $Module -eq 'nucleus.store'
  $label = if ($store) { 'nucleus' } else { "nucleus $Command" }
  $python = Find-NucleusPythonInterpreter
  if ($null -ne $python) {
    $code = @(
      'import sys'
      'sys.path.insert(0, sys.argv[1])'
      'from nucleus import Invocation'
      "from $Module import main"
      "raise SystemExit(main(Invocation(`"$Command`", tuple(sys.argv[2:]), frozenset(), {})))"
    ) -join "`n"
    & $python -c $code (Join-Path $RepoRoot 'src') @Arguments
    if ($NoExit) { return }
    exit $LASTEXITCODE
  }

  # check-suppress:suppression_doc: probing for uv; an absent uv is expected and handled by the explicit error below
  $uv = Get-Command uv -CommandType Application -ErrorAction SilentlyContinue |
    Select-Object -First 1
  if ($uv) {
    if ($store) {
      & $uv.Source run --locked --project $RepoRoot nucleus @Arguments
    } else {
      & $uv.Source run --locked --project $RepoRoot nucleus $Command @Arguments
    }
    if ($NoExit) { return }
    exit $LASTEXITCODE
  }

  # WHY -ErrorAction Continue: the caller sets $ErrorActionPreference = "Stop", which
  # would make the first Write-Error terminating and drop the hint line.
  Write-Error "${label}: error: needs Python 3.14 or newer, and uv is not available either." -ErrorAction Continue
  Write-Error "hint: install Python 3.14 or uv, then re-run this script." -ErrorAction Continue
  if ($NoExit) {
    # WHY the explicit code: no child ran, so $LASTEXITCODE still holds whatever
    # the previous native call left, and the caller's shell would report that.
    $global:LASTEXITCODE = 1
    return
  }
  exit 1
}
