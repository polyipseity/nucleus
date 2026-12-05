# D4: list surfaces for nucleus CLI dynamic providers (Windows twins, parse/smoke checks).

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

function Invoke-LogCommandWithoutRepoRoot {
  <#
  .SYNOPSIS
    Runs a log-list command in a child with root and log-dir overrides removed.
  .DESCRIPTION
    The child proves the entry script and its log module resolve the repository
    from their own paths. A caller's exported variables cannot satisfy the test.
  .PARAMETER CommandPath
    Script under the repository root to invoke.
  .PARAMETER Arguments
    Arguments passed after the script path.
  .OUTPUTS
    ExitCode and combined output of the child process.
  #>
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)][string]$CommandPath,
    [Parameter(Mandatory)][string[]]$Arguments
  )

  $startInfo = [System.Diagnostics.ProcessStartInfo]::new()
  $pwshApps = @(Get-Command pwsh -CommandType Application)
  if ($pwshApps.Count -eq 0) {
    throw 'pwsh application not found on PATH'
  }
  $startInfo.FileName = $pwshApps[0].Source
  $startInfo.UseShellExecute = $false
  $startInfo.RedirectStandardOutput = $true
  $startInfo.RedirectStandardError = $true
  foreach ($argument in @('-NoProfile', '-NoLogo', '-NonInteractive', '-File', $CommandPath) + $Arguments) {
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
  $configJson = (& pwsh -NoProfile -File (Join-Path $repoRoot 'scripts/config.ps1') list --json 2>$null) -join "`n"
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
Assert-True -cond $cfgOk -name 'config.ps1 list --json emits dotted-key object' -detail $cfgDetail

Write-Output "`n=== [2] check/test --list-steps ==="
# WHY every number: the Python pipeline is one table for both hosts, so Windows
# lists the flake evaluation too and skips it at run time as "requires: nix".
$checkSteps = @(& pwsh -NoProfile -File (Join-Path $repoRoot 'scripts/check.ps1') --list-steps 2>$null)
$checkNumbers = @($checkSteps | ForEach-Object { ($_.ToString() -split ' ', 2)[0] } | Where-Object { $_ -ne '' })
Assert-True -cond (($checkNumbers -join ',') -eq '01,02,03,05,07,08,10,11,12,13,15') -name 'check.ps1 --list-steps prints every check step number' -detail ($checkNumbers -join '|')

$testSteps = @(& pwsh -NoProfile -File (Join-Path $repoRoot 'scripts/test.ps1') --list-steps 2>$null)
Assert-True -cond ($testSteps -contains 'nix-tests' -and $testSteps -contains 'script-and-framework-tests') -name 'test.ps1 --list-steps prints the Python step IDs'

Write-Output "`n=== [3] logs --list-logs ==="
$tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("nucleus-logs-list-" + [Guid]::NewGuid().ToString('n'))
New-Item -ItemType Directory -Path $tmp -Force > $null
try {
  New-Item -ItemType File -Path (Join-Path $tmp 'alpha.log') -Force > $null
  New-Item -ItemType File -Path (Join-Path $tmp 'beta.log') -Force > $null
  New-Item -ItemType File -Path (Join-Path $tmp 'beta.log.1') -Force > $null
  $env:NUCLEUS_LOG_DIR = $tmp
  $logs = @(& pwsh -NoProfile -File (Join-Path $repoRoot 'scripts/logs.ps1') -ListLogs -Scope user 2>$null)
  $ok = ($logs.Count -eq 2 -and $logs[0] -eq 'alpha' -and $logs[1] -eq 'beta')
  Assert-True -cond $ok -name 'logs.ps1 -ListLogs lists live log base names' -detail ($logs -join '|')
  $logsKebab = @(& pwsh -NoProfile -File (Join-Path $repoRoot 'scripts/logs.ps1') --list-logs -Scope user 2>$null)
  $okKebab = ($logsKebab.Count -eq 2 -and $logsKebab[0] -eq 'alpha' -and $logsKebab[1] -eq 'beta')
  Assert-True -cond $okKebab -name 'logs.ps1 --list-logs accepts kebab flag' -detail ($logsKebab -join '|')
} finally {
  # check-suppress:suppression_doc: cleanup of test-owned state must not fail the test when already gone
  Remove-Item Env:NUCLEUS_LOG_DIR -ErrorAction SilentlyContinue
  # check-suppress:suppression_doc: the temp dir is test-owned and may already be gone
  Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
}

Write-Output "`n=== [4] svc.ps1 POSIX delegation ==="
if (-not $IsWindows) {
  $svcPs1 = Join-Path $repoRoot 'scripts/svc.ps1'
  $svcSh = Join-Path $repoRoot 'scripts/svc.sh'
  $psSvc = @(& pwsh -NoProfile -File $svcPs1 --list-services 2>$null)
  $shSvc = @(& bash $svcSh --list-services 2>$null)
  $svcOk = ($psSvc.Count -gt 0 -and (($psSvc -join "`n") -eq ($shSvc -join "`n")))
  Assert-True -cond $svcOk -name 'svc.ps1 --list-services delegates to svc.sh on POSIX' -detail ("ps=" + ($psSvc -join '|') + " sh=" + ($shSvc -join '|'))
  # WHY: live list output carries PID/status fields that can change between the
  # two calls, so compare the delegation contract rather than racing processes.
  $svcSource = Get-Content -LiteralPath $svcPs1 -Raw
  $delegation = [regex]::Match($svcSource, '(?s)if \(-not \$IsWindows\)\s*\{(?<body>.*?)\r?\n\}')
  $body = if ($delegation.Success) { $delegation.Groups['body'].Value } else { '' }
  $forwardsAction = $body -match '\$forward\.Add\(\$Action\)'
  $invokesBash = $body -match '& bash \$svcSh @forward'
  $acceptsList = $svcSource -match "(?m)^\s*'list'\s*\{"
  Assert-True -cond ($delegation.Success -and $forwardsAction -and $invokesBash -and $acceptsList) -name 'svc.ps1 list delegates to svc.sh on POSIX' -detail ("block=$($delegation.Success) action=$forwardsAction bash=$invokesBash list=$acceptsList")
} else {
  Write-Output "- SKIP: svc.ps1 POSIX delegation (Windows host)"
}

Write-Output "`n=== [4a] svc.ps1 registry filter ==="
# WHY: Get-NucleusHostServiceEntries owns the registry filter now. Call that
# function so the fixtures exercise the same code svc.ps1 uses on Windows.
. (Join-Path $repoRoot 'src/platforms/Windows/modules/Enable-ManagedServiceSet.ps1')
# svc.ps1 owns the scope helper, but dot-sourcing a module into this suite does
# not import svc.ps1's script scope. Load only that function from its source so
# the fixture does not depend on a caller having defined it.
$svcTokens = $null
$svcErrors = $null
$svcAst = [System.Management.Automation.Language.Parser]::ParseFile(
  (Join-Path $repoRoot 'scripts/svc.ps1'), [ref]$svcTokens, [ref]$svcErrors)
if ($svcErrors.Count -gt 0) { throw "cannot parse scripts/svc.ps1: $($svcErrors[0].Message)" }
$scopeFunctions = @($svcAst.FindAll({
    param($node)
    $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
    $node.Name -eq 'Test-ServiceIsSystemScope'
  }, $true))
if ($scopeFunctions.Count -eq 0) { throw 'scripts/svc.ps1 no longer defines Test-ServiceIsSystemScope' }
. ([scriptblock]::Create($scopeFunctions[0].Extent.Text))
Assert-True -cond ($null -ne (Get-Command -Name 'Test-ServiceIsSystemScope' -ErrorAction SilentlyContinue)) -name 'svc.ps1 system-scope helper is loaded from its owning file'

$fixtureWithService = @{
  '$schema'  = './services.schema.json'
  '$logging' = @{ capture = 'all'; maxSize = 10000000 }
  'ollama'   = @{ displayName = 'Ollama'; description = 'Local model server'; hosts = @{ Windows = @{ type = 'windows-native'; service = 'ollama' } } }
}
$fixtureMetadataOnly = @{
  '$schema'  = './services.schema.json'
  '$logging' = @{ capture = 'all' }
}
$filtered = Get-NucleusHostServiceEntries -RegistryRaw $fixtureWithService -HostKey 'Windows'
$filteredKeys = @($filtered.Keys) -join '|'
Assert-True -cond ($filtered.Count -eq 1 -and $filtered.ContainsKey('ollama')) -name 'svc.ps1 registry filter skips entries without a hosts map' -detail "keys=$filteredKeys"

$emptyFiltered = Get-NucleusHostServiceEntries -RegistryRaw $fixtureMetadataOnly -HostKey 'Windows'
$emptyKeys = @($emptyFiltered.Keys) -join '|'
Assert-True -cond ($emptyFiltered.Count -eq 0) -name 'svc.ps1 registry filter accepts a metadata-only registry' -detail "keys=$emptyKeys"

Write-Output "`n=== [4b] svc.ps1 --list-services with metadata-only registry ==="
$fixtureRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("nucleus-svc-registry-" + [Guid]::NewGuid().ToString('n'))
New-Item -ItemType Directory -Path (Join-Path -Path $fixtureRoot -ChildPath 'src' -AdditionalChildPath 'modules') -Force > $null
@{
  '$schema'  = './services.schema.json'
  '$logging' = @{ capture = 'all' }
} | ConvertTo-Json -Depth 4 | Set-Content -Path (Join-Path -Path $fixtureRoot -ChildPath 'src' -AdditionalChildPath 'modules', 'services.json') -Encoding utf8
$moduleCopies = @(
  'src/platforms/Windows/modules/Invoke-LogManagement.ps1'
  'src/platforms/Windows/modules/Get-NucleusHostPlatform.ps1'
  'src/platforms/Windows/modules/Set-NucleusService.ps1'
  'src/platforms/Windows/modules/Enable-ManagedServiceSet.ps1'
  'src/platforms/Windows/modules/Get-NucleusServiceInstance.ps1'
  'src/platforms/Windows/modules/Supervisor-Schtask.ps1'
  'src/platforms/Windows/modules/ServiceHealth.ps1'
  'src/scripts/lib/ServiceLiveness.ps1'
)
Assert-True -cond ($moduleCopies -contains 'src/platforms/Windows/modules/Enable-ManagedServiceSet.ps1') -name 'svc fixture copies the managed-service module' -detail ($moduleCopies -join '|')
if ($IsWindows) {
  foreach ($relative in $moduleCopies) {
    $destination = Join-Path $fixtureRoot ($relative -replace '/', '\')
    New-Item -ItemType Directory -Path (Split-Path -Parent $destination) -Force > $null
    Copy-Item -Path (Join-Path $repoRoot $relative) -Destination $destination -Force
  }
}
$fixtureRc = -1
$fixtureText = ''
try {
  $env:NUCLEUS_REPO_ROOT = $fixtureRoot
  $fixtureOutput = @(& pwsh -NoProfile -File (Join-Path $repoRoot 'scripts/svc.ps1') --list-services 2>&1)
  $fixtureRc = $LASTEXITCODE
  $fixtureText = (($fixtureOutput | ForEach-Object { "$_" }) -join "`n")
} finally {
  $env:NUCLEUS_REPO_ROOT = $repoRoot
  # check-suppress:suppression_doc: cleanup of test-owned state must not fail the test when already gone
  Remove-Item -Recurse -Force $fixtureRoot -ErrorAction SilentlyContinue
}
Assert-True -cond ($fixtureRc -eq 0 -and $fixtureText -notmatch 'null-valued expression') -name 'svc.ps1 --list-services succeeds with metadata-only registry' -detail "rc=$fixtureRc out=$fixtureText"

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
  Invoke-ListFlag 'check.ps1 --list-steps' { & pwsh -NoProfile -File (Join-Path $repoRoot 'scripts/check.ps1') --list-steps }
  Invoke-ListFlag 'cloud.ps1 --list-replicas' { & pwsh -NoProfile -File (Join-Path $repoRoot 'scripts/cloud.ps1') --list-replicas }
  Invoke-ListFlag 'gc.ps1 --list-logs' { & pwsh -NoProfile -File (Join-Path $repoRoot 'scripts/gc.ps1') --list-logs }
  Invoke-ListFlag 'logs.ps1 --list-logs' { & pwsh -NoProfile -File (Join-Path $repoRoot 'scripts/logs.ps1') --list-logs }
  Invoke-ListFlag 'svc.ps1 --list-services' { & pwsh -NoProfile -File (Join-Path $repoRoot 'scripts/svc.ps1') --list-services }
  Invoke-ListFlag 'test.ps1 --list-steps' { & pwsh -NoProfile -File (Join-Path $repoRoot 'scripts/test.ps1') --list-steps }
  Invoke-ListFlag 'update.ps1 lockfile --list-sections' { & pwsh -NoProfile -File (Join-Path $repoRoot 'scripts/update.ps1') lockfile --list-sections }

  if (-not $IsWindows) {
    $hostName = if ((uname -s).Trim() -eq 'Darwin') { 'MacBook' } else { 'NixOS' }
    $svcJson = Get-Content (Join-Path $repoRoot 'src/modules/services.json') -Raw | ConvertFrom-Json -AsHashtable
    $svcWithEp = $null
    foreach ($svc in @(& bash (Join-Path $repoRoot 'scripts/svc.sh') --list-services 2>$null)) {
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
      Invoke-ListFlag "svc.ps1 endpoint $svcWithEp --list-endpoints" { & pwsh -NoProfile -File (Join-Path $repoRoot 'scripts/svc.ps1') endpoint $svcWithEp --list-endpoints }
    } else {
      Assert-True -cond $false -name 'svc.ps1 endpoint --list-endpoints has host service with network endpoints'
    }
  } else {
    Write-Output "- SKIP: svc.ps1 endpoint --list-endpoints (covered by CI on Windows)"
  }
} finally {
  Remove-Item Env:NUCLEUS_LOG_DIR -ErrorAction SilentlyContinue
  Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
}

Write-Output "`n=== [5a] update section CSV parity (POSIX vs Windows) ==="
# WHY: --list-sections is generated from one literal CSV in the Python source and
# one in the Windows twin. Compare the declarations themselves so drift is
# caught without depending on live output.
$shUpdateSource = Get-Content -LiteralPath (Join-Path $repoRoot 'src/nucleus_update/sections.py') -Raw
$ps1UpdateSource = Get-Content -LiteralPath (Join-Path $repoRoot 'scripts/update.ps1') -Raw
$shLiteral = [regex]::Match($shUpdateSource, 'VALID_SECTIONS_CSV = \((?<body>[\s\S]*?)\n\)').Groups['body'].Value
$shSectionCsv = (@([regex]::Matches($shLiteral, '"([^"]*)"') | ForEach-Object { $_.Groups[1].Value }) -join '')
$ps1SectionCsv = [regex]::Match($ps1UpdateSource, 'validSectionsCsv = ''(?<csv>[^'']+)''').Groups['csv'].Value
$csvParity = ($shSectionCsv.Length -gt 0 -and $shSectionCsv -ceq $ps1SectionCsv)
Assert-True -cond $csvParity -name 'update.sh and update.ps1 declare the same section CSV' -detail "sh=$shSectionCsv ps1=$ps1SectionCsv"

Write-Output "`n=== [5b] update no-updater warning coverage (POSIX vs Windows) ==="
# WHY: valid sections with no updater must warn rather than silently update nothing.
$ps1NoUpdaterCsv = [regex]::Match($ps1UpdateSource, 'if \("(?<csv>,[^"]+)" -match').Groups['csv'].Value
Assert-True -cond ($shUpdateSource -match '"nltk"' -and $shUpdateSource -match '"qmd"') -name 'update.sh no-updater warning covers nltk and qmd' -detail 'MANUAL_SECTIONS'
Assert-True -cond ($ps1NoUpdaterCsv -match ',nltk,' -and $ps1NoUpdaterCsv -match ',qmd,') -name 'update.ps1 no-updater warning covers nltk and qmd' -detail "list=$ps1NoUpdaterCsv"

Write-Output "`n=== [6] kebab flag binding (param-block scripts) ==="
$kebabCases = @(
  @{ name='ai.ps1 list --json --profile binds'; args=@('list','--json','--profile','MacBook'); cmd='scripts/ai.ps1' },
  @{ name='bootstrap.ps1 --no-replica-sync --help binds'; args=@('--no-replica-sync','--help') ; cmd='scripts/bootstrap.ps1' },
  @{ name='bootstrap.ps1 --no-apply --unknown-passthrough --help passes unknown flag through'; args=@('--no-apply','--unknown-passthrough','--help') ; cmd='scripts/bootstrap.ps1' },
  @{ name='cloud.ps1 --dry-run --list-replicas binds'; args=@('--dry-run','--list-replicas') ; cmd='scripts/cloud.ps1' },
  @{ name='gc.ps1 --dry-run --list-logs binds'; args=@('--dry-run','--list-logs') ; cmd='scripts/gc.ps1' },
  @{ name='gc.ps1 --log-max-size 1000000 --dry-run --list-logs binds'; args=@('--log-max-size','1000000','--dry-run','--list-logs') ; cmd='scripts/gc.ps1' },
  @{ name='logs.ps1 --list-logs binds'; args=@('--list-logs') ; cmd='scripts/logs.ps1' }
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

# svc regression: --lines must bind as a parameter, not cause a binding error.
$svcOut = & pwsh -NoProfile -File (Join-Path $repoRoot 'scripts/svc.ps1') list --lines 5 2>&1
$svcRc = $LASTEXITCODE
$svcTxt = (($svcOut | ForEach-Object { "$_" }) -join "`n")
$svcBindErr = $svcTxt -match 'parameter cannot be found|A parameter cannot be found'
Assert-True -cond (-not $svcBindErr) -name 'svc.ps1 list --lines 5 binds --lines' -detail ("rc={0}" -f $svcRc)

$vmOut = & pwsh -NoProfile -File (Join-Path $repoRoot 'scripts/vm.ps1') sync --dry-run 2>&1
$vmTxt = (($vmOut | ForEach-Object { "$_" }) -join "`n")
$vmBindErr = $vmTxt -match "unknown flag '--dry-run'|parameter cannot be found|A parameter cannot be found"
Assert-True -cond (-not $vmBindErr) -name 'vm.ps1 sync --dry-run is not rejected as unknown normalizer flag' -detail ("rc={0} out={1}" -f $LASTEXITCODE, $vmTxt)

Write-Output "`n=== [6a] log list without ambient NUCLEUS_REPO_ROOT ==="
$rootlessCases = @(
  @{ name='gc.ps1 --list-logs resolves its own repo root'; path='scripts/gc.ps1'; args=@('--list-logs') },
  @{ name='gc.ps1 --dry-run --list-logs resolves its own repo root'; path='scripts/gc.ps1'; args=@('--dry-run', '--list-logs') },
  @{ name='gc.ps1 --log-max-size 1000000 --dry-run --list-logs resolves its own repo root'; path='scripts/gc.ps1'; args=@('--log-max-size', '1000000', '--dry-run', '--list-logs') },
  @{ name='logs.ps1 --list-logs resolves its own repo root'; path='scripts/logs.ps1'; args=@('--list-logs') }
)
foreach ($case in $rootlessCases) {
  $result = Invoke-LogCommandWithoutRepoRoot -CommandPath (Join-Path $repoRoot $case.path) -Arguments $case.args
  $detail = "rc=$($result.ExitCode) out=$($result.Output)"
  $ok = ($result.ExitCode -eq 0 -and $result.Output -notmatch 'cannot resolve nucleus repository root|NUCLEUS_REPO_ROOT not set')
  Assert-True -cond $ok -name $case.name -detail $detail
}

if ($null -eq $prevNucleusRepoRoot) { Remove-Item Env:NUCLEUS_REPO_ROOT -ErrorAction SilentlyContinue } else { $env:NUCLEUS_REPO_ROOT = $prevNucleusRepoRoot }
Write-Output "`n$passed passed, $failed failed"
if ($failed -gt 0) { exit 1 }
exit 0
