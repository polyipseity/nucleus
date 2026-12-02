Register-Step -Id "windows-pester" -Name "Windows Pester tests" -Platform windows -TimeoutSeconds 1800 -Action {
  param([Parameter(Mandatory)][PSObject]$Context)

  # These suites cover Windows-only behavior. -Platform windows keeps the step off
  # other hosts, where $PSScriptRoot-relative loading breaks in a step runspace.
  $RepoRoot = $Context.RepoRoot

  $windowsTestRoots = @(
    (Join-Path $RepoRoot 'tests\platforms\Windows')
    (Join-Path $RepoRoot 'tests\hosts\Windows')
  )
  $testFiles = @(
    foreach ($root in $windowsTestRoots) {
      if (Test-Path $root) {
        Get-ChildItem -Path $root -Recurse -File |
          Where-Object { $_.Name -like '*.Tests.ps1' -or $_.Name -like '*.tests.ps1' } |
          ForEach-Object { $_.FullName }
      }
    }
  )

  if ($testFiles.Count -eq 0) {
    Write-Message '0 Pester test files found: nothing to run.'
    return $true
  }

  $SuiteTimeoutSeconds = 600

  # WHY each suite gets its own child pwsh: Pester blocks inherit strict mode from
  # their caller, so the suites would run stricter here than anywhere else, and
  # process state (env vars, imported modules, globals) must not carry between
  # suites. That coupling already leaked a fixture repo root into a concurrent
  # suite and masked CI failures. Each child also gets NUCLEUS_REPO_ROOT the way
  # the bash harness provides REPO_ROOT.
  $runnerPath = Join-Path -Path ([System.IO.Path]::GetTempPath()) -ChildPath "nucleus-pester-runner-$([System.Guid]::NewGuid().ToString('N')).ps1"
  $runnerSource = @'
param(
  [Parameter(Mandatory)][string]$SuitePath,
  [Parameter(Mandatory)][int]$TimeoutSeconds
)

# WHY a nested runspace: a suite that stalls inside Pester cannot be interrupted
# from the parent thread. Stop() ends the pipeline, and this runner still names
# the file and prints the time it spent before the bound fired.
$worker = [powershell]::Create()
$null = $worker.AddScript({
  param([string]$SuitePath)
  Import-Module Pester -MinimumVersion 5.0
  Invoke-Pester -Path $SuitePath -PassThru -Output None
}).AddArgument($SuitePath)

$watch = [System.Diagnostics.Stopwatch]::StartNew()
$pending = $worker.BeginInvoke()
if (-not $pending.AsyncWaitHandle.WaitOne($TimeoutSeconds * 1000)) {
  $null = $worker.Stop()  # check-suppress:suppression_doc: Stop() is a best-effort end to a stalled pipeline; the timeout result is authoritative
  $watch.Stop()
  Write-Output "nucleus-pester timeout: $SuitePath exceeded ${TimeoutSeconds}s"
  Write-Output "nucleus-pester timing: $SuitePath $($watch.ElapsedMilliseconds)ms"
  exit 1
}
$result = $worker.EndInvoke($pending) | Select-Object -Last 1
$watch.Stop()
Write-Output "nucleus-pester timing: $SuitePath $($watch.ElapsedMilliseconds)ms"
$worker.Dispose()

Write-Output "nucleus-pester result total=$($result.TotalCount) failed=$($result.FailedCount) skipped=$($result.SkippedCount)"
foreach ($failed in $result.Failed) {
  $name = @('ExpandedPath', 'ExpandedName', 'Name') |
    ForEach-Object { $failed.PSObject.Properties[$_].Value } |
    Where-Object { $_ } | Select-Object -First 1
  $record = $failed.PSObject.Properties['ErrorRecord']
  $message = if ($record -and $record.Value) { $record.Value.Exception.Message } else { 'no error record' }
  Write-Output "nucleus-pester failed: $name : $message"
}

foreach ($block in $result.FailedBlocks) {
  if ($block.ErrorRecord) {
    Write-Output "nucleus-pester blockfailed: $($block.Path -join '.') : $($block.ErrorRecord[-1].Exception.Message)"
  }
}

if ($result.FailedCount -gt 0) { exit 1 }
exit 0
'@

  Set-Content -Path $runnerPath -Value $runnerSource -Encoding utf8

  # WHY a parameterized scriptblock instead of a function: Start-ThreadJob runs
  # this body in a fresh runspace that does not inherit the step scope, so every
  # value it needs arrives as an argument. The body itself is unchanged.
  $invokePesterSuite = {
    param(
      [Parameter(Mandatory)][string]$SuitePath,
      [Parameter(Mandatory)][string]$PwshPath,
      [Parameter(Mandatory)][string]$RepoRootValue,
      [Parameter(Mandatory)][string]$RunnerPath,
      [Parameter(Mandatory)][int]$SuiteTimeoutSeconds
    )

    $psi = [System.Diagnostics.ProcessStartInfo]::new()
    $psi.FileName = $PwshPath
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.Environment['NUCLEUS_REPO_ROOT'] = $RepoRootValue
    foreach ($argument in @('-NoLogo', '-NoProfile', '-NonInteractive', '-File', $RunnerPath, $SuitePath, '-TimeoutSeconds', "$SuiteTimeoutSeconds")) {
      $psi.ArgumentList.Add($argument)
    }

    $process = [System.Diagnostics.Process]::Start($psi)
    # WHY: the pipes have bounded buffers, so the child would deadlock on a full
    # stdout pipe while stderr drains.
    $stdout = $process.StandardOutput.ReadToEndAsync()
    $stderr = $process.StandardError.ReadToEndAsync()
    $timedOut = -not $process.WaitForExit(($SuiteTimeoutSeconds + 120) * 1000)
    if ($timedOut) {
      try { $process.Kill($true) } catch { $null = $_ } # check-suppress:suppression_doc: Kill is best-effort after the child already exceeded the bound
      $null = $process.WaitForExit(10000) # check-suppress:suppression_doc: post-kill wait is best-effort; exit state is already a timeout
    }

    $result = $null
    $timing = $null
    $failures = [System.Collections.Generic.List[string]]::new()
    $noise = [System.Collections.Generic.List[string]]::new()
    if ($timedOut) {
      $failures.Add("suite exceeded $($SuiteTimeoutSeconds + 120)s outer bound and was killed")
    }
    foreach ($line in ($stdout.Result -split "`r?`n")) {
      if ($line -match '^nucleus-pester result total=(\d+) failed=(\d+) skipped=(\d+)$') {
        $result = [pscustomobject]@{ Total = [int]$Matches[1]; Failed = [int]$Matches[2]; Skipped = [int]$Matches[3] }
      } elseif ($line -match '^nucleus-pester timing: (.*) (\d+)ms$') {
        $timing = [pscustomobject]@{ Suite = $Matches[1]; Milliseconds = [long]$Matches[2] }
      } elseif ($line -match '^nucleus-pester failed: (.*)$') {
        $failures.Add($Matches[1])
      } elseif ($line.Trim()) {
        $noise.Add($line)
      }
    }

    return [pscustomobject]@{
      ExitCode = $process.ExitCode
      Result   = $result
      Timing   = $timing
      Failures = $failures
      Noise    = $noise
      Errors   = $stderr.Result
    }
  }

  # An unlisted skip fails the step. Per-suite rather than one repo-wide total, so a
  # skip cannot move between suites to keep the count stable.
  #
  # WHY this Sync-AgentsSkillManifest.Tests.ps1 entry is legitimate: the suite
  # resolves the managed skill symlink by its Windows target, which is meaningless on
  # a POSIX filesystem, so the case is platform-conditional rather than missing.
  #
  # WHY this logs.Tests.ps1 entry is legitimate: the unwritable-log case makes a file
  # read-only with a mode bit, which only POSIX enforces, and a Windows host would
  # need an ACL deny the suite does not set.
  $expectedSkips = @{
    'Sync-AgentsSkillManifest.Tests.ps1' = if ($IsWindows) { 0 } else { 1 }
    'logs.Tests.ps1'                     = if ($IsWindows) { 1 } else { 0 }
  }

  $suiteJobs = @()
  try {
    $childPwsh = Join-Path -Path $PSHOME -ChildPath 'pwsh'
    if ($IsWindows) { $childPwsh = Join-Path -Path $PSHOME -ChildPath 'pwsh.exe' }

    $totalTests = 0
    $totalFailed = 0
    $totalSkipped = 0
    $failedSuites = [System.Collections.Generic.List[string]]::new()

    # WHY throttled jobs: each suite already runs in its own child pwsh, so the
    # parent only has to fan out and wait. One job per suite, bounded at one child
    # per processor, is what keeps the fan-out from starting 46 processes at once.
    # WHY incremental collection instead of one pipeline assignment: on a throw
    # mid-fan-out the old assignment left $suiteJobs empty, so the finally's
    # Remove-Job cleaned nothing and the started jobs leaked with their child
    # pwsh processes.
    $suiteJobs = [System.Collections.Generic.List[object]]::new()
    foreach ($testFile in $testFiles) {
      try {
        $suiteJobs.Add((Start-ThreadJob -ScriptBlock $invokePesterSuite -ArgumentList $testFile, $childPwsh, $RepoRoot, $runnerPath, $SuiteTimeoutSeconds -ThrottleLimit ([Environment]::ProcessorCount)))
      } catch {
        $suiteJobs | Stop-Job
        $suiteJobs | Remove-Job -Force
        throw
      }
    }

    # Collection is serial and indexed in the original $testFiles order, so a suite
    # finishing early cannot move a line or the counts relative to a serial run.
    foreach ($index in 0..($testFiles.Count - 1)) {
      $testFile = $testFiles[$index]
      $suiteName = [System.IO.Path]::GetFileName($testFile)
      $outcome = $suiteJobs[$index] | Wait-Job | Receive-Job
      if (-not $outcome) {
        Write-ErrorMessage "Pester: $suiteName reported no result (job $($suiteJobs[$index].State))."
        $failedSuites.Add($suiteName)
        continue
      }

      # Report each suite on arrival. A later suite can still stall, so the
      # completed work must not wait for the final summary to become visible.
      $resultLine = if ($outcome.Result) {
        "total=$($outcome.Result.Total) failed=$($outcome.Result.Failed) skipped=$($outcome.Result.Skipped)"
      } else {
        'no result'
      }
      Write-Message ("Pester: {0} {1} (exit {2})." -f $suiteName, $resultLine, $outcome.ExitCode)

      foreach ($line in $outcome.Noise) { Write-Message $line }
      if ($outcome.Errors.Trim()) { Write-ErrorMessage $outcome.Errors.Trim() }
      if ($outcome.Timing) {
        Write-Message ("Pester: {0} took {1} ms" -f $suiteName, $outcome.Timing.Milliseconds)
      }

      if (-not $outcome.Result) {
        # A suite that reported no result did not run.
        Write-ErrorMessage "Pester: $suiteName reported no result (exit $($outcome.ExitCode))."
        $failedSuites.Add($suiteName)
        continue
      }
      if ($outcome.Result.Total -eq 0) {
        Write-ErrorMessage "Pester: $suiteName reported 0 tests; a suite cannot vanish silently."
        $failedSuites.Add($suiteName)
      }

      $totalTests += $outcome.Result.Total
      $expected = if ($expectedSkips.ContainsKey($suiteName)) { $expectedSkips[$suiteName] } else { 0 }
      $totalSkipped += $outcome.Result.Skipped
      if ($outcome.Result.Skipped -ne $expected) {
        $failedSuites.Add($suiteName)
        Write-ErrorMessage "Pester: $suiteName skipped $($outcome.Result.Skipped) tests, expected $expected. Declare a legitimate skip in '`$expectedSkips' with a reason, or remove the -Skip."
      } elseif ($outcome.Result.Skipped -gt 0) {
        Write-Message "Pester: $suiteName skipped $($outcome.Result.Skipped) declared test(s)."
      }
      if ($outcome.Result.Failed -gt 0) {
        $totalFailed += $outcome.Result.Failed
        $failedSuites.Add($suiteName)
        Write-ErrorMessage "Pester: $($outcome.Result.Failed) of $($outcome.Result.Total) tests failed in $suiteName."
        foreach ($failure in $outcome.Failures) { Write-ErrorMessage "  $failure" }
      }
    }

    if ($failedSuites.Count -gt 0) {
      Write-ErrorMessage "Pester: $totalFailed of $totalTests tests failed in $($failedSuites.Count) of $($testFiles.Count) suites."
      return $false
    }
    Write-Message "Pester: all $totalTests tests passed in $($testFiles.Count) suites ($totalSkipped declared skip(s))."
    return $true
  } finally {
    if ($suiteJobs.Count -gt 0) {
      # WHY: Remove-Job -Force waits for in-flight children instead of killing them (recorded probes: 10 ms vs 7503 ms vs over 45 s).
      Remove-Job -Job $suiteJobs -Force -ErrorAction SilentlyContinue  # check-suppress:suppression_doc: cleanup also runs when the step fails early and must not replace the step verdict
    }
    Remove-Item -LiteralPath $runnerPath -Force -ErrorAction SilentlyContinue  # check-suppress:suppression_doc: the temp runner is removed on every path; a leftover file after a transient lock must not replace the step's real verdict.
  }
}
