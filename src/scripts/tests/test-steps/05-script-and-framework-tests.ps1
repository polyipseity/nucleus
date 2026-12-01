Register-Step -Id "script-and-framework-tests" -Name "Script and framework tests" -Action {
  param([Parameter(Mandatory)][PSObject]$Context)

  $RepoRoot = $Context.RepoRoot

  # WHY: step 4 provisions CI sops material at file top level and exports
  # NUCLEUS_MACHINE_AGE_KEY_FILE and NUCLEUS_SOPS_NIX_FILE in the parent process;
  # step-runner sources step files in the parent so step 5 inherits them and
  # breaks the step-runner-unit-tests.ps1 "prerequisite posix root" assertion,
  # which expects the documented root when no override is in effect.
  Remove-Item Env:NUCLEUS_MACHINE_AGE_KEY_FILE -ErrorAction SilentlyContinue  # check-suppress:suppression_doc: env var may be absent; removing a missing env var is benign
  Remove-Item Env:NUCLEUS_SOPS_NIX_FILE -ErrorAction SilentlyContinue  # check-suppress:suppression_doc: env var may be absent; removing a missing env var is benign

  $exitCode = 0
  $testDir = Join-Path -Path $RepoRoot -ChildPath 'tests' -AdditionalChildPath 'scripts'

  $priorityNames = @('step-runner-unit-tests', 'test-lib-unit-tests', 'deny-list-tests')
  $excludeNames = @('nix-test-eval-tests')

  $allTests = @(Get-ChildItem -Path $testDir -Recurse -Filter '*-tests.ps1' -File |
    Sort-Object -Property FullName)

  $ordered = [System.Collections.Generic.List[string]]::new()
  $seen = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)

  foreach ($priority in $priorityNames) {
    $match = $allTests | Where-Object { $_.BaseName -eq $priority } | Select-Object -First 1
    if ($match) {
      $ordered.Add($match.FullName)
      $null = $seen.Add($match.FullName)  # check-suppress:suppression_doc: HashSet.Add returns bool; seen-membership is the only effect needed.
    }
  }

  foreach ($testFile in $allTests) {
    if ($excludeNames -contains $testFile.BaseName) { continue }
    if ($seen.Contains($testFile.FullName)) { continue }
    $ordered.Add($testFile.FullName)
  }

  $prioritySet = [System.Collections.Generic.HashSet[string]]::new(
    [System.StringComparer]::OrdinalIgnoreCase)
  foreach ($priority in $priorityNames) {
    $null = $prioritySet.Add($priority)  # check-suppress:suppression_doc: HashSet.Add returns bool; dedupe is the only effect needed.
  }

  $priorityScripts = [System.Collections.Generic.List[string]]::new()
  $parallelScripts = [System.Collections.Generic.List[string]]::new()

  foreach ($testScript in $ordered) {
    $base = [System.IO.Path]::GetFileNameWithoutExtension($testScript)
    if ($prioritySet.Contains($base)) {
      $priorityScripts.Add($testScript)
    } else {
      $parallelScripts.Add($testScript)
    }
  }

  Write-Message '--- discovered script tests ---'

  $timings = [System.Collections.Generic.List[pscustomobject]]::new()

  foreach ($testScript in $priorityScripts) {
    Write-Message "running $([System.IO.Path]::GetFileName($testScript))"
    # A fresh runspace carries $null in $LASTEXITCODE, and a script that ends
    # without an explicit exit leaves the previous value in place; reset it so
    # only this script's own outcome is measured.
    $startMs = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
    $LASTEXITCODE = 0
    $scriptThrew = $false
    try {
      & $testScript
    } catch {
      $scriptThrew = $true
      Write-ErrorMessage $_
    }
    $endMs = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
    $null = $timings.Add([pscustomobject]@{
        ElapsedMs = $endMs - $startMs
        Name      = [System.IO.Path]::GetFileName($testScript)
      })  # check-suppress:suppression_doc: List.Add returns bool; the timing entry is the only effect needed
    if ($scriptThrew -or $LASTEXITCODE -ne 0) { $exitCode = 1 }
  }

  if ($parallelScripts.Count -gt 0) {
    $currentPwsh = [Environment]::ProcessPath
    $captureDir = Join-Path -Path ([System.IO.Path]::GetTempPath()) -ChildPath ([System.Guid]::NewGuid().ToString())
    New-Item -ItemType Directory -Path $captureDir -Force > $null
    $throttle = if ($env:PARALLEL_JOBS) { [int]$env:PARALLEL_JOBS } else { [System.Environment]::ProcessorCount }

    foreach ($testScript in $parallelScripts) {
      Write-Message "running $([System.IO.Path]::GetFileName($testScript))"
    }

    $parallelScripts | ForEach-Object -Parallel {
      $script = $_
      $captureDir = $using:captureDir
      $base = [System.IO.Path]::GetFileName($script)
      $captureFile = Join-Path -Path $captureDir -ChildPath "$base.out"
      # Same reset as the priority loop, plus a catch: a throw terminates the
      # runspace iteration before the exit code is observable, which used to
      # drop the suite silently instead of reporting it as failed.
      $startMs = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
      $LASTEXITCODE = 0
      $scriptThrew = $false
      $pwshExe = $using:currentPwsh
      try {
        & $pwshExe -NoLogo -NoProfile -NonInteractive -File $script *> $captureFile
        $childExit = $LASTEXITCODE
      } catch {
        $scriptThrew = $true
        Add-Content -Path $captureFile -Value $_.Exception.Message
        $childExit = 1
      }
      $endMs = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
      if ($scriptThrew -or $childExit -ne 0) {
        $reason = if ($scriptThrew) { 'threw' } else { "exit $childExit" }
        Set-Content -Path (Join-Path -Path $captureDir -ChildPath "$base.failed") -Value $reason
      }
      # Written after the failure marker so a write error cannot cost a failed
      # suite its report; the timing table itself never drives the exit code.
      Set-Content -Path (Join-Path -Path $captureDir -ChildPath "$base.ms") -Value "$startMs $endMs"
    } -ThrottleLimit $throttle

    foreach ($testScript in $parallelScripts) {
      $base = [System.IO.Path]::GetFileName($testScript)
      $captureFile = Join-Path -Path $captureDir -ChildPath "$base.out"
      if (Test-Path -LiteralPath $captureFile) {
        Get-Content -LiteralPath $captureFile
      }
      $msFile = Join-Path -Path $captureDir -ChildPath "$base.ms"
      if (Test-Path -LiteralPath $msFile) {
        $msPair = (Get-Content -LiteralPath $msFile -Raw) -split '\s+'
        $null = $timings.Add([pscustomobject]@{
            ElapsedMs = [long]$msPair[1] - [long]$msPair[0]
            Name      = $base
          })  # check-suppress:suppression_doc: List.Add returns bool; the timing entry is the only effect needed
      }
    }

    # Informational only: the table never feeds the exit code or the failure list.
    if ($timings.Count -gt 0) {
      Write-Message 'suite wall times (slowest first):'
      foreach ($timing in ($timings | Sort-Object -Property ElapsedMs -Descending)) {
        Write-Output ([string]::Format([System.Globalization.CultureInfo]::InvariantCulture, '{0,6:F1} s  {1}', ($timing.ElapsedMs / 1000), $timing.Name))
      }
    }

    # check-suppress:suppression_doc: capture dir may hold no .failed markers; empty result is the expected pass.
    $failed = @(Get-ChildItem -Path $captureDir -Filter '*.failed' -File -ErrorAction SilentlyContinue)
    if ($failed.Count -gt 0) {
      Write-ErrorMessage 'FAILED script tests:'
      foreach ($marker in $failed) {
        $failedBase = $marker.Name -replace '\.failed$',''
        $reason = (Get-Content -LiteralPath $marker.FullName -Raw -ErrorAction SilentlyContinue)
        if ($null -eq $reason) { $reason = '' }
        $reason = $reason.Trim()
        foreach ($testScript in $parallelScripts) {
          if ([System.IO.Path]::GetFileName($testScript) -eq $failedBase) {
            if ($reason) {
              Write-ErrorMessage "$testScript ($reason)"
            } else {
              Write-ErrorMessage $testScript
            }
            $captureFile = Join-Path -Path $captureDir -ChildPath "$failedBase.out"
            if (Test-Path -LiteralPath $captureFile) {
              Get-Content -LiteralPath $captureFile -Tail 20 -ErrorAction SilentlyContinue | ForEach-Object {
                Write-ErrorMessage "  | $_"
              }
            }
          }
        }
      }
      $exitCode = 1
    }

    Remove-Item -LiteralPath $captureDir -Recurse -Force
  }

  return ($exitCode -eq 0)
}
