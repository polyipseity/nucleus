# D4: list surfaces for nucleus CLI dynamic providers (Python entry points, parse/smoke checks).

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$repoRoot = Split-Path -Parent (Split-Path -Parent $scriptDir)
$prevNucleusRepoRoot = $env:NUCLEUS_REPO_ROOT
$env:NUCLEUS_REPO_ROOT = $repoRoot
$passed = 0
$failed = 0

function Assert-True([bool]$cond, [string]$name, [string]$detail = '') {
  if ($cond) {
    Write-Output "✓ $name"
    $script:passed++
  } else {
    if ($detail) { Write-Output "✗ ${name}: $detail" } else { Write-Output "✗ $name" }
    $script:failed++
  }
}

function Invoke-NucleusCommandWithoutRepoRoot {
  <#
  .SYNOPSIS
    Runs a nucleus command in a child with root and log-dir overrides removed.
  .DESCRIPTION
    The child proves the command resolves the checkout from its own location. A
    caller's exported variables cannot satisfy the test.
  .PARAMETER Arguments
    Arguments passed to the nucleus entry point, starting with the command word.
  .OUTPUTS
    ExitCode and combined output of the child process.
  #>
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)][string[]]$Arguments
  )

  $startInfo = [System.Diagnostics.ProcessStartInfo]::new()
  $uvApps = @(Get-Command uv -CommandType Application)
  if ($uvApps.Count -eq 0) {
    throw 'uv application not found on PATH'
  }
  $startInfo.FileName = $uvApps[0].Source
  $startInfo.UseShellExecute = $false
  $startInfo.RedirectStandardOutput = $true
  $startInfo.RedirectStandardError = $true
  foreach ($argument in @('run', '--locked', '--project', $repoRoot, 'nucleus') + $Arguments) {
    $startInfo.ArgumentList.Add($argument)
  }
  $null = $startInfo.Environment.Remove('NUCLEUS_REPO_ROOT')  # check-suppress:suppression_doc: Remove returns a bool; only the environment mutation matters
  $null = $startInfo.Environment.Remove('NUCLEUS_LOG_DIR')  # check-suppress:suppression_doc: Remove returns a bool; only the environment mutation matters
  $null = $startInfo.Environment.Remove('NUCLEUS_LOGS_BIN')  # check-suppress:suppression_doc: Remove returns a bool; only the environment mutation matters
  $startInfo.Environment['NUCLEUS_HOST'] = 'Windows'
  $startInfo.Environment['NO_COLOR'] = '1'

  $process = [System.Diagnostics.Process]::Start($startInfo)
  $stdout = $process.StandardOutput.ReadToEndAsync()
  $stderr = $process.StandardError.ReadToEndAsync()
  $process.WaitForExit()
  $combined = ($stdout.Result + "`n" + $stderr.Result).Trim()
  $exitCode = $process.ExitCode
  $process.Dispose()
  return [pscustomobject]@{ ExitCode = $exitCode; Output = $combined }
}

Write-Output "`n=== [1] config list --json ==="
# WHY a private HOME: config reads $HOME/.local/state/nucleus/config.json, and a
# developer's real file must not decide this suite's verdict.
$configHome = Join-Path ([System.IO.Path]::GetTempPath()) ("nucleus-config-list-" + [Guid]::NewGuid().ToString('n'))
New-Item -ItemType Directory -Path $configHome -Force > $null
$prevConfigHome = $env:HOME
$configJson = ''
try {
  $env:HOME = $configHome
  # WHY -join: the command prints the object then a blank line, so stringing the
  # child's lines back together is what ConvertFrom-Json needs.
  $configJson = (& uv run --locked --project $repoRoot nucleus config list --json 2>$null) -join "`n"
} finally {
  $env:HOME = $prevConfigHome
  # check-suppress:suppression_doc: cleanup of test-owned state must not fail the test when already gone
  Remove-Item -Recurse -Force $configHome -ErrorAction SilentlyContinue
}
$cfgOk = $false
$cfgDetail = ''
try {
  $obj = $configJson | ConvertFrom-Json -AsHashtable
  $cfgOk = $obj.ContainsKey('applyHistoryLimit') -and $obj.ContainsKey('camilladsp.enable')
} catch {
  $cfgDetail = "parse failed: $($_.Exception.Message)"
}
Assert-True -cond $cfgOk -name 'nucleus config list --json emits dotted-key object' -detail $cfgDetail

Write-Output "`n=== [2] check/test --list-steps ==="
# WHY every number: the Python pipeline is one table for both hosts, so Windows
# lists the flake evaluation too and skips it at run time as "requires: nix".
$checkSteps = @(& uv run --locked --project $repoRoot nucleus check --list-steps 2>$null)
$checkNumbers = @($checkSteps | ForEach-Object { ($_.ToString() -split ' ', 2)[0] } | Where-Object { $_ -ne '' })
Assert-True -cond (($checkNumbers -join ',') -eq '01,02,03,05,07,08,10,11,12,13,15') -name 'nucleus check --list-steps prints every check step number' -detail ($checkNumbers -join '|')

$testSteps = @(& uv run --locked --project $repoRoot nucleus test --list-steps 2>$null)
Assert-True -cond ($testSteps -contains 'nix-tests' -and $testSteps -contains 'script-and-framework-tests') -name 'nucleus test --list-steps prints the Python step IDs'

Write-Output "`n=== [3] logs --list-logs ==="
$tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("nucleus-logs-list-" + [Guid]::NewGuid().ToString('n'))
New-Item -ItemType Directory -Path $tmp -Force > $null
try {
  New-Item -ItemType File -Path (Join-Path $tmp 'alpha.log') -Force > $null
  New-Item -ItemType File -Path (Join-Path $tmp 'beta.log') -Force > $null
  New-Item -ItemType File -Path (Join-Path $tmp 'beta.log.1') -Force > $null
  $env:NUCLEUS_LOG_DIR = $tmp
  # WHY uv: nucleus logs is a Python command, so the project environment is what
  # makes the entry point dispatch it, as the POSIX twin suite does.
  $logs = @(& uv run --locked --project $repoRoot nucleus logs --list-logs --scope user 2>$null)
  $ok = ($logs.Count -eq 2 -and $logs[0] -eq 'alpha' -and $logs[1] -eq 'beta')
  Assert-True -cond $ok -name 'nucleus logs --list-logs lists live log base names' -detail ($logs -join '|')
} finally {
  # check-suppress:suppression_doc: cleanup of test-owned state must not fail the test when already gone
  Remove-Item Env:NUCLEUS_LOG_DIR -ErrorAction SilentlyContinue
  # check-suppress:suppression_doc: the temp dir is test-owned and may already be gone
  Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
}

Write-Output "`n=== [4] svc --list-services with metadata-only registry ==="
$fixtureRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("nucleus-svc-registry-" + [Guid]::NewGuid().ToString('n'))
New-Item -ItemType Directory -Path (Join-Path -Path $fixtureRoot -ChildPath 'src' -AdditionalChildPath 'modules') -Force > $null
# WHY the empty flake: the Python command validates that its repo root is a
# checkout, which the binding-only Windows twin never asked for.
New-Item -ItemType File -Path (Join-Path -Path $fixtureRoot -ChildPath 'src' -AdditionalChildPath 'flake.nix') -Force > $null
@{
  '$schema'  = './services.schema.json'
  '$logging' = @{ capture = 'all' }
} | ConvertTo-Json -Depth 4 | Set-Content -Path (Join-Path -Path $fixtureRoot -ChildPath 'src' -AdditionalChildPath 'modules', 'services.json') -Encoding utf8
$fixtureRc = -1
$fixtureText = ''
try {
  $env:NUCLEUS_REPO_ROOT = $fixtureRoot
  $fixtureOutput = @(& uv run --locked --project $repoRoot nucleus svc --list-services 2>&1)
  $fixtureRc = $LASTEXITCODE
  $fixtureText = (($fixtureOutput | ForEach-Object { "$_" }) -join "`n")
} finally {
  $env:NUCLEUS_REPO_ROOT = $repoRoot
  # check-suppress:suppression_doc: cleanup of test-owned state must not fail the test when already gone
  Remove-Item -Recurse -Force $fixtureRoot -ErrorAction SilentlyContinue
}
Assert-True -cond ($fixtureRc -eq 0 -and $fixtureText -notmatch 'null-valued expression') -name 'nucleus svc --list-services succeeds with metadata-only registry' -detail "rc=$fixtureRc out=$fixtureText"

Write-Output "`n=== [5] spec --list-* conformance (PowerShell) ==="
$specFile = Join-Path $repoRoot 'src/modules/completions/nucleus-cli-spec.json'
$specText = Get-Content $specFile -Raw
$foundFlags = @([regex]::Matches($specText, '--list-[a-z-]+') | ForEach-Object { $_.Value } | Sort-Object -Unique)
$expected = @('--list-endpoints','--list-logs','--list-replicas','--list-sections','--list-services','--list-steps')
$specOk = (($foundFlags -join ',') -eq ($expected -join ','))
Assert-True -cond $specOk -name 'spec --list-* inventory matches expected set' -detail ($foundFlags -join '|')

function Invoke-ListFlag([string]$label, [scriptblock]$cmd) {
  $out = @(& $cmd 2>&1)
  $rc = $LASTEXITCODE
  $textOut = (($out | ForEach-Object { "$_" }) -join "`n")
  $ok = ($rc -eq 0 -and $out.Count -gt 0)
  $detail = "rc=$rc out=$textOut"
  Assert-True -cond $ok -name "$label rc=0 and produces output" -detail $detail
}

$tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("nucleus-cli-conformance-" + [Guid]::NewGuid().ToString('n'))
New-Item -ItemType Directory -Path $tmp -Force > $null
New-Item -ItemType File -Path (Join-Path $tmp 'alpha.log') -Force > $null
New-Item -ItemType File -Path (Join-Path $tmp 'beta.log') -Force > $null
try {
  $env:NUCLEUS_LOG_DIR = $tmp
  Invoke-ListFlag 'nucleus check --list-steps' { & uv run --locked --project $repoRoot nucleus check --list-steps }
  # WHY the Python entry point: cloud has no PowerShell twin, so the surface it
  # shares with every other command is the packaged command. The id list and the
  # unknown-action rejection it used to assert are pinned by
  # tests/nucleus_cloud/test_cli.py.
  Invoke-ListFlag 'nucleus cloud --list-replicas' { & uv run --locked --project $repoRoot nucleus cloud --list-replicas }
  Invoke-ListFlag 'nucleus gc --list-logs' { & uv run --locked --project $repoRoot nucleus gc --list-logs }
  Invoke-ListFlag 'nucleus logs --list-logs' { & uv run --locked --project $repoRoot nucleus logs --list-logs }
  Invoke-ListFlag 'nucleus svc --list-services' { & uv run --locked --project $repoRoot nucleus svc --list-services }
  Invoke-ListFlag 'nucleus test --list-steps' { & uv run --locked --project $repoRoot nucleus test --list-steps }

  if (-not $IsWindows) {
    $hostName = if ((uname -s).Trim() -eq 'Darwin') { 'MacBook' } else { 'NixOS' }
    $svcJson = Get-Content (Join-Path $repoRoot 'src/modules/services.json') -Raw | ConvertFrom-Json -AsHashtable
    $svcWithEp = $null
    foreach ($svc in @(& uv run --locked --project $repoRoot nucleus svc --list-services 2>$null)) {
      $s = [string]$svc
      if ([string]::IsNullOrWhiteSpace($s) -or $s.Contains('\')) { continue }
      $entry = $svcJson[$s]
      if ($null -eq $entry) { continue }
      $h = $entry.hosts[$hostName]
      if ($null -eq $h -or $h.type -eq 'omitted') { continue }
      $net = if ($entry.ContainsKey('network')) { $entry['network'] } else { $null }
      if ($null -ne $net -and @($net).Count -gt 0) { $svcWithEp = $s; break }
    }
    if ($svcWithEp) {
      Invoke-ListFlag "nucleus svc endpoint $svcWithEp --list-endpoints" { & uv run --locked --project $repoRoot nucleus svc endpoint $svcWithEp --list-endpoints }
    } else {
      Assert-True -cond $false -name 'nucleus svc endpoint --list-endpoints has host service with network endpoints'
    }
  } else {
    Write-Output "- SKIP: nucleus svc endpoint --list-endpoints (covered by CI on Windows)"
  }
} finally {
  Remove-Item Env:NUCLEUS_LOG_DIR -ErrorAction SilentlyContinue
  Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
}

Write-Output "`n=== [5] update no-updater warning coverage ==="
# WHY: valid sections with no updater must warn rather than silently update nothing.
$shUpdateSource = Get-Content -LiteralPath (Join-Path $repoRoot 'src/nucleus_update/sections.py') -Raw
Assert-True -cond ($shUpdateSource -match '"nltk"' -and $shUpdateSource -match '"qmd"') -name 'update no-updater warning covers nltk and qmd' -detail 'MANUAL_SECTIONS'

Write-Output "`n=== [6] kebab flag binding (param-block scripts) ==="
# WHY the Python command: ai has no PowerShell twin, so the surface it shares
# with every other command is the packaged command.
$aiOut = & uv run --locked --project $repoRoot nucleus ai list --json --profile MacBook 2>&1
$aiRc = $LASTEXITCODE
$aiTxt = (($aiOut | ForEach-Object { "$_" }) -join "`n")
$aiHasParamErr = $aiTxt -match 'parameter cannot be found|A parameter cannot be found'
Assert-True -cond ($aiRc -eq 0 -and -not $aiHasParamErr) -name 'nucleus ai list --json --profile binds' -detail ("rc={0} out={1}" -f $aiRc, $aiTxt)
$kebabCases = @(
  @{ name='bootstrap.ps1 --no-replica-sync --help binds'; args=@('--no-replica-sync','--help') ; cmd='scripts/bootstrap.ps1' },
  @{ name='bootstrap.ps1 --no-apply --unknown-passthrough --help passes unknown flag through'; args=@('--no-apply','--unknown-passthrough','--help') ; cmd='scripts/bootstrap.ps1' }
)
foreach ($k in $kebabCases) {
  $out = & pwsh -NoProfile -File (Join-Path $repoRoot $k.cmd) @($k.args) 2>&1
  $rc = $LASTEXITCODE
  $txt = (($out | ForEach-Object { "$_" }) -join "`n")
  $hasParamErr = $txt -match 'parameter cannot be found|A parameter cannot be found'
  $detail = "rc={0}" -f $rc
  if ($rc -ne 0 -or $hasParamErr) {
    $tail = (($out | Select-Object -Last 5 | ForEach-Object { "$_" }) -join ' | ')
    $detail = "rc={0} out={1}" -f $rc, $tail
  }
  Assert-True -cond ($rc -eq 0 -and -not $hasParamErr) -name $k.name -detail $detail
}

# vm regression: --dry-run must reach the command rather than be rejected as an
# unknown flag.
$vmOut = & uv run --locked --project $repoRoot nucleus vm sync --dry-run 2>&1
$vmRc = $LASTEXITCODE
$vmTxt = (($vmOut | ForEach-Object { "$_" }) -join "`n")
$vmUnknown = $vmTxt -match "unknown flag '--dry-run'|unsupported argument '--dry-run'"
Assert-True -cond ($vmRc -eq 0 -and -not $vmUnknown) -name 'nucleus vm sync --dry-run accepts --dry-run' -detail ("rc={0} out={1}" -f $vmRc, $vmTxt)

Write-Output "`n=== [6a] log list without ambient NUCLEUS_REPO_ROOT (Python entry point) ==="
# WHY one case: gc.ps1 bound --list-logs as a switch that rode along with other
# parameters, and those rows only proved that binding. The Python command reads
# --list-logs as the leading action word, so what survives is the real claim: the
# entry point finds its own checkout with no ambient NUCLEUS_REPO_ROOT.
$rootlessCases = @(
  @{ name='nucleus gc --list-logs resolves its own repo root'; args=@('gc', '--list-logs') }
)
foreach ($case in $rootlessCases) {
  $result = Invoke-NucleusCommandWithoutRepoRoot -Arguments $case.args
  $detail = "rc=$($result.ExitCode) out=$($result.Output)"
  $ok = ($result.ExitCode -eq 0 -and $result.Output -notmatch 'cannot determine the nucleus repository root|NUCLEUS_REPO_ROOT not set')
  Assert-True -cond $ok -name $case.name -detail $detail
}

if ($null -eq $prevNucleusRepoRoot) { Remove-Item Env:NUCLEUS_REPO_ROOT -ErrorAction SilentlyContinue } else { $env:NUCLEUS_REPO_ROOT = $prevNucleusRepoRoot }
Write-Output "`n$passed passed, $failed failed"
if ($failed -gt 0) { exit 1 }
exit 0
