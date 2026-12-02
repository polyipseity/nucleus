#Requires -Version 7.4
# Unit tests for step-runner.ps1 functions in isolation (PowerShell).
# Covers registration arity and token validation, the applicability matrix, and
# --only-steps.

[CmdletBinding()]
param()

$script:passCount = 0
$script:failCount = 0
$repoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$stepRunner = Join-Path $repoRoot 'src\scripts\lib\step-runner.ps1'

function Assert-Pass {
    param([string]$Name)
    Write-Output "✓ $Name"
    $script:passCount++
}

function Assert-Fail {
    param([string]$Name, [string]$Reason)
    Write-Output "FAIL $Name : $Reason"
    $script:failCount++
}

function Invoke-ChildPwsh {
    param(
        [Parameter(Mandatory)][string]$PwshPath,
        [Parameter(Mandatory)][string[]]$Arguments
    )
    $psi = [System.Diagnostics.ProcessStartInfo]::new()
    $psi.FileName = $PwshPath
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    foreach ($argument in $Arguments) { $psi.ArgumentList.Add($argument) }
    # WHY: CI exports NUCLEUS_STEP_OUTPUT_DIR job-wide, and these fixture runs
    # write step-1.* etc. under fixture-controlled names, which would overwrite
    # the real artifact snapshot. A nested runner never owns the parent's
    # artifact directory.
    $null = $psi.Environment.Remove('NUCLEUS_STEP_OUTPUT_DIR') # check-suppress:suppression_doc: Remove returns bool, discarded
    $process = [System.Diagnostics.Process]::Start($psi)
    # WHY both reads are started before WaitForExit: bounded pipe buffers deadlock
    # a child that fills stderr while the parent drains stdout.
    $stdout = $process.StandardOutput.ReadToEndAsync()
    $stderr = $process.StandardError.ReadToEndAsync()
    $process.WaitForExit()
    return [pscustomobject]@{
        Out = ($stdout.Result + $stderr.Result)
        Code = $process.ExitCode
    }
}

# ---- Spec A: Step ID registration (-Id form) ----

function Test-RegisterStep-WithId {
    Initialize-StepState
    . $stepRunner

    Register-Step -Id "code-formatting" -Number 1 -Name "Code formatting" -Action { $true }

    if ($script:StepIds -and $script:StepIds[0] -eq "code-formatting" -and $script:StepNumbers[0] -eq 1) {
        Assert-Pass "Register-Step -Id stores id, number, name correctly"
    } else {
        $ids = if ($script:StepIds) { $script:StepIds[0] } else { "null" }
        Assert-Fail "Register-Step -Id" "Expected id='code-formatting' number=1, got id=$ids number=$($script:StepNumbers[0])"
    }
}

function Test-RegisterStep-MultipleWithId {
    Initialize-StepState
    . $stepRunner

    Register-Step -Id "one" -Number 1 -Name "One" -Action { $true }
    Register-Step -Id "two" -Number 2 -Name "Two" -Action { $true }
    Register-Step -Id "three" -Number 3 -Name "Three" -Action { $true }

    if ($script:StepIds.Count -eq 3 -and $script:StepIds[0] -eq "one" -and $script:StepIds[2] -eq "three") {
        Assert-Pass "Register-Step accumulates multiple steps with IDs"
    } else {
        Assert-Fail "Register-Step multiple IDs" "Expected 3 IDs, got $($script:StepIds.Count)"
    }
}

function Test-RegisterStep-DeclaredToken {
    Initialize-StepState
    . $stepRunner

    Register-Step -Id "declared" -Number 1 -Name "Declared" -Platform posix -Mode full -Requires deployed-host -Action { $true }

    if ($script:StepPlatforms[0] -eq "posix" -and $script:StepModes[0] -eq "full" -and $script:StepRequires[0] -eq "deployed-host") {
        Assert-Pass "Register-Step stores the declared platform, mode and requires tokens"
    } else {
        Assert-Fail "Register-Step declared tokens" "got platform='$($script:StepPlatforms[0])' mode='$($script:StepModes[0])' requires='$($script:StepRequires[0])'"
    }
}

function Test-RegisterStep-UndeclaredDefault {
    Initialize-StepState
    . $stepRunner

    Register-Step -Id "plain" -Number 1 -Name "Plain" -Action { $true }

    if ($script:StepPlatforms[0] -eq "any" -and $script:StepModes[0] -eq "any" -and $script:StepRequires[0] -eq "none") {
        Assert-Pass "Register-Step defaults to any/any/none"
    } else {
        Assert-Fail "Register-Step defaults" "got platform='$($script:StepPlatforms[0])' mode='$($script:StepModes[0])' requires='$($script:StepRequires[0])'"
    }
}

function Test-RegisterStep-DeclaredTimeout {
    Initialize-StepState
    . $stepRunner

    Register-Step -Id "long-step" -Number 1 -Name "Long step" -TimeoutSeconds 1800 -Action { $true }

    if ($script:StepTimeouts.Count -eq 1 -and $script:StepTimeouts[0] -eq 1800) {
        Assert-Pass "Register-Step -TimeoutSeconds stores the declared bound on its index"
    } else {
        Assert-Fail "Register-Step declared timeout" "expected [1800], got [$($script:StepTimeouts -join ',')]"
    }
}

function Test-RegisterStep-DefaultTimeout {
    Initialize-StepState
    . $stepRunner

    Register-Step -Id "plain-step" -Number 1 -Name "Plain step" -Action { $true }

    if ($script:StepTimeouts.Count -eq 1 -and $script:StepTimeouts[0] -eq 0) {
        Assert-Pass "Register-Step without -TimeoutSeconds stores 0 (inherit pipeline default)"
    } else {
        Assert-Fail "Register-Step default timeout" "expected [0], got [$($script:StepTimeouts -join ',')]"
    }
}

function Test-RegisterStep-UnknownToken {
    $cases = @(
        @{ Name = 'platform'; Arguments = @{ Platform = 'darwin' }; Message = "unknown platform token 'darwin' (expected posix|windows|any)" },
        @{ Name = 'mode'; Arguments = @{ Mode = 'partial' }; Message = "unknown mode token 'partial' (expected any|full|scoped)" },
        @{ Name = 'requires'; Arguments = @{ Requires = 'gpu' }; Message = "unknown requires token 'gpu' (expected none|nix|network|sops-machine-key|deployed-host)" }
    )
    foreach ($case in $cases) {
        Initialize-StepState
        $threw = $false
        $message = ''
        try {
            . $stepRunner
            $parameters = $case.Arguments + @{ Id = 'bad'; Number = 1; Name = 'Bad'; Action = { $true } }
            Register-Step @parameters
        } catch {
            $threw = $true
            $message = $_.Exception.Message
        }
        if ($threw -and $message.Contains($case.Message)) {
            Assert-Pass "Register-Step rejects an unknown $($case.Name) token"
        } else {
            Assert-Fail "Register-Step unknown $($case.Name)" "threw=$threw message='$message'"
        }
    }
}

function Test-RegisterStep-IdWithDigitError {
    Initialize-StepState
    $exitCode = 0
    try {
        . $stepRunner
        Register-Step -Id "test-1-bad" -Number 1 -Name "Bad" -Action { $true }
    } catch {
        $exitCode = 1
    }
    if ($exitCode -eq 1) {
        Assert-Pass "Register-Step with digit in ID errors (Spec A)"
    } else {
        Assert-Fail "Register-Step digit ID" "Expected error for ID containing digit"
    }
}

function Test-RegisterStep-EmptyIdError {
    Initialize-StepState
    $exitCode = 0
    try {
        . $stepRunner
        Register-Step -Id "" -Number 1 -Name "Empty" -Action { $true }
    } catch {
        $exitCode = 1
    }
    if ($exitCode -eq 1) {
        Assert-Pass "Register-Step with empty ID errors (Spec A)"
    } else {
        Assert-Fail "Register-Step empty ID" "Expected error for empty ID"
    }
}

function Test-RegisterStep-DuplicateIdError {
    Initialize-StepState
    $exitCode = 0
    try {
        . $stepRunner
        Register-Step -Id "dup" -Number 1 -Name "First" -Action { $true }
        Register-Step -Id "dup" -Number 2 -Name "Second" -Action { $true }
    } catch {
        $exitCode = 1
    }
    if ($exitCode -eq 1) {
        Assert-Pass "Register-Step duplicate ID errors (Spec A)"
    } else {
        Assert-Fail "Register-Step dup ID" "Expected error for duplicate ID"
    }
}

function Test-RegisterStep-DuplicateNumberError {
    Initialize-StepState
    $exitCode = 0
    try {
        . $stepRunner
        Register-Step -Id "first" -Number 1 -Name "First" -Action { $true }
        Register-Step -Id "second" -Number 1 -Name "Second" -Action { $true }
    } catch {
        $exitCode = 1
    }
    if ($exitCode -eq 1) {
        Assert-Pass "Register-Step duplicate number errors (Spec A)"
    } else {
        Assert-Fail "Register-Step dup num" "Expected error for duplicate number"
    }
}

# ---- Spec A: Step number derivation from NN- filename prefix ----

function Test-RegisterStep-DeriveNumberFromFilename {
    Initialize-StepState
    $tmpDir = Join-Path ([System.IO.Path]::GetTempPath()) ("step-runner-test-" + [System.IO.Path]::GetRandomFileName())
    try {
        $null = New-Item -ItemType Directory -Path $tmpDir  # check-suppress:suppression_doc: New-Item returns DirectoryInfo, discarded
        $fakeStep = Join-Path $tmpDir '05-fake.ps1'
        Set-Content -Path $fakeStep -Encoding utf8 -Value @(
            ". '$stepRunner'"
            "Register-Step -Id 'fake' -Name 'Fake' -Action { Write-Output (Get-StepNumber) }"
        )
        . $fakeStep

        if ($script:StepNumbers.Count -eq 1 -and $script:StepNumbers[0] -eq 5) {
            Assert-Pass "Register-Step derives step number from NN- filename prefix"
        } else {
            $num = if ($script:StepNumbers.Count -eq 1) { $script:StepNumbers[0] } else { "none" }
            Assert-Fail "Register-Step derive number" "Expected number 5, got $num"
        }

        $output = & $script:StepActions[0]
        if ($output -eq 5) {
            Assert-Pass "Get-StepNumber returns the step number inside a step action"
        } else {
            Assert-Fail "Get-StepNumber" "Expected output 5, got '$output'"
        }
    } finally {
        if ($tmpDir -and (Test-Path $tmpDir)) {
            # check-suppress:suppression_doc: best-effort temp-dir cleanup; dir may already be gone.
            Remove-Item -Path $tmpDir -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}

function Test-RegisterStep-DeriveNumberThrowsWithoutPrefix {
    Initialize-StepState
    $tmpDir = Join-Path ([System.IO.Path]::GetTempPath()) ("step-runner-test-" + [System.IO.Path]::GetRandomFileName())
    $exitCode = 0
    try {
        $null = New-Item -ItemType Directory -Path $tmpDir  # check-suppress:suppression_doc: New-Item returns DirectoryInfo, discarded
        $plainStep = Join-Path $tmpDir 'plain.ps1'
        Set-Content -Path $plainStep -Encoding utf8 -Value @(
            ". '$stepRunner'"
            "Register-Step -Id 'fake' -Name 'Fake' -Action { Write-Output (Get-StepNumber) }"
        )
        . $plainStep
    } catch {
        $exitCode = 1
    } finally {
        if ($tmpDir -and (Test-Path $tmpDir)) {
            # check-suppress:suppression_doc: best-effort temp-dir cleanup; dir may already be gone.
            Remove-Item -Path $tmpDir -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
    if ($exitCode -eq 1 -and $script:StepNumbers.Count -eq 0) {
        Assert-Pass "Register-Step without NN- prefix errors and registers no step"
    } else {
        Assert-Fail "Register-Step derive error" "Expected error and 0 steps registered, got $($script:StepNumbers.Count) steps"
    }
}

# ---- Spec B: Applicability matrix (Get-StepRunState) ----

function Test-RunState-Platform {
    Initialize-StepState
    . $stepRunner

    # Exactly one platform applies to this host; the other names its token and value.
    $offHost = if ($IsWindows) { 'posix' } else { 'windows' }
    $offHostState = Get-StepRunState -Id 'x' -Platform $offHost -Mode any -Requires none
    $anyState = Get-StepRunState -Id 'x' -Platform any -Mode any -Requires none

    if ($offHostState -eq "not applicable (platform: $offHost)" -and $null -eq $anyState) {
        Assert-Pass "platform applicability: off-host declares not applicable, any runs"
    } else {
        Assert-Fail "platform applicability" "offHost='$offHostState' any='$anyState'"
    }
}

function Test-RunState-Mode {
    Initialize-StepState
    . $stepRunner

    $script:HAS_ARGS = $true
    $scopedState = Get-StepRunState -Id 'x' -Platform any -Mode scoped -Requires none
    $fullState = Get-StepRunState -Id 'x' -Platform any -Mode full -Requires none

    $script:HAS_ARGS = $false
    $scopedOffState = Get-StepRunState -Id 'x' -Platform any -Mode scoped -Requires none
    $fullOffState = Get-StepRunState -Id 'x' -Platform any -Mode full -Requires none

    if ($null -eq $scopedState -and $fullState -eq 'not applicable (mode: full)' -and
        $scopedOffState -eq 'not applicable (mode: scoped)' -and $null -eq $fullOffState) {
        Assert-Pass "mode applicability tracks the scoped/full run"
    } else {
        Assert-Fail "mode applicability" "scoped='$scopedState' full='$fullState' scopedOff='$scopedOffState' fullOff='$fullOffState'"
    }
}

function Test-RunState-Prerequisite {
    Initialize-StepState
    . $stepRunner

    $script:ONLINE = $false
    $offlineState = Get-StepRunState -Id 'x' -Platform any -Mode any -Requires network
    $noneState = Get-StepRunState -Id 'x' -Platform any -Mode any -Requires none

    $script:ONLINE = $true
    $onlineState = Get-StepRunState -Id 'x' -Platform any -Mode any -Requires network

    if ($offlineState -eq 'not applicable (requires: network)' -and $null -eq $onlineState -and $null -eq $noneState) {
        Assert-Pass "requires applicability: network needs --online, none always runs"
    } else {
        Assert-Fail "requires applicability" "offline='$offlineState' online='$onlineState' none='$noneState'"
    }
}

function Test-StepPrerequisite-TokenMatrix {
    Initialize-StepState
    . $stepRunner

    $none = Test-StepPrerequisite -Requires 'none'

    $script:ONLINE = $false
    $networkOffline = Test-StepPrerequisite -Requires 'network'
    $script:ONLINE = $true
    $networkOnline = Test-StepPrerequisite -Requires 'network'
    $script:ONLINE = $false

    $unknown = Test-StepPrerequisite -Requires 'not-a-real-requires-token'

    if ($none -ne $true) {
        Assert-Fail "prerequisite none" "expected true, got '$none'"
    } elseif ($networkOffline -ne $false -or $networkOnline -ne $true) {
        Assert-Fail "prerequisite network" "offline='$networkOffline' online='$networkOnline'"
    } elseif ($unknown) {
        # The switch has no default, so an unregistered token falls through to
        # nothing. Registration rejects unknown tokens, so reaching here means the
        # token bypassed validation; a truthy result would report it as satisfied.
        Assert-Fail "prerequisite unknown token" "expected unsatisfied, got '$unknown'"
    } else {
        Assert-Pass "prerequisite tokens: none always, network follows --online, unknown is unsatisfied"
    }
}

function Test-StepPrerequisite-NixProbesPath {
    Initialize-StepState
    . $stepRunner

    $stubDir = Join-Path -Path ([System.IO.Path]::GetTempPath()) -ChildPath "nucleus-prereq-nix-$([System.Guid]::NewGuid().ToString('N'))"
    $null = New-Item -ItemType Directory -Path $stubDir -Force
    Set-Content -LiteralPath (Join-Path $stubDir 'nix') -Value '' -NoNewline
    if ($IsWindows) { Set-Content -LiteralPath (Join-Path $stubDir 'nix.cmd') -Value '@exit /b 0' -NoNewline }

    $savedPath = $env:PATH
    try {
        $env:PATH = $stubDir
        $present = Test-StepPrerequisite -Requires 'nix'
        $env:PATH = Join-Path -Path $stubDir -ChildPath 'no-such-subdir'
        $absent = Test-StepPrerequisite -Requires 'nix'
    } finally {
        $env:PATH = $savedPath
        Remove-Item -LiteralPath $stubDir -Recurse -Force
    }

    if ($present -ne $true) {
        Assert-Fail "prerequisite nix present" "a stub nix on PATH reported '$present'"
    } elseif ($absent -ne $false) {
        Assert-Fail "prerequisite nix absent" "an empty PATH reported '$absent'"
    } else {
        Assert-Pass "prerequisite nix: satisfied by a stub on PATH, unsatisfied without one"
    }
}

function Test-StepPrerequisite-FileProbeMatrix {
    Initialize-StepState
    . $stepRunner

    if ($IsWindows) {
        $savedProgramData = $env:ProgramData
        $savedLocalAppData = $env:LOCALAPPDATA
        $root = Join-Path -Path ([System.IO.Path]::GetTempPath()) -ChildPath "nucleus-prereq-root-$([System.Guid]::NewGuid().ToString('N'))"
        try {
            $env:ProgramData = $root
            $env:LOCALAPPDATA = $root
            $keyAbsent = Test-StepPrerequisite -Requires 'sops-machine-key'
            $manifestAbsent = Test-StepPrerequisite -Requires 'deployed-host'
            $null = New-Item -ItemType Directory -Path (Join-Path $root 'nucleus\sops\age') -Force
            Set-Content -LiteralPath (Join-Path $root 'nucleus\sops\age\machine.txt') -Value ''
            Set-Content -LiteralPath (Join-Path $root 'nucleus\method1-symlink-manifest.txt') -Value ''
            $keyPresent = Test-StepPrerequisite -Requires 'sops-machine-key'
            $manifestPresent = Test-StepPrerequisite -Requires 'deployed-host'
        } finally {
            $env:ProgramData = $savedProgramData
            $env:LOCALAPPDATA = $savedLocalAppData
            Remove-Item -LiteralPath $root -Recurse -Force
        }
        if ($keyAbsent -ne $false -or $manifestAbsent -ne $false) {
            Assert-Fail "prerequisite absent" "key='$keyAbsent' manifest='$manifestAbsent'"
        } elseif ($keyPresent -ne $true -or $manifestPresent -ne $true) {
            Assert-Fail "prerequisite present" "key='$keyPresent' manifest='$manifestPresent'"
        } else {
            Assert-Pass "prerequisite files: absent until written, then satisfied"
        }
        return
    }

    # WHY not redirected here: the POSIX roots are absolute constants and $HOME is
    # read-only, so neither sops-machine-key nor deployed-host can be pointed at a
    # temp tree on this host. Assert the documented root instead -- a regression to
    # the sibling root, or to the other platform's spelling, turns this red.
    if ($IsMacOS) {
        $keyPath = '/Library/Application Support/nucleus/sops/age/machine.txt'
        $manifestPath = Join-Path -Path $HOME -ChildPath 'Library/Application Support/nucleus/method1-symlink-manifest.txt'
    } else {
        $keyPath = '/var/lib/nucleus/sops/age/machine.txt'
        $manifestPath = Join-Path -Path $HOME -ChildPath '.local/share/nucleus/method1-symlink-manifest.txt'
    }

    $key = Test-StepPrerequisite -Requires 'sops-machine-key'
    $manifest = Test-StepPrerequisite -Requires 'deployed-host'
    $keyExpected = Test-Path -LiteralPath $keyPath -PathType Leaf
    $manifestExpected = Test-Path -LiteralPath $manifestPath -PathType Leaf

    if ($key -ne $keyExpected -or $manifest -ne $manifestExpected) {
        Assert-Fail "prerequisite posix root" "key='$key' expected '$keyExpected'; manifest='$manifest' expected '$manifestExpected'"
    } else {
        Assert-Pass "prerequisite files probe the documented posix roots (key=$keyExpected, manifest=$manifestExpected)"
    }
}

function Test-StepPrerequisiteSopsMachineKeyHonorsOverride {
    Initialize-StepState
    . $stepRunner

    $dir = Join-Path ([System.IO.Path]::GetTempPath()) "nucleus-sops-key-$([System.IO.Path]::GetRandomFileName())"
    $null = New-Item -ItemType Directory -Path $dir -Force  # check-suppress:suppression_doc: New-Item returns DirectoryInfo, discarded
    $key = Join-Path $dir 'machine.txt'
    Set-Content -LiteralPath $key -Value 'AGE-SECRET-KEY-PLACEHOLDER' -Encoding utf8
    $old = $env:NUCLEUS_MACHINE_AGE_KEY_FILE
    try {
        $env:NUCLEUS_MACHINE_AGE_KEY_FILE = $key
        if (Test-StepPrerequisite -Requires 'sops-machine-key') {
            Assert-Pass "sops-machine-key is met when NUCLEUS_MACHINE_AGE_KEY_FILE points at a real file"
        } else {
            Assert-Fail "sops-machine-key override" "the override was ignored"
        }
        $env:NUCLEUS_MACHINE_AGE_KEY_FILE = Join-Path $dir 'absent.txt'
        if (-not (Test-StepPrerequisite -Requires 'sops-machine-key')) {
            Assert-Pass "sops-machine-key is blocked when the overridden key is absent"
        } else {
            Assert-Fail "sops-machine-key override" "an absent overridden key still reported met"
        }
    } finally {
        if ($null -eq $old) { Remove-Item Env:NUCLEUS_MACHINE_AGE_KEY_FILE -ErrorAction SilentlyContinue } else { $env:NUCLEUS_MACHINE_AGE_KEY_FILE = $old }  # check-suppress:suppression_doc: env var may not exist; removing a missing env var is benign
        # check-suppress:suppression_doc: best-effort temp cleanup; path may already be gone
        Remove-Item -LiteralPath $dir -Recurse -Force -ErrorAction SilentlyContinue
    }
}

function Test-RunState-NotSelected {
    Initialize-StepState
    . $stepRunner

    $script:OnlySteps = @('chosen')
    $chosenState = Get-StepRunState -Id 'chosen' -Platform any -Mode any -Requires none
    $otherState = Get-StepRunState -Id 'other' -Platform any -Mode any -Requires none

    if ($null -eq $chosenState -and $otherState -eq 'not-selected') {
        Assert-Pass "--only-steps marks every unselected step not-selected"
    } else {
        Assert-Fail "not-selected state" "chosen='$chosenState' other='$otherState'"
    }
}

function Test-RunState-SelectionPrecedence {
    Initialize-StepState
    . $stepRunner

    # An unselected step reports not-selected, not a platform/mode/requires reason.
    $script:OnlySteps = @('chosen')
    $state = Get-StepRunState -Id 'other' -Platform windows -Mode full -Requires nix

    if ($state -eq 'not-selected') {
        Assert-Pass "selection is reported before applicability"
    } else {
        Assert-Fail "selection precedence" "Expected 'not-selected', got '$state'"
    }
}

# ---- Spec C: --only-steps flag (via Read-Argument) ----

function Test-OnlySteps-EqualsForm {
    Initialize-StepState
    . $stepRunner
    Register-Step -Id "alpha" -Number 1 -Name "Alpha" -Action { $true }
    Register-Step -Id "beta" -Number 2 -Name "Beta" -Action { $true }

    Read-Argument -Arguments @('--only-steps=alpha,beta')

    if ($script:OnlySteps.Count -eq 2 -and $script:OnlySteps[0] -eq 'alpha' -and $script:OnlySteps[1] -eq 'beta') {
        Assert-Pass "--only-steps=alpha,beta populates OnlySteps with two entries"
    } else {
        Assert-Fail "--only-steps equals" "Expected 2 entries ['alpha','beta'], got $($script:OnlySteps.Count): $($script:OnlySteps -join ',')"
    }
}

function Test-OnlySteps-EmptyValue {
    Initialize-StepState
    . $stepRunner
    Register-Step -Id "alpha" -Number 1 -Name "Alpha" -Action { $true }

    Read-Argument -Arguments @('--only-steps=')

    if ($script:OnlySteps.Count -eq 0) {
        Assert-Pass "--only-steps= results in an empty selection"
    } else {
        Assert-Fail "--only-steps empty" "Expected 0 entries, got $($script:OnlySteps.Count)"
    }
}

function Test-OnlySteps-Dedup {
    Initialize-StepState
    . $stepRunner
    Register-Step -Id "alpha" -Number 1 -Name "Alpha" -Action { $true }

    Read-Argument -Arguments @('--only-steps=alpha,alpha')

    if ($script:OnlySteps.Count -eq 1 -and $script:OnlySteps[0] -eq 'alpha') {
        Assert-Pass "--only-steps=alpha,alpha deduplicates to one entry"
    } else {
        Assert-Fail "--only-steps dedup" "Expected 1 entry 'alpha', got $($script:OnlySteps.Count): $($script:OnlySteps -join ',')"
    }
}

function Test-OnlySteps-LastValueWin {
    Initialize-StepState
    . $stepRunner
    Register-Step -Id "alpha" -Number 1 -Name "Alpha" -Action { $true }
    Register-Step -Id "beta" -Number 2 -Name "Beta" -Action { $true }

    Read-Argument -Arguments @('--only-steps=alpha', '--only-steps=beta')

    if ($script:OnlySteps.Count -eq 1 -and $script:OnlySteps[0] -eq 'beta') {
        Assert-Pass "--only-steps last value wins (no accumulation)"
    } else {
        Assert-Fail "--only-steps last-win" "Expected ['beta'], got $($script:OnlySteps -join ',')"
    }
}

function Test-OnlySteps-UnknownIdError {
    Initialize-StepState
    . $stepRunner
    Register-Step -Id "alpha" -Number 1 -Name "Alpha" -Action { $true }

    $threw = $false
    $message = ''
    try {
        Read-Argument -Arguments @('--only-steps=nonexistent-id')
    } catch {
        $threw = $true
        $message = $_.Exception.Message
    }

    if ($threw -and $message.Contains("unknown step id 'nonexistent-id' in --only-steps (known: alpha)")) {
        Assert-Pass "--only-steps with an unknown ID is a hard error"
    } else {
        Assert-Fail "--only-steps unknown" "threw=$threw message='$message'"
    }
}

# ---- Shared test state ----

function Initialize-StepState {
    $script:StepIds = [System.Collections.Generic.List[string]]::new()
    $script:StepNumbers = [System.Collections.Generic.List[int]]::new()
    $script:StepNames = [System.Collections.Generic.List[string]]::new()
    $script:StepActions = [System.Collections.Generic.List[scriptblock]]::new()
    $script:StepPlatforms = [System.Collections.Generic.List[string]]::new()
    $script:StepModes = [System.Collections.Generic.List[string]]::new()
    $script:StepRequires = [System.Collections.Generic.List[string]]::new()
    $script:StepTools = [System.Collections.Generic.List[string]]::new()
    $script:StepTimeouts = [System.Collections.Generic.List[int]]::new()
    $script:OnlySteps = @()
    $script:NotRunStates = @{}
    $script:ONLINE = $false
    $script:HAS_ARGS = $false
    $script:usageAction = { Write-Output "usage: test" }
}

# ---- Fail-fast reporting ----

# A fail-fast abort exits before Format-StepSummary, which is the only other place
# captured step output is replayed; the failing step's output must still be shown.
function Test-FailFastReport-ReplaysFailedStep {
    Initialize-StepState
    . $stepRunner

    # The entry points import Format-NucleusOutput.psm1; stub the reporter it provides.
    function Write-ErrorMessage { param([string]$Message) Write-Output "error: $Message" }

    $tempDir = Join-Path ([System.IO.Path]::GetTempPath()) "nucleus-failfast-test-$([System.IO.Path]::GetRandomFileName())"
    New-Item -ItemType Directory -Path $tempDir -Force > $null
    try {
        $script:WaveTmpDir = $tempDir
        $script:NucStyleDim = ''
        $script:NucStyleReset = ''
        $script:NucStyleRed = ''
        Register-Step -Id "bad" -Number 1 -Name "Bad step" -Action { $true }
        "why-it-failed" | Out-File -FilePath (Join-Path $tempDir "step-1.out") -Encoding utf8
        "5" | Out-File -FilePath (Join-Path $tempDir "step-1.time") -Encoding utf8 -NoNewline

        $out = Format-FailFastReport -Number @(1) 2>&1 | Out-String

        if ($out -match 'Bad step' -and $out -match 'why-it-failed' -and $out -match 'some checks failed: steps 1 ') {
            Assert-Pass "a fail-fast abort reports the failing step and its output"
        } else {
            Assert-Fail "Format-FailFastReport" "expected step name, replayed output and failure message; got [$out]"
        }
    } finally {
        Remove-Item -LiteralPath $tempDir -Recurse -Force
    }
}

# The pipeline appends a failure as its runspace completes, so two failures can
# land in completion order: a later-launched step that fails first must still be
# reported after an earlier-launched step that fails later. The contract is
# launch order (step-runner.instructions.md, Dispatch). Driving
# Invoke-StepPipeline in-process cannot assert this, because a fail-fast abort
# exits the host process; the child process carries the exit code and output.
function Test-PipelineFailFastReportsLaunchOrder {
    $driver = Join-Path ([System.IO.Path]::GetTempPath()) "nucleus-step-runner-order-$([System.IO.Path]::GetRandomFileName()).ps1"
    # WHY a fixture working dir: the child's Invoke-StepPipeline walks the file
    #   list from the current directory and these steps never read it, so a
    #   skeleton with src/ keeps the walk off the real checkout.
    $walkDir = Join-Path ([System.IO.Path]::GetTempPath()) "nucleus-step-runner-walk-$([System.IO.Path]::GetRandomFileName())"
    $null = New-Item -ItemType Directory -Path (Join-Path $walkDir 'src/scripts') -Force
    $driverText = @'
param([string]$RepoRoot, [string]$WalkDir)
$ErrorActionPreference = 'Stop'
Set-Location $WalkDir
$FrameworkDir = Join-Path $RepoRoot 'src/scripts/lib'
. (Join-Path $FrameworkDir 'step-runner.ps1')
function Write-Message { Write-Output "msg: $args" }
function Write-ErrorMessage { Write-Output "err: $args" }
Read-Argument -Arguments @()
$script:FAIL_FAST = $true
$env:PARALLEL_JOBS = '2'
Register-Step -Id 'slow-fail' -Number 1 -Name 'Slow-fail step' -Action { param($Context) Start-Sleep -Milliseconds 3000; 'SLOW-FAIL-REASON'; $false }
Register-Step -Id 'fast-fail' -Number 2 -Name 'Fast-fail step' -Action { param($Context) Start-Sleep -Milliseconds 300; 'FAST-FAIL-REASON'; $false }
Invoke-StepPipeline
'@
    Set-Content -LiteralPath $driver -Value $driverText -Encoding utf8
    try {
        $pwshExe = Join-Path -Path $PSHOME -ChildPath $(if ($IsWindows) { 'pwsh.exe' } else { 'pwsh' })
        $run = Invoke-ChildPwsh -PwshPath $pwshExe -Arguments @('-NoLogo', '-NoProfile', '-NonInteractive', '-File', $driver, '-RepoRoot', $repoRoot, '-WalkDir', $walkDir)
        $out = $run.Out
        $code = $run.Code
        # Launch order is 1 then 2; step 2 fails first (300 ms) while step 1 is
        # still failing at 3000 ms, so a completion-ordered report prints 2 1.
        $rightOrder = $out -match 'some checks failed: steps 1 2 '
        $wrongOrder = $out -match 'some checks failed: steps 2 1'
        $bothReplayed = $out -match 'SLOW-FAIL-REASON' -and $out -match 'FAST-FAIL-REASON'
        if ($code -eq 1 -and $rightOrder -and -not $wrongOrder -and $bothReplayed) {
            Assert-Pass "fail-fast report lists staggered failures in launch order"
        } else {
            Assert-Fail "pipeline fail-fast launch order" "exit=$code rightOrder=$rightOrder wrongOrder=$wrongOrder bothReplayed=$bothReplayed output=[$out]"
        }
    } finally {
        Remove-Item -LiteralPath $driver -Force
        Remove-Item -LiteralPath $walkDir -Recurse -Force
    }
}

# A runspace that throws cannot be provoked from step content: the step block runs
# inside the runspace's own try/catch, so a throw from an action becomes an
# ordinary failed step. What the drain's catch handles is the whole pipeline
# failing, and the seam a test can reach is StepLibPath: Invoke-StepPipeline
# dot-sources it synchronously and then again at the head of the async pipeline, so
# a lib that throws on its second load kills the runspace before the step body
# runs. Both cases below drive Invoke-StepPipeline, so each half of the fix is
# guarded on its own: deleting the recording reddens the report case, deleting the
# tail skip reddens the finished-line case. The driver wraps both calls in an
# outer try/catch so a swallowed process exit appears as `leaked:` and exit 99
# instead of the required exit 1.
function Invoke-RunspaceFailureRun {
    param([Parameter(Mandatory)][string]$RepoRoot)

    # The derived FrameworkDir is <LibPath>/../../lib, so the skeleton mirrors the
    # repo layout without touching the checkout. It is also the child's working
    # dir: Invoke-StepPipeline walks the file list from the current directory,
    # and these steps never read it, so the walk stays inside the fixture.
    $tempDir = Join-Path ([System.IO.Path]::GetTempPath()) "nucleus-runspace-failure-$([System.IO.Path]::GetRandomFileName())"
    $null = New-Item -ItemType Directory -Path (Join-Path $tempDir 'src/scripts/lib') -Force
    $null = New-Item -ItemType Directory -Path (Join-Path $tempDir 'src/scripts/checks') -Force
    Set-Content -LiteralPath (Join-Path $tempDir 'src/scripts/lib/deny-list.ps1') -Value '# stub: the setup dot-sources the lib from the derived FrameworkDir'
    $marker = Join-Path $tempDir 'second-load.marker'
    Set-Content -LiteralPath (Join-Path $tempDir 'src/scripts/checks/failing-lib.ps1') -Value @(
        "if (Test-Path -LiteralPath '$marker') { throw 'RUNSPACE-BOOM' }",
        "New-Item -ItemType File -Path '$marker' -Force > `$null"
    )

    $driver = Join-Path ([System.IO.Path]::GetTempPath()) "nucleus-step-runner-runspace-$([System.IO.Path]::GetRandomFileName()).ps1"
    $driverText = @'
param([string]$RepoRoot, [string]$LibPath, [string]$WalkDir)
$ErrorActionPreference = 'Stop'
Set-Location $WalkDir
$FrameworkDir = Join-Path $RepoRoot 'src/scripts/lib'
. (Join-Path $FrameworkDir 'step-runner.ps1')
function Write-Message { Write-Output "msg: $args" }
function Write-ErrorMessage { Write-Output "err: $args" }
Read-Argument -Arguments @()
$script:FAIL_FAST = $false
$script:StepLibPath = $LibPath
$env:PARALLEL_JOBS = '1'
Register-Step -Id 'broken' -Number 1 -Name 'Broken step' -Action { $true }
try {
    Invoke-StepPipeline
    Format-StepSummary
} catch {
    Write-Output "leaked: $($_.Exception.Message)"
    exit 99
}
'@
    Set-Content -LiteralPath $driver -Value $driverText -Encoding utf8
    try {
        $pwshExe = Join-Path -Path $PSHOME -ChildPath $(if ($IsWindows) { 'pwsh.exe' } else { 'pwsh' })
        $run = Invoke-ChildPwsh -PwshPath $pwshExe -Arguments @('-NoLogo', '-NoProfile', '-NonInteractive', '-File', $driver, '-RepoRoot', $RepoRoot, '-LibPath', (Join-Path $tempDir 'src/scripts/checks/failing-lib.ps1'), '-WalkDir', $tempDir)
        $out = $run.Out
        $code = $run.Code
        return @{ Out = $out; Code = $code }
    } finally {
        Remove-Item -LiteralPath $driver -Force
        Remove-Item -LiteralPath $tempDir -Recurse -Force
    }
}

# The recording half: without it the step still renders as failed (a missing exit
# file defaults to 1) but with no reason, so the run never says what broke.
function Test-PipelineRecordsRunspaceFailure {
    $run = Invoke-RunspaceFailureRun -RepoRoot $repoRoot
    $reported = $run.Out -match 'step runspace failed: ' -and $run.Out -match 'RUNSPACE-BOOM'
    $failed = $run.Out -match 'some checks failed: steps 1'
    $green = $run.Out -match 'all checks passed'
    $leaked = $run.Out -match 'leaked:'
    if ($run.Code -eq 1 -and $reported -and $failed -and -not $green -and -not $leaked) {
        Assert-Pass "a runspace that throws is reported as a failed step with its reason"
    } else {
        Assert-Fail "runspace failure report" "exit=$($run.Code) reported=$reported failed=$failed green=$green leaked=$leaked output=[$($run.Out)]"
    }
}

# The tail half: the pipeline prints "step N finished" for every spawned number, and
# a runspace that died before writing its exit file never finished.
function Test-PipelineDoesNotReportRunspaceFailureAsFinished {
    $run = Invoke-RunspaceFailureRun -RepoRoot $repoRoot
    $failed = $run.Out -match 'some checks failed: steps 1'
    $finished = $run.Out -match 'step\s+1 finished'
    $leaked = $run.Out -match 'leaked:'
    if ($run.Code -eq 1 -and $failed -and -not $finished -and -not $leaked) {
        Assert-Pass "a runspace that throws is not reported as finished"
    } else {
        Assert-Fail "runspace failure finished line" "exit=$($run.Code) failed=$failed finished=$finished leaked=$leaked output=[$($run.Out)]"
    }
}

# [Environment]::Exit skips PowerShell.Exiting, the only normal trigger for
# Remove-WaveTempDir and Save-WaveStepOutput. Drive Format-StepSummary in a child
# process so the exit boundary is real, then check that the fixture's step-1.out
# reached NUCLEUS_STEP_OUTPUT_DIR and the wave tree is gone.
function Test-StepSummaryHardExitPreservesOutput {
    $testHome = Join-Path ([System.IO.Path]::GetTempPath()) "nucleus-step-summary-$([System.IO.Path]::GetRandomFileName())"
    $outputDir = Join-Path $testHome 'output'
    $null = New-Item -ItemType Directory -Path $outputDir -Force  # check-suppress:suppression_doc: New-Item returns DirectoryInfo, discarded
    $driver = Join-Path $testHome 'driver.ps1'
    $driverText = @'
param([string]$RepoRoot, [string]$OutputDir, [string]$FixtureDir)
$ErrorActionPreference = 'Stop'
Set-Location $FixtureDir
$env:NUCLEUS_STEP_OUTPUT_DIR = $OutputDir
. (Join-Path $RepoRoot 'src/scripts/lib/step-runner.ps1')
function Write-Message { Write-Output "msg: $args" }
function Write-ErrorMessage { Write-Output "err: $args" }
Initialize-WaveTempDir
Set-Content -LiteralPath (Join-Path $script:WaveTmpDir 'step-1.out') -Value 'ARTIFACT-CONTENT' -Encoding utf8
Write-Output "WAVE=$($script:WaveTmpDir)"
Format-StepSummary
'@
    Set-Content -LiteralPath $driver -Value $driverText -Encoding utf8
    try {
        $pwshExe = Join-Path -Path $PSHOME -ChildPath $(if ($IsWindows) { 'pwsh.exe' } else { 'pwsh' })
        $run = Invoke-ChildPwsh -PwshPath $pwshExe -Arguments @('-NoLogo', '-NoProfile', '-NonInteractive', '-File', $driver, '-RepoRoot', $repoRoot, '-OutputDir', $outputDir, '-FixtureDir', $testHome)
        $out = $run.Out
        $code = $run.Code
        $waveMatch = [regex]::Match($out, '(?m)^WAVE=(.+)$')
        $waveDir = if ($waveMatch.Success) { $waveMatch.Groups[1].Value.Trim() } else { '' }
        $artifact = Join-Path $outputDir 'step-1.out'
        $preserved = (Test-Path -LiteralPath $artifact) -and (((Get-Content -LiteralPath $artifact -Raw).Trim()) -eq 'ARTIFACT-CONTENT')
        $removed = $waveDir -and -not (Test-Path -LiteralPath $waveDir)
        $leakDir = Join-Path $testHome 'leak-output'
        $null = New-Item -ItemType Directory -Path $leakDir -Force  # check-suppress:suppression_doc: New-Item returns DirectoryInfo, discarded
        $leakDriver = Join-Path $testHome 'leak-driver.ps1'
        $leakDriverText = @'
param([string]$RepoRoot, [string]$FixtureDir)
$ErrorActionPreference = 'Stop'
Set-Location $FixtureDir
. (Join-Path $RepoRoot 'src/scripts/lib/step-runner.ps1')
Initialize-WaveTempDir
Set-Content -LiteralPath (Join-Path $script:WaveTmpDir 'step-1.out') -Value 'LEAK' -Encoding utf8
Save-WaveStepOutput
Remove-WaveTempDir
'@
        Set-Content -LiteralPath $leakDriver -Value $leakDriverText -Encoding utf8
        $savedStepOutputDir = $env:NUCLEUS_STEP_OUTPUT_DIR
        try {
            $env:NUCLEUS_STEP_OUTPUT_DIR = $leakDir
            $leakRun = Invoke-ChildPwsh -PwshPath $pwshExe -Arguments @('-NoLogo', '-NoProfile', '-NonInteractive', '-File', $leakDriver, '-RepoRoot', $repoRoot, '-FixtureDir', $testHome)
        } finally {
            if ($null -eq $savedStepOutputDir) {
                Remove-Item Env:NUCLEUS_STEP_OUTPUT_DIR -ErrorAction SilentlyContinue  # check-suppress:suppression_doc: env var may not exist; removing a missing env var is benign
            } else {
                $env:NUCLEUS_STEP_OUTPUT_DIR = $savedStepOutputDir
            }
        }
        $leakArtifact = Join-Path $leakDir 'step-1.out'
        $noLeak = -not (Test-Path -LiteralPath $leakArtifact)
        if ($code -eq 0 -and $preserved -and $removed -and $leakRun.Code -eq 0 -and $noLeak) {
            Assert-Pass "Format-StepSummary preserves step output and removes the wave dir on hard exit"
        } else {
            Assert-Fail "step summary hard-exit cleanup" "exit=$code preserved=$preserved removed=$removed wave=[$waveDir] leakCode=$($leakRun.Code) noLeak=$noLeak output=[$out] leak=[$($leakRun.Out)]"
        }
    } finally {
        Remove-Item -LiteralPath $testHome -Recurse -Force
    }
}

# ---- Run tests ----
Write-Output "`n=== Step-runner framework unit tests (PS1) ==="
Write-Output "Registration arity, token validation, applicability matrix, --only-steps."
Write-Output ""

Test-RegisterStep-WithId
Test-RegisterStep-MultipleWithId
Test-RegisterStep-DeclaredToken
Test-RegisterStep-UndeclaredDefault
Test-RegisterStep-DeclaredTimeout
Test-RegisterStep-DefaultTimeout
Test-RegisterStep-UnknownToken
Test-RegisterStep-IdWithDigitError
Test-RegisterStep-EmptyIdError
Test-RegisterStep-DuplicateIdError
Test-RegisterStep-DuplicateNumberError
Test-RegisterStep-DeriveNumberFromFilename
Test-RegisterStep-DeriveNumberThrowsWithoutPrefix

Test-RunState-Platform
Test-RunState-Mode
Test-RunState-Prerequisite
Test-StepPrerequisite-TokenMatrix
Test-StepPrerequisite-NixProbesPath
Test-StepPrerequisite-FileProbeMatrix
Test-StepPrerequisiteSopsMachineKeyHonorsOverride
Test-RunState-NotSelected
Test-RunState-SelectionPrecedence

Test-OnlySteps-EqualsForm
Test-OnlySteps-EmptyValue
Test-OnlySteps-Dedup
Test-OnlySteps-LastValueWin
Test-OnlySteps-UnknownIdError
Test-FailFastReport-ReplaysFailedStep
Test-PipelineFailFastReportsLaunchOrder
Test-PipelineRecordsRunspaceFailure
Test-PipelineDoesNotReportRunspaceFailureAsFinished
Test-StepSummaryHardExitPreservesOutput

function Test-SaveFileListCache-NoPathBeyondSymlink {
    . $stepRunner
    $script:HAS_ARGS = $false
    $script:positionalArgs = @()
    # WHY the warning is the assertion, not the cache contents: Select-GitIgnored
    # drops a pathspec it cannot evaluate before returning, so the cache never
    # holds one either way. What differs is whether the walk handed it any, and
    # it says so by warning.
    $records = @(Save-FileListCache 3>&1)
    $beyond = @($records | Where-Object {
            $_ -is [System.Management.Automation.WarningRecord] -and
            $_.Message -like '*Select-GitIgnored*symlink*'
        })
    if ($beyond.Count -eq 0) {
        Assert-Pass "Save-FileListCache feeds git no path beyond a symlink"
    }
    else {
        Assert-Fail "Save-FileListCache feeds git no path beyond a symlink" $beyond[0].Message
    }
    # WHY this second half: a fix that stopped the walk at the link would also
    # clear the warning while quietly dropping the files the link points at, so
    # the real locations have to still be in the cache.
    $cached = @($script:CachedYamlFiles)
    $twins = @('config.yml', 'plugin.yml')
    $missed = @($twins | Where-Object {
            $leaf = $_
            -not ($cached | Where-Object { (Split-Path -Leaf $_) -eq $leaf -and $_ -notlike '*user-registry*' })
        })
    if ($missed.Count -eq 0) {
        Assert-Pass "Save-FileListCache still holds the files the fixture link points at"
    }
    else {
        Assert-Fail "Save-FileListCache still holds the files the fixture link points at" "missing: $($missed -join ', ')"
    }
}

function Test-PipelineLiveProgressReportsFinishedAndHeartbeat {
    $driver = Join-Path ([System.IO.Path]::GetTempPath()) "nucleus-step-runner-live-$([System.IO.Path]::GetRandomFileName()).ps1"
    $walkDir = Join-Path ([System.IO.Path]::GetTempPath()) "nucleus-step-runner-live-walk-$([System.IO.Path]::GetRandomFileName())"
    $null = New-Item -ItemType Directory -Path (Join-Path $walkDir 'src/scripts') -Force  # check-suppress:suppression_doc: New-Item returns DirectoryInfo, discarded
    $driverText = @'
param([string]$RepoRoot, [string]$WalkDir)
$ErrorActionPreference = 'Stop'
Set-Location $WalkDir
$FrameworkDir = Join-Path $RepoRoot 'src/scripts/lib'
. (Join-Path $FrameworkDir 'step-runner.ps1')
function Write-Message { Write-Output "msg: $args" }
function Write-ErrorMessage { Write-Output "err: $args" }
Read-Argument -Arguments @()
$script:FAIL_FAST = $false
$env:PARALLEL_JOBS = '2'
$env:NUCLEUS_STEP_PROGRESS_INTERVAL = '1'
Register-Step -Id 'fast' -Number 5 -Name 'Fast' -Action { param($Context) $true }
Register-Step -Id 'slow' -Number 6 -Name 'Slow' -Action { param($Context) Start-Sleep -Seconds 3; $true }
Invoke-StepPipeline
'@
    Set-Content -LiteralPath $driver -Value $driverText -Encoding utf8
    $oldProgress = $env:NUCLEUS_STEP_PROGRESS_INTERVAL
    try {
        $pwshExe = Join-Path -Path $PSHOME -ChildPath $(if ($IsWindows) { 'pwsh.exe' } else { 'pwsh' })
        $run = Invoke-ChildPwsh -PwshPath $pwshExe -Arguments @('-NoLogo', '-NoProfile', '-NonInteractive', '-File', $driver, '-RepoRoot', $repoRoot, '-WalkDir', $walkDir)
        $out = $run.Out
        $code = $run.Code
        $fast = [regex]::Match($out, '(?m)^.*step 5 finished').Index
        $slow = [regex]::Match($out, '(?m)^.*step 6 finished').Index
        $hasFast = $out -match 'step 5 finished'
        $hasSlow = $out -match 'step 6 finished'
        $heartbeat = $out -match 'step 6 still running'
        if ($code -eq 0 -and $hasFast -and $hasSlow -and $heartbeat -and $fast -lt $slow) {
            Assert-Pass "pipeline reports fast step finished before slow step and emits heartbeat"
        } else {
            Assert-Fail "pipeline live progress" "exit=$code hasFast=$hasFast hasSlow=$hasSlow heartbeat=$heartbeat fast=$fast slow=$slow output=[$out]"
        }
    } finally {
        if ($null -eq $oldProgress) { Remove-Item Env:NUCLEUS_STEP_PROGRESS_INTERVAL -ErrorAction SilentlyContinue } else { $env:NUCLEUS_STEP_PROGRESS_INTERVAL = $oldProgress }  # check-suppress:suppression_doc: env var may not exist; Remove-Item on missing env is benign
        # check-suppress:suppression_doc: best-effort temp cleanup; path may already be gone
        Remove-Item -LiteralPath $driver -Force -ErrorAction SilentlyContinue
        # check-suppress:suppression_doc: best-effort temp cleanup; path may already be gone
        Remove-Item -LiteralPath $walkDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}

function Test-PipelineTimeoutFailsStepWith124 {
    $driver = Join-Path ([System.IO.Path]::GetTempPath()) "nucleus-step-runner-timeout-$([System.IO.Path]::GetRandomFileName()).ps1"
    $walkDir = Join-Path ([System.IO.Path]::GetTempPath()) "nucleus-step-runner-timeout-walk-$([System.IO.Path]::GetRandomFileName())"
    $null = New-Item -ItemType Directory -Path (Join-Path $walkDir 'src/scripts') -Force  # check-suppress:suppression_doc: New-Item returns DirectoryInfo, discarded
    $driverText = @'
param([string]$RepoRoot, [string]$WalkDir)
$ErrorActionPreference = 'Stop'
Set-Location $WalkDir
$FrameworkDir = Join-Path $RepoRoot 'src/scripts/lib'
. (Join-Path $FrameworkDir 'step-runner.ps1')
function Write-Message { Write-Output "msg: $args" }
function Write-ErrorMessage { Write-Output "err: $args" }
function Write-NucleusError { param([string]$Message) Write-Output "err: $Message" }
Read-Argument -Arguments @()
$script:FAIL_FAST = $false
$env:PARALLEL_JOBS = '1'
$env:NUCLEUS_STEP_TIMEOUT = '2'
$env:NUCLEUS_STEP_PROGRESS_INTERVAL = '0'
Register-Step -Id 'hang' -Number 5 -Name 'Hang' -Action { param($Context) Start-Sleep -Seconds 30; $true }
Invoke-StepPipeline
$exitFile = Join-Path $script:WaveTmpDir 'step-5.exit'
$outFile = Join-Path $script:WaveTmpDir 'step-5.out'
if (Test-Path -LiteralPath $exitFile) { Write-Output ("exitfile=" + (Get-Content -LiteralPath $exitFile -Raw)) }
if (Test-Path -LiteralPath $outFile) { Get-Content -LiteralPath $outFile | ForEach-Object { Write-Output $_ } }
'@
    Set-Content -LiteralPath $driver -Value $driverText -Encoding utf8
    $oldTimeout = $env:NUCLEUS_STEP_TIMEOUT
    $oldProgress = $env:NUCLEUS_STEP_PROGRESS_INTERVAL
    try {
        $pwshExe = Join-Path -Path $PSHOME -ChildPath $(if ($IsWindows) { 'pwsh.exe' } else { 'pwsh' })
        $run = Invoke-ChildPwsh -PwshPath $pwshExe -Arguments @('-NoLogo', '-NoProfile', '-NonInteractive', '-File', $driver, '-RepoRoot', $repoRoot, '-WalkDir', $walkDir)
        $hasExit124 = $run.Out -match 'exitfile=124'
        $namesBound = $run.Out -match 'exceeded its 2s timeout'
        if ($run.Code -eq 0 -and $hasExit124 -and $namesBound) {
            Assert-Pass "a step past NUCLEUS_STEP_TIMEOUT fails with 124 and names the bound"
        } else {
            Assert-Fail "pipeline timeout 124" "exit=$($run.Code) hasExit124=$hasExit124 namesBound=$namesBound output=[$($run.Out)]"
        }
    } finally {
        if ($null -eq $oldTimeout) { Remove-Item Env:NUCLEUS_STEP_TIMEOUT -ErrorAction SilentlyContinue } else { $env:NUCLEUS_STEP_TIMEOUT = $oldTimeout }  # check-suppress:suppression_doc: env var may not exist; Remove-Item on missing env is benign
        if ($null -eq $oldProgress) { Remove-Item Env:NUCLEUS_STEP_PROGRESS_INTERVAL -ErrorAction SilentlyContinue } else { $env:NUCLEUS_STEP_PROGRESS_INTERVAL = $oldProgress }  # check-suppress:suppression_doc: env var may not exist; Remove-Item on missing env is benign
        # check-suppress:suppression_doc: best-effort temp cleanup; path may already be gone
        Remove-Item -LiteralPath $driver -Force -ErrorAction SilentlyContinue
        # check-suppress:suppression_doc: best-effort temp cleanup; path may already be gone
        Remove-Item -LiteralPath $walkDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}


function Test-PipelineTimeoutRejectsNonNumeric {
    $driver = Join-Path ([System.IO.Path]::GetTempPath()) "nucleus-step-runner-timeout-bad-$([System.IO.Path]::GetRandomFileName()).ps1"
    $walkDir = Join-Path ([System.IO.Path]::GetTempPath()) "nucleus-step-runner-timeout-bad-walk-$([System.IO.Path]::GetRandomFileName())"
    $null = New-Item -ItemType Directory -Path (Join-Path $walkDir 'src/scripts') -Force  # check-suppress:suppression_doc: New-Item returns DirectoryInfo, discarded
    $driverText = @'
param([string]$RepoRoot, [string]$WalkDir)
$ErrorActionPreference = 'Stop'
Set-Location $WalkDir
$FrameworkDir = Join-Path $RepoRoot 'src/scripts/lib'
. (Join-Path $FrameworkDir 'step-runner.ps1')
function Write-Message { Write-Output "msg: $args" }
function Write-ErrorMessage { Write-Output "err: $args" }
function Write-NucleusError { param([string]$Message) Write-Output "err: $Message" }
Read-Argument -Arguments @()
$script:FAIL_FAST = $false
$env:PARALLEL_JOBS = '1'
$env:NUCLEUS_STEP_TIMEOUT = 'abc'
$env:NUCLEUS_STEP_PROGRESS_INTERVAL = '0'
Register-Step -Id 'fast' -Number 5 -Name 'Fast' -Action { param($Context) $true }
Invoke-StepPipeline
'@
    Set-Content -LiteralPath $driver -Value $driverText -Encoding utf8
    $oldTimeout = $env:NUCLEUS_STEP_TIMEOUT
    $oldProgress = $env:NUCLEUS_STEP_PROGRESS_INTERVAL
    try {
        $pwshExe = Join-Path -Path $PSHOME -ChildPath $(if ($IsWindows) { 'pwsh.exe' } else { 'pwsh' })
        $run = Invoke-ChildPwsh -PwshPath $pwshExe -Arguments @('-NoLogo', '-NoProfile', '-NonInteractive', '-File', $driver, '-RepoRoot', $repoRoot, '-WalkDir', $walkDir)
        $out = $run.Out
        $code = $run.Code
        $namesVar = $out -match 'NUCLEUS_STEP_TIMEOUT must be whole seconds'
        if ($code -eq 2 -and $namesVar) {
            Assert-Pass "non-numeric NUCLEUS_STEP_TIMEOUT is a hard error before launch"
        } else {
            Assert-Fail "pipeline timeout non-numeric" "exit=$code namesVar=$namesVar output=[$out]"
        }
    } finally {
        if ($null -eq $oldTimeout) { Remove-Item Env:NUCLEUS_STEP_TIMEOUT -ErrorAction SilentlyContinue } else { $env:NUCLEUS_STEP_TIMEOUT = $oldTimeout }  # check-suppress:suppression_doc: env var may not exist; Remove-Item on missing env is benign
        if ($null -eq $oldProgress) { Remove-Item Env:NUCLEUS_STEP_PROGRESS_INTERVAL -ErrorAction SilentlyContinue } else { $env:NUCLEUS_STEP_PROGRESS_INTERVAL = $oldProgress }  # check-suppress:suppression_doc: env var may not exist; Remove-Item on missing env is benign
        # check-suppress:suppression_doc: best-effort temp cleanup; path may already be gone
        Remove-Item -LiteralPath $driver -Force -ErrorAction SilentlyContinue
        # check-suppress:suppression_doc: best-effort temp cleanup; path may already be gone
        Remove-Item -LiteralPath $walkDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}

function Test-PipelineTimeoutZeroDisablesBound {
    $driver = Join-Path ([System.IO.Path]::GetTempPath()) "nucleus-step-runner-timeout-zero-$([System.IO.Path]::GetRandomFileName()).ps1"
    $walkDir = Join-Path ([System.IO.Path]::GetTempPath()) "nucleus-step-runner-timeout-zero-walk-$([System.IO.Path]::GetRandomFileName())"
    $null = New-Item -ItemType Directory -Path (Join-Path $walkDir 'src/scripts') -Force  # check-suppress:suppression_doc: New-Item returns DirectoryInfo, discarded
    $driverText = @'
param([string]$RepoRoot, [string]$WalkDir)
$ErrorActionPreference = 'Stop'
Set-Location $WalkDir
$FrameworkDir = Join-Path $RepoRoot 'src/scripts/lib'
. (Join-Path $FrameworkDir 'step-runner.ps1')
function Write-Message { Write-Output "msg: $args" }
function Write-ErrorMessage { Write-Output "err: $args" }
function Write-NucleusError { param([string]$Message) Write-Output "err: $Message" }
Read-Argument -Arguments @()
$script:FAIL_FAST = $false
$env:PARALLEL_JOBS = '1'
$env:NUCLEUS_STEP_TIMEOUT = '0'
$env:NUCLEUS_STEP_PROGRESS_INTERVAL = '0'
Register-Step -Id 'three' -Number 5 -Name 'Three' -Action { param($Context) Start-Sleep -Seconds 3; $true }
Invoke-StepPipeline
$exitFile = Join-Path $script:WaveTmpDir 'step-5.exit'
$outFile = Join-Path $script:WaveTmpDir 'step-5.out'
if (Test-Path -LiteralPath $exitFile) { Write-Output ("exitfile=" + (Get-Content -LiteralPath $exitFile -Raw)) }
if (Test-Path -LiteralPath $outFile) { Get-Content -LiteralPath $outFile | ForEach-Object { Write-Output $_ } }
'@
    Set-Content -LiteralPath $driver -Value $driverText -Encoding utf8
    $oldTimeout = $env:NUCLEUS_STEP_TIMEOUT
    $oldProgress = $env:NUCLEUS_STEP_PROGRESS_INTERVAL
    try {
        $pwshExe = Join-Path -Path $PSHOME -ChildPath $(if ($IsWindows) { 'pwsh.exe' } else { 'pwsh' })
        $run = Invoke-ChildPwsh -PwshPath $pwshExe -Arguments @('-NoLogo', '-NoProfile', '-NonInteractive', '-File', $driver, '-RepoRoot', $repoRoot, '-WalkDir', $walkDir)
        $out = $run.Out
        $code = $run.Code
        $hasExit0 = $out -match 'exitfile=0'
        $hasExceeded = $out -match 'exceeded its \d+s timeout'
        if ($code -eq 0 -and $hasExit0 -and -not $hasExceeded) {
            Assert-Pass "NUCLEUS_STEP_TIMEOUT=0 disables the bound"
        } else {
            Assert-Fail "NUCLEUS_STEP_TIMEOUT=0 disables the bound" "exit=$code hasExit0=$hasExit0 hasExceeded=$hasExceeded output=[$out]"
        }
    } finally {
        if ($null -eq $oldTimeout) { Remove-Item Env:NUCLEUS_STEP_TIMEOUT -ErrorAction SilentlyContinue } else { $env:NUCLEUS_STEP_TIMEOUT = $oldTimeout }  # check-suppress:suppression_doc: env var may not exist; Remove-Item on missing env is benign
        if ($null -eq $oldProgress) { Remove-Item Env:NUCLEUS_STEP_PROGRESS_INTERVAL -ErrorAction SilentlyContinue } else { $env:NUCLEUS_STEP_PROGRESS_INTERVAL = $oldProgress }  # check-suppress:suppression_doc: env var may not exist; Remove-Item on missing env is benign
        # check-suppress:suppression_doc: best-effort temp cleanup; path may already be gone
        Remove-Item -LiteralPath $driver -Force -ErrorAction SilentlyContinue
        # check-suppress:suppression_doc: best-effort temp cleanup; path may already be gone
        Remove-Item -LiteralPath $walkDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}

function Test-PipelineProgressIntervalRejectsNonNumeric {
    $driver = Join-Path ([System.IO.Path]::GetTempPath()) "nucleus-step-runner-progress-bad-$([System.IO.Path]::GetRandomFileName()).ps1"
    $walkDir = Join-Path ([System.IO.Path]::GetTempPath()) "nucleus-step-runner-progress-bad-walk-$([System.IO.Path]::GetRandomFileName())"
    $null = New-Item -ItemType Directory -Path (Join-Path $walkDir 'src/scripts') -Force  # check-suppress:suppression_doc: New-Item returns DirectoryInfo, discarded
    $driverText = @'
param([string]$RepoRoot, [string]$WalkDir)
$ErrorActionPreference = 'Stop'
Set-Location $WalkDir
$FrameworkDir = Join-Path $RepoRoot 'src/scripts/lib'
. (Join-Path $FrameworkDir 'step-runner.ps1')
function Write-Message { Write-Output "msg: $args" }
function Write-ErrorMessage { Write-Output "err: $args" }
function Write-NucleusError { param([string]$Message) Write-Output "err: $Message" }
Read-Argument -Arguments @()
$script:FAIL_FAST = $false
$env:PARALLEL_JOBS = '1'
$env:NUCLEUS_STEP_TIMEOUT = '0'
$env:NUCLEUS_STEP_PROGRESS_INTERVAL = 'abc'
Register-Step -Id 'fast' -Number 5 -Name 'Fast' -Action { param($Context) $true }
Invoke-StepPipeline
'@
    Set-Content -LiteralPath $driver -Value $driverText -Encoding utf8
    $oldTimeout = $env:NUCLEUS_STEP_TIMEOUT
    $oldProgress = $env:NUCLEUS_STEP_PROGRESS_INTERVAL
    try {
        $pwshExe = Join-Path -Path $PSHOME -ChildPath $(if ($IsWindows) { 'pwsh.exe' } else { 'pwsh' })
        $run = Invoke-ChildPwsh -PwshPath $pwshExe -Arguments @('-NoLogo', '-NoProfile', '-NonInteractive', '-File', $driver, '-RepoRoot', $repoRoot, '-WalkDir', $walkDir)
        $out = $run.Out
        $code = $run.Code
        $namesVar = $out -match "NUCLEUS_STEP_PROGRESS_INTERVAL must be whole seconds \(got 'abc'\)"
        $started = $out -match 'step 5 started'
        if ($code -eq 2 -and $namesVar -and -not $started) {
            Assert-Pass "non-numeric NUCLEUS_STEP_PROGRESS_INTERVAL is a hard error before launch"
        } else {
            Assert-Fail "non-numeric NUCLEUS_STEP_PROGRESS_INTERVAL is a hard error before launch" "exit=$code namesVar=$namesVar started=$started output=[$out]"
        }
    } finally {
        if ($null -eq $oldTimeout) { Remove-Item Env:NUCLEUS_STEP_TIMEOUT -ErrorAction SilentlyContinue } else { $env:NUCLEUS_STEP_TIMEOUT = $oldTimeout }  # check-suppress:suppression_doc: env var may not exist; Remove-Item on missing env is benign
        if ($null -eq $oldProgress) { Remove-Item Env:NUCLEUS_STEP_PROGRESS_INTERVAL -ErrorAction SilentlyContinue } else { $env:NUCLEUS_STEP_PROGRESS_INTERVAL = $oldProgress }  # check-suppress:suppression_doc: env var may not exist; Remove-Item on missing env is benign
        # check-suppress:suppression_doc: best-effort temp cleanup; path may already be gone
        Remove-Item -LiteralPath $driver -Force -ErrorAction SilentlyContinue
        # check-suppress:suppression_doc: best-effort temp cleanup; path may already be gone
        Remove-Item -LiteralPath $walkDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}

function Test-PipelineProgressIntervalRejectsNegative {
    $driver = Join-Path ([System.IO.Path]::GetTempPath()) "nucleus-step-runner-progress-neg-$([System.IO.Path]::GetRandomFileName()).ps1"
    $walkDir = Join-Path ([System.IO.Path]::GetTempPath()) "nucleus-step-runner-progress-neg-walk-$([System.IO.Path]::GetRandomFileName())"
    $null = New-Item -ItemType Directory -Path (Join-Path $walkDir 'src/scripts') -Force  # check-suppress:suppression_doc: New-Item returns DirectoryInfo, discarded
    $driverText = @'
param([string]$RepoRoot, [string]$WalkDir)
$ErrorActionPreference = 'Stop'
Set-Location $WalkDir
$FrameworkDir = Join-Path $RepoRoot 'src/scripts/lib'
. (Join-Path $FrameworkDir 'step-runner.ps1')
function Write-Message { Write-Output "msg: $args" }
function Write-ErrorMessage { Write-Output "err: $args" }
function Write-NucleusError { param([string]$Message) Write-Output "err: $Message" }
Read-Argument -Arguments @()
$script:FAIL_FAST = $false
$env:PARALLEL_JOBS = '1'
$env:NUCLEUS_STEP_TIMEOUT = '0'
$env:NUCLEUS_STEP_PROGRESS_INTERVAL = '-1'
Register-Step -Id 'fast' -Number 5 -Name 'Fast' -Action { param($Context) $true }
Invoke-StepPipeline
'@
    Set-Content -LiteralPath $driver -Value $driverText -Encoding utf8
    $oldTimeout = $env:NUCLEUS_STEP_TIMEOUT
    $oldProgress = $env:NUCLEUS_STEP_PROGRESS_INTERVAL
    try {
        $pwshExe = Join-Path -Path $PSHOME -ChildPath $(if ($IsWindows) { 'pwsh.exe' } else { 'pwsh' })
        $run = Invoke-ChildPwsh -PwshPath $pwshExe -Arguments @('-NoLogo', '-NoProfile', '-NonInteractive', '-File', $driver, '-RepoRoot', $repoRoot, '-WalkDir', $walkDir)
        $out = $run.Out
        $code = $run.Code
        $namesVar = $out -match "NUCLEUS_STEP_PROGRESS_INTERVAL must be whole seconds \(got '-1'\)"
        $started = $out -match 'step 5 started'
        if ($code -eq 2 -and $namesVar -and -not $started) {
            Assert-Pass "negative NUCLEUS_STEP_PROGRESS_INTERVAL is a hard error before launch"
        } else {
            Assert-Fail "negative NUCLEUS_STEP_PROGRESS_INTERVAL is a hard error before launch" "exit=$code namesVar=$namesVar started=$started output=[$out]"
        }
    } finally {
        if ($null -eq $oldTimeout) { Remove-Item Env:NUCLEUS_STEP_TIMEOUT -ErrorAction SilentlyContinue } else { $env:NUCLEUS_STEP_TIMEOUT = $oldTimeout }  # check-suppress:suppression_doc: env var may not exist; Remove-Item on missing env is benign
        if ($null -eq $oldProgress) { Remove-Item Env:NUCLEUS_STEP_PROGRESS_INTERVAL -ErrorAction SilentlyContinue } else { $env:NUCLEUS_STEP_PROGRESS_INTERVAL = $oldProgress }  # check-suppress:suppression_doc: env var may not exist; Remove-Item on missing env is benign
        # check-suppress:suppression_doc: best-effort temp cleanup; path may already be gone
        Remove-Item -LiteralPath $driver -Force -ErrorAction SilentlyContinue
        # check-suppress:suppression_doc: best-effort temp cleanup; path may already be gone
        Remove-Item -LiteralPath $walkDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}

function Test-StepTimeoutDefaultIs600 {
    Initialize-StepState
    . $stepRunner

    $defaultVar = Get-Variable -Name StepTimeoutDefaultSeconds -Scope Script -ErrorAction SilentlyContinue
    $actual = if ($null -eq $defaultVar) { 'unset' } else { $defaultVar.Value }
    if ($actual -eq 600) {
        Assert-Pass "the default step timeout constant is 600"
    } else {
        Assert-Fail "the default step timeout constant is 600" "got '$actual'"
    }
}

function Test-RunnerAbortBeforeAnyStepStarted {
    $driver = Join-Path ([System.IO.Path]::GetTempPath()) "nucleus-step-runner-abort-$([System.IO.Path]::GetRandomFileName()).ps1"
    $walkDir = Join-Path ([System.IO.Path]::GetTempPath()) "nucleus-step-runner-abort-walk-$([System.IO.Path]::GetRandomFileName())"
    $null = New-Item -ItemType Directory -Path (Join-Path $walkDir 'src/scripts') -Force  # check-suppress:suppression_doc: New-Item returns DirectoryInfo, discarded
    $driverText = @'
param([string]$RepoRoot, [string]$WalkDir)
$ErrorActionPreference = 'Stop'
Set-Location $WalkDir
$FrameworkDir = Join-Path $RepoRoot 'src/scripts/lib'
. (Join-Path $FrameworkDir 'step-runner.ps1')
function Write-Message { Write-Output "msg: $args" }
function Write-ErrorMessage { Write-Output "err: $args" }
function Write-NucleusError { param([string]$Message) Write-Output "err: $Message" }
Read-Argument -Arguments @()
$script:FAIL_FAST = $false
$env:PARALLEL_JOBS = '1'
$env:NUCLEUS_STEP_PROGRESS_INTERVAL = '0'
function Save-FileListCache { throw "forced pre-launch failure" }
Register-Step -Id 'never-runs' -Number 1 -Name 'Never runs' -Action { param($Context) $true }
try {
    Invoke-StepPipeline
} catch {
    # The runner should exit itself on this path; catching means it leaked.
    Write-Output "leaked: $($_.Exception.Message)"
    exit 99
}
'@
    Set-Content -LiteralPath $driver -Value $driverText -Encoding utf8
    try {
        $pwshExe = Join-Path -Path $PSHOME -ChildPath $(if ($IsWindows) { 'pwsh.exe' } else { 'pwsh' })
        $run = Invoke-ChildPwsh -PwshPath $pwshExe -Arguments @('-NoLogo', '-NoProfile', '-NonInteractive', '-File', $driver, '-RepoRoot', $repoRoot, '-WalkDir', $walkDir)
        $out = $run.Out
        $code = $run.Code
        if ($code -eq 1 -and $out -match 'runner aborted before any step started' -and $out -match 'forced pre-launch failure') {
            Assert-Pass "runner abort before any step started reports diagnostic"
        } else {
            Assert-Fail "runner abort before any step started reports diagnostic" "exit=$code output=[$out]"
        }
    } finally {
        Remove-Item -LiteralPath $driver -Force -ErrorAction SilentlyContinue  # check-suppress:suppression_doc: best-effort temp cleanup; path may already be gone
        Remove-Item -LiteralPath $walkDir -Recurse -Force -ErrorAction SilentlyContinue  # check-suppress:suppression_doc: best-effort temp cleanup; path may already be gone
    }
}

# ---- Tool manifests: per-step prerequisite declaration ----

function Test-RegisterStepToolManifest-StoresManifest {
    Initialize-StepState
    . $stepRunner

    Register-Step -Id 'lint' -Number 1 -Name 'Lint' -Action { $true }
    Register-Step -Id 'registry' -Number 2 -Name 'Registry' -Action { $true }
    Register-StepToolManifest -Id 'lint' -Tool 'jq yq'

    $lintTools = $script:StepTools[0]
    $registryTools = $script:StepTools[1]
    if ($lintTools -eq 'jq yq' -and $registryTools -eq '') {
        Assert-Pass "Register-StepToolManifest stores tools on the named step and leaves others empty"
    } else {
        Assert-Fail "Register-StepToolManifest stores tools" "got lint='$lintTools' registry='$registryTools'"
    }
}

function Test-RegisterStepToolManifest-UnknownId {
    Initialize-StepState
    . $stepRunner

    Register-Step -Id 'lint' -Number 1 -Name 'Lint' -Action { $true }
    $threw = $false
    $message = ''
    try {
        Register-StepToolManifest -Id 'no-such-step' -Tool 'jq'
    } catch {
        $threw = $true
        $message = $_.Exception.Message
    }
    if ($threw -and $message -match 'unknown step id') {
        Assert-Pass "Register-StepToolManifest rejects an unknown step id"
    } else {
        Assert-Fail "Register-StepToolManifest unknown id" "threw=$threw message='$message'"
    }
}

function Test-RegisterStep-ToolsDefaultEmpty {
    Initialize-StepState
    . $stepRunner

    Register-Step -Id 'lint' -Number 1 -Name 'Lint' -Action { $true }

    if ($script:StepTools.Count -eq 1 -and $script:StepTools[0] -eq '') {
        Assert-Pass "Register-Step appends an empty tool declaration so indices stay aligned"
    } else {
        Assert-Fail "Register-Step tool default" "got count=$($script:StepTools.Count) value='$($script:StepTools[0])'"
    }
}

Test-SaveFileListCache-NoPathBeyondSymlink
Test-PipelineLiveProgressReportsFinishedAndHeartbeat
Test-RegisterStepToolManifest-StoresManifest
Test-RegisterStepToolManifest-UnknownId
Test-RegisterStep-ToolsDefaultEmpty
Test-PipelineTimeoutFailsStepWith124
Test-PipelineTimeoutRejectsNonNumeric
Test-PipelineTimeoutZeroDisablesBound
Test-PipelineProgressIntervalRejectsNonNumeric
Test-PipelineProgressIntervalRejectsNegative
Test-StepTimeoutDefaultIs600
Test-RunnerAbortBeforeAnyStepStarted

Write-Output "`n--- Step-runner PS1 unit tests: $($script:passCount) passed, $($script:failCount) failed ---"
Write-Output ""

exit $script:failCount
