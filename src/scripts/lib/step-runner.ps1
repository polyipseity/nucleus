#Requires -Version 7.4
# Framework library for check and test orchestrators (PowerShell).
# Provides step registration, execution, timing, and aggregation.
# Sourced by check-lib.ps1 and test-lib.ps1.

Set-StrictMode -Version Latest

. (Join-Path $PSScriptRoot "deny-list.ps1")

# WHY: FORCE_COLOR/CLICOLOR_FORCE force on, NO_COLOR forces off,
# otherwise VT support + not redirected. Never mutates $PSStyle.OutputRendering.
$script:NucColorOn = $false
if ($env:NO_COLOR -and $env:NO_COLOR.Length -gt 0) {
  $script:NucColorOn = $false
} elseif (($env:FORCE_COLOR -and $env:FORCE_COLOR -ne '0') -or ($env:CLICOLOR_FORCE -and $env:CLICOLOR_FORCE.Length -gt 0)) {
  $script:NucColorOn = $true
} elseif ($Host.UI.SupportsVirtualTerminal -and -not [Console]::IsOutputRedirected) {
  $script:NucColorOn = $true
}
if ($script:NucColorOn) {
  $script:NucStyleBold = $PSStyle.Bold
  $script:NucStyleDim = $PSStyle.Dim
  $script:NucStyleCyan = $PSStyle.Foreground.Cyan
  $script:NucStyleGreen = $PSStyle.Foreground.Green
  $script:NucStyleRed = $PSStyle.Foreground.Red
  $script:NucStyleYellow = $PSStyle.Foreground.Yellow
  $script:NucStyleReset = $PSStyle.Reset
} else {
  $script:NucStyleBold = ''
  $script:NucStyleDim = ''
  $script:NucStyleCyan = ''
  $script:NucStyleGreen = ''
  $script:NucStyleRed = ''
  $script:NucStyleYellow = ''
  $script:NucStyleReset = ''
}

$script:StepIds = [System.Collections.Generic.List[string]]::new()
$script:StepNumbers = [System.Collections.Generic.List[int]]::new()
$script:StepNames = [System.Collections.Generic.List[string]]::new()
# WHY: actions are stored as [scriptblock], not text closures. A runspace does
# not inherit the caller's function scope, so a closure over the lib's Write-*
# helpers silently fails ("not recognized"). The pipeline rebuilds the action via
# [scriptblock]::Create($Action.ToString()) inside the runspace's own scope after
# dot-sourcing the lib, so helpers resolve.
$script:StepActions = [System.Collections.Generic.List[scriptblock]]::new()
# Applicability declared at registration. The runner renders every step as ran,
# `not applicable (<reason>)`, or `not-selected`; a step file never probes its own
# prerequisites.
$script:StepPlatforms = [System.Collections.Generic.List[string]]::new()
$script:StepModes = [System.Collections.Generic.List[string]]::new()
$script:StepRequires = [System.Collections.Generic.List[string]]::new()
# External tools a step invokes. Test-Prerequisite asserts only the tools of steps
# that will actually run, so a path-scoped or --only-steps run never demands a
# tool its selected steps do not use.
$script:StepTools = [System.Collections.Generic.List[string]]::new()
# A step may declare its own bound; 0 means use the pipeline default.
$script:StepTimeouts = [System.Collections.Generic.List[int]]::new()
$script:StepLibPath = $null
$script:OnlySteps = @()
$script:NotRunStates = @{}
$script:StepTimeoutDefaultSeconds = 600

function Format-StepDuration {
  param(
    [Parameter(Mandatory)]
    [long]$Milliseconds
  )
  return ('{0:F3} s' -f ($Milliseconds / 1000.0))
}

function Register-Step {
  param(
    [Parameter(Mandatory)]
    [string]$Id,
    [int]$Number = 0,
    [Parameter(Mandatory)]
    [string]$Name,
    # posix = macOS and NixOS only; windows = Windows only; any = everywhere.
    [string]$Platform = 'any',
    # scoped = run with positional file args; full = whole-repo run; any = both.
    [string]$Mode = 'any',
    # none, nix, network, sops-machine-key, deployed-host.
    [string]$Requires = 'none',
    # Whole seconds; 0 inherits NUCLEUS_STEP_TIMEOUT.
    [int]$TimeoutSeconds = 0,
    [Parameter(Mandatory)]
    [scriptblock]$Action
  )

  if ($Platform -notin @('any', 'posix', 'windows')) {
    throw "Register-Step: unknown platform token '$Platform' (expected posix|windows|any)"
  }
  if ($Mode -notin @('any', 'full', 'scoped')) {
    throw "Register-Step: unknown mode token '$Mode' (expected any|full|scoped)"
  }
  if ($Requires -notin @('none', 'nix', 'network', 'sops-machine-key', 'deployed-host')) {
    throw "Register-Step: unknown requires token '$Requires' (expected none|nix|network|sops-machine-key|deployed-host)"
  }

  if ([string]::IsNullOrEmpty($Id)) {
    throw "Step ID must not be empty"
  }

  if ($Id -match '\d') {
    throw "Step ID '$Id' contains forbidden digit"
  }

  if ($script:StepIds -contains $Id) {
    throw "Duplicate step ID '$Id'"
  }

  # Number 0 is a sentinel: derive it from the registering file's NN- prefix.
  # $MyInvocation.PSCommandPath (not $PSCommandPath) is the caller's step file.
  if ($Number -eq 0) {
    $registeringFile = $MyInvocation.PSCommandPath
    if ((Split-Path -Leaf $registeringFile) -notmatch '^(\d{2})-') {
      throw "Register-Step: cannot derive step number from '$registeringFile' (expected NN- prefix); pass -Number explicitly"
    }
    $Number = [int]$Matches[1]
  }

  if ($Number -lt 1) {
    throw "Step number must be a positive integer, got $Number"
  }

  if ($script:StepNumbers -contains $Number) {
    throw "Duplicate step number $Number"
  }

  $script:StepIds.Add($Id)
  $script:StepNumbers.Add($Number)
  $script:StepNames.Add($Name)
  $script:StepActions.Add($Action)
  $script:StepPlatforms.Add($Platform)
  $script:StepModes.Add($Mode)
  $script:StepRequires.Add($Requires)
  $script:StepTools.Add('')
  $script:StepTimeouts.Add($TimeoutSeconds)
}

function Register-StepToolManifest {
  <#
  .SYNOPSIS
    Declares the external commands a registered step invokes.
  .DESCRIPTION
    Test-Prerequisite requires exactly these tools, so a tool missing from the
    declaration surfaces on the run that needs it while a tool belonging to an
    unselected step is never demanded.
  .PARAMETER Id
    Registered step id.
  .PARAMETER Tool
    Space-separated external command names.
  #>
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)]
    [string]$Id,
    [AllowEmptyString()]
    [string]$Tool = ''
  )
  $index = $script:StepIds.IndexOf($Id)
  if ($index -lt 0) {
    throw "Register-StepToolManifest: unknown step id '$Id'"
  }
  $script:StepTools[$index] = $Tool
}

# ref: step-runner.instructions.md -- declared applicability replaces step-level skipping

function Test-StepPlatformApplicable {
  param(
    [Parameter(Mandatory)]
    [string]$Platform
  )
  switch ($Platform) {
    'any' { $true }
    'posix' { -not $IsWindows }
    'windows' { [bool]$IsWindows }
  }
}

# WHY: $script:HAS_ARGS is the runner's scoped/full determination (positional args
# or --scoped vs --full), not the raw positional count, so a --scoped run is a
# scoped run even without paths.
function Test-StepModeApplicable {
  param(
    [Parameter(Mandatory)]
    [string]$Mode
  )
  switch ($Mode) {
    'any' { $true }
    'scoped' { [bool]$script:HAS_ARGS }
    'full' { -not $script:HAS_ARGS }
  }
}

function Test-StepPrerequisite {
  param(
    [Parameter(Mandatory)]
    [string]$Requires
  )
  switch ($Requires) {
    'none' { $true }
    'nix' {
      # check-suppress:suppression_doc: probe -- an absent nix means the prerequisite is unmet, not an error
      $null -ne (Get-Command -Name 'nix' -ErrorAction SilentlyContinue)
    }
    'network' { [bool]$script:ONLINE }
    'sops-machine-key' {
      # Mirrors nucleus_machine_age_key_path in lib.sh: CI and tests point at a
      # throwaway key, production never sets this variable.
      if (-not [string]::IsNullOrWhiteSpace($env:NUCLEUS_MACHINE_AGE_KEY_FILE)) {
        return (Test-Path -LiteralPath $env:NUCLEUS_MACHINE_AGE_KEY_FILE -PathType Leaf)
      }
      # System-root machine age key, mirroring sops.age.keyFile in
      # src/modules/secrets.nix. Get-Secret.ps1 declares the Windows form of the
      # same path, so the three forms below are the declared nucleus system roots.
      $machineAgeKeyPath = if ($IsWindows) {
        if ([string]::IsNullOrWhiteSpace($env:ProgramData)) { $null } else { Join-Path -Path $env:ProgramData -ChildPath 'nucleus\sops\age\machine.txt' }
      } elseif ($IsMacOS) {
        '/Library/Application Support/nucleus/sops/age/machine.txt'
      } else {
        '/var/lib/nucleus/sops/age/machine.txt'
      }
      $machineAgeKeyPath -and (Test-Path -LiteralPath $machineAgeKeyPath -PathType Leaf)
    }
    'deployed-host' {
      # The deployed-symlink manifest is written at activation under the nucleus
      # USER root, mirroring POSIX derive_nucleus_user_root.
      $userRoot = if ($IsWindows) {
        if ([string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) { $null } else { Join-Path -Path $env:LOCALAPPDATA -ChildPath 'nucleus' }
      } elseif ($IsMacOS) {
        Join-Path -Path $HOME -ChildPath 'Library/Application Support/nucleus'
      } else {
        Join-Path -Path $HOME -ChildPath '.local/share/nucleus'
      }
      $userRoot -and (Test-Path -LiteralPath (Join-Path -Path $userRoot -ChildPath 'method1-symlink-manifest.txt'))
    }
  }
}

# The printed state of a step that does not run, or $null when it runs.
# Selection wins over the declarations: an unselected step is not reported as
# not-applicable.
function Get-StepRunState {
  param(
    [Parameter(Mandatory)]
    [string]$Id,
    [Parameter(Mandatory)]
    [string]$Platform,
    [Parameter(Mandatory)]
    [string]$Mode,
    [Parameter(Mandatory)]
    [string]$Requires
  )
  if ($script:OnlySteps.Count -gt 0 -and $script:OnlySteps -notcontains $Id) {
    return 'not-selected'
  }
  if (-not (Test-StepPlatformApplicable -Platform $Platform)) {
    return "not applicable (platform: $Platform)"
  }
  if (-not (Test-StepModeApplicable -Mode $Mode)) {
    return "not applicable (mode: $Mode)"
  }
  if (-not (Test-StepPrerequisite -Requires $Requires)) {
    return "not applicable (requires: $Requires)"
  }
  return $null
}

# Split, trim, dedupe, and validate a comma-separated --only-steps value.
# WHY: an unknown id is a hard error; a typo would otherwise narrow the run to
# nothing and report success.
function Get-StepSelection {
  param(
    [string]$Value
  )
  $ids = [System.Collections.Generic.List[string]]::new()
  if ($Value) {
    foreach ($part in ($Value -split ',')) {
      $id = $part.Trim()
      if ($id -and -not $ids.Contains($id)) { $ids.Add($id) }
    }
  }
  foreach ($id in $ids) {
    if ($script:StepIds -notcontains $id) {
      throw "unknown step id '$id' in --only-steps (known: $($script:StepIds -join ', '))"
    }
  }
  return $ids.ToArray()
}

# WHY: the orchestrator lib (check-lib.ps1 / test-lib.ps1) sets this so the
# runspace can dot-source the same helpers the steps depend on.
function Set-StepLibPath {
  [CmdletBinding(SupportsShouldProcess)]
  param([Parameter(Mandatory)][string]$Path)
  if ($PSCmdlet.ShouldProcess('step lib path', 'Set')) {
    $script:StepLibPath = $Path
  }
}

# Prefers $Context.StepNumber (set by Invoke-StepPipeline per runspace step),
# because $MyInvocation.PSCommandPath is EMPTY inside a runspace: the step
# action is an in-memory scriptblock, not a file. Falls back to the filename
# prefix only on the main thread, where $MyInvocation.PSCommandPath is populated.
function Get-StepNumber {
  param(
    # WHY: the step context carries StepNumber. A direct invocation that passes no
    # Context falls back to the registering file's NN- prefix below.
    [PSObject]$Context
  )
  $ctx = $Context
  if (-not $ctx) {
    $callerCtx = Get-Variable -Name Context -Scope 1 -ErrorAction SilentlyContinue  # check-suppress:suppression_doc: Scope-1 fallback when no explicit Context passed; variable may not exist
    if ($callerCtx) { $ctx = $callerCtx.Value }
  }
  if ($ctx -and $ctx.StepNumber) {
    return [int]$ctx.StepNumber
  }
  [int]((Split-Path -Leaf $MyInvocation.PSCommandPath) -replace '^(\d{2})-.*', '$1')
}

$script:WaveTmpDir = $null

function Initialize-WaveTempDir {
  $script:WaveTmpDir = Join-Path ([System.IO.Path]::GetTempPath()) "nucleus-wave-$([System.IO.Path]::GetRandomFileName())"
  # WHY: create-if-missing is atomic enough here; a concurrent creator is benign because the directory is shared temp state.
  $null = New-Item -ItemType Directory -Path $script:WaveTmpDir -Force  # check-suppress:suppression_doc: New-Item returns DirectoryInfo, discarded
  Register-EngineEvent -SourceIdentifier PowerShell.Exiting -Action { Remove-WaveTempDir } > $null
}

function Save-WaveStepOutput {
  [CmdletBinding(SupportsShouldProcess)]
  param()
  # WHY: CI exports NUCLEUS_STEP_OUTPUT_DIR at job scope so the artifact upload
  # step can collect per-step output after the run. This function writes into
  # that directory by design; nested fixture runners must clear the variable in
  # their child environment so they never overwrite the real snapshot.
  $outputDir = $env:NUCLEUS_STEP_OUTPUT_DIR
  if ([string]::IsNullOrWhiteSpace($outputDir)) { return }
  if (-not $script:WaveTmpDir -or -not (Test-Path -LiteralPath $script:WaveTmpDir)) { return }
  try {
    $null = New-Item -ItemType Directory -Path $outputDir -Force  # check-suppress:suppression_doc: New-Item returns DirectoryInfo, discarded
    Get-ChildItem -LiteralPath $script:WaveTmpDir -File -ErrorAction SilentlyContinue | Where-Object { $_.Name -like 'step-*' -or $_.Name -eq 'pipeline.wall_ms' } | ForEach-Object {
      Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $outputDir $_.Name) -Force -ErrorAction SilentlyContinue  # check-suppress:suppression_doc: best-effort artifact preservation; copy failure must not mask run result
    }
  } catch {
    [Console]::Error.WriteLine("warning: failed to preserve step output to ${outputDir}: $($_.Exception.Message)")
  }
}

function Remove-WaveTempDir {
  [CmdletBinding(SupportsShouldProcess)]
  param()
  if ($script:WaveTmpDir -and (Test-Path $script:WaveTmpDir)) {
    Save-WaveStepOutput
    # check-suppress:suppression_doc: best-effort temp-dir cleanup at exit; dir may already be gone.
    Remove-Item -Path $script:WaveTmpDir -Recurse -Force -ErrorAction SilentlyContinue
  }
}

function Read-Argument {
  param([string[]]$Arguments)
  $script:FAIL_FAST = $false
  $script:ONLINE = $false
  $script:SCOPED = $false
  $script:FULL = $false
  $script:OnlySteps = @()
  $script:VerboseIds = @()
  $script:positionalArgs = @()

  $i = 0
  while ($i -lt $Arguments.Count) {
    switch -Regex ($Arguments[$i]) {
      '^-h$|^--help$' {
        & $script:usageAction
        exit 0
        break
      }
      '^--fail-fast$' {
        $script:FAIL_FAST = $true
        break
      }
      '^--no-fail-fast$' {
        $script:FAIL_FAST = $false
        break
      }
      '^--scoped$' {
        $script:SCOPED = $true
        break
      }
      '^--full$' {
        $script:FULL = $true
        break
      }
      '^--online$' {
        $script:ONLINE = $true
        break
      }
      '^--verbose$' {
        $script:VerboseIds = @('*')
        break
      }
      '^--verbose=(.*)$' {
        $script:VerboseIds = @()
        $value = $Matches[1]
        if ($value) {
          $ids = $value -split ','
          foreach ($id in $ids) {
            $id = $id.Trim()
            if ($id -and $script:VerboseIds -notcontains $id) {
              $script:VerboseIds += $id
            }
          }
        }
        break
      }
      '^--no-verbose$' {
        $script:VerboseIds = @()
        break
      }
      '^--only-steps=(.*)$' {
        $script:OnlySteps = @(Get-StepSelection -Value $Matches[1])
        break
      }
      '^-.*' {
        Write-ErrorMessage "unsupported argument '$($Arguments[$i])'"
        & $script:usageAction
        exit 1
        break
      }
      default {
        $script:positionalArgs = $Arguments[$i..($Arguments.Count - 1)]
        break
      }
    }
    $i++
  }

  if ($script:SCOPED -and $script:FULL) {
    Write-ErrorMessage "cannot specify both --scoped and --full"
    & $script:usageAction
    exit 1
  }

  $script:HAS_ARGS = $script:positionalArgs.Count -gt 0
  if ($script:SCOPED) { $script:HAS_ARGS = $true }
  if ($script:FULL) { $script:HAS_ARGS = $false }

  # Group positional args by extension (matching POSIX Read-Argument behavior).
  $script:SH_FILES = @()
  $script:PS1_FILES = @()
  $script:PKR_FILES = @()
  $script:NIX_FILES = @()
  if ($script:HAS_ARGS) {
    foreach ($_f in $script:positionalArgs) {
      if ($_f -like '*.sh') { $script:SH_FILES += $_f }
      elseif ($_f -like '*.ps1') { $script:PS1_FILES += $_f }
      elseif ($_f -like '*.pkr.hcl') { $script:PKR_FILES += $_f }
      elseif ($_f -like '*.nix') { $script:NIX_FILES += $_f }
    }
  }

  if (Get-Command Write-BundleFreshnessNotice -ErrorAction SilentlyContinue) { # check-suppress:suppression_doc: notice helper is optional when the freshness lib is not sourced by the caller
    Write-BundleFreshnessNotice
  }
}

function Save-FileListCache {
  $script:CachedNixFiles = Get-ChildItem -Recurse -Filter '*.nix' | Where-Object { $_.FullName -notmatch '[/\\]vendor[/\\]' } | Sort-Object Name | Select-GitIgnored  # ref: allow-and-deny-lists.instructions.md#B7 -- structural invariant; gitignore filter applied on top
  # WHY two -Filter calls rather than -Include: -Include makes -Recurse follow
  # directory symlinks, so the walk descends the tests/fixtures/user-registry link
  # into src/users/default and yields every file there a second time under a
  # pathspec git check-ignore rejects as beyond a symbolic link. The bash twin
  # reaches the same result through find, which does not follow symlinks.
  # WHY one enumeration: the shell twin's cache_file_lists takes yml and yaml in
  #   one find, and concatenating two Get-ChildItem results makes an empty side
  #   a $null that Where-Object trips over under StrictMode.
  $script:CachedYamlFiles = Get-ChildItem -Recurse | Where-Object { $_.Extension -in '.yml', '.yaml' } | Where-Object { $_.FullName -notmatch '[/\\]vendor[/\\]' } | Sort-Object Name | Select-GitIgnored  # ref: allow-and-deny-lists.instructions.md#B7 -- structural invariant; gitignore filter applied on top
  $script:CachedJsonFiles = Get-ChildItem -Path 'src' -Recurse -Filter '*.json' | Where-Object { $_.Name -notmatch '\.schema\.json$' -and $_.FullName -notmatch '[/\\]vendor[/\\]' } | Sort-Object Name | Select-GitIgnored  # ref: allow-and-deny-lists.instructions.md#A7,#B7 -- schema files are meta; vendor is structural invariant; gitignore filter applied on top
  $script:CachedShellFiles = Get-ChildItem -Path 'src/scripts' -Recurse -Filter '*.sh' | Sort-Object Name | Select-GitIgnored
}

# WHY: the body owns the pipeline's top-level try/catch. Its outcomes are
# reported through -ExitCode, and this wrapper sets the process exit after the
# catch can no longer intercept control flow. [Environment]::Exit is the
# process-level boundary here: a plain exit inside a dot-sourced function does
# not reliably set the child process code on the Windows CI runtime. Both this
# wrapper and Format-StepSummary clean up explicitly before exiting.
function Invoke-StepPipeline {
  $pipelineExitCode = 0
  Invoke-StepPipelineBody -ExitCode ([ref]$pipelineExitCode)
  if ($pipelineExitCode -ne 0) {
    Remove-WaveTempDir
    [Environment]::Exit($pipelineExitCode)
  }
}

function Invoke-StepPipelineBody {
  param(
    [Parameter(Mandatory)]
    [ref]$ExitCode
  )
  $startedSteps = 0
  try {
  Initialize-WaveTempDir
  Save-FileListCache

  # Build the shared context object once; every step receives it explicitly as
  # its first parameter so no step reads enclosing $script: scope. Runspaces do
  # not inherit the caller's scope, so ambient $script: reads silently break.
  $contextObject = [PSCustomObject]@{
    HasArgs           = $script:HAS_ARGS
    RepoRoot          = $RepoRoot
    WaveTmpDir        = $script:WaveTmpDir
    FailFast          = $script:FAIL_FAST
    Online            = $script:ONLINE
    ShFiles           = $script:SH_FILES
    Ps1Files          = $script:PS1_FILES
    PkrFiles          = $script:PKR_FILES
    NixFiles          = $script:NIX_FILES
    CachedShellFiles  = $script:CachedShellFiles
    CachedYamlFiles   = $script:CachedYamlFiles
    CachedJsonFiles   = $script:CachedJsonFiles
    CachedNixFiles    = $script:CachedNixFiles
    VerboseIds         = $script:VerboseIds
    PositionalArgs    = $script:positionalArgs
    StepNumber        = 0
    StepId            = $null
  }

  $maxJobs = if ($env:PARALLEL_JOBS) { [int]$env:PARALLEL_JOBS } else { [Environment]::ProcessorCount }
  if ($maxJobs -lt 1) { $maxJobs = 1 }

  $pipelineStart = [System.Diagnostics.Stopwatch]::StartNew()
  $pendingIndices = [System.Collections.Generic.List[int]]::new()
  $spawnedNumbers = [System.Collections.Generic.List[int]]::new()

  $progressSeconds = 15
  if ($env:NUCLEUS_STEP_PROGRESS_INTERVAL) {
    $parsedProgress = 0
    if (-not [int]::TryParse($env:NUCLEUS_STEP_PROGRESS_INTERVAL, [ref]$parsedProgress) -or $parsedProgress -lt 0) {
      Write-NucleusError ("NUCLEUS_STEP_PROGRESS_INTERVAL must be whole seconds (got '{0}')" -f $env:NUCLEUS_STEP_PROGRESS_INTERVAL)
      $ExitCode.Value = 2
      return
    }
    $progressSeconds = $parsedProgress
  }

  $stepTimeoutSeconds = $script:StepTimeoutDefaultSeconds
  if ($env:NUCLEUS_STEP_TIMEOUT) {
    $parsedTimeout = 0
    if (-not [int]::TryParse($env:NUCLEUS_STEP_TIMEOUT, [ref]$parsedTimeout) -or $parsedTimeout -lt 0) {
      Write-NucleusError ("NUCLEUS_STEP_TIMEOUT must be whole seconds (got '{0}')" -f $env:NUCLEUS_STEP_TIMEOUT)
      $ExitCode.Value = 2
      return
    }
    $stepTimeoutSeconds = $parsedTimeout
  }

  for ($i = 0; $i -lt $script:StepActions.Count; $i++) {
    $id = $script:StepIds[$i]
    $n = $script:StepNumbers[$i]
    $name = $script:StepNames[$i]

    $state = Get-StepRunState -Id $id -Platform $script:StepPlatforms[$i] -Mode $script:StepModes[$i] -Requires $script:StepRequires[$i]
    if ($state) {
      $script:NotRunStates[$n] = $state
      # The F3 header with the state appended, and nothing else.
      "$($script:NucStyleBold)$($script:NucStyleCyan)`n=== [$n] $name === $state$($script:NucStyleReset)" | Write-Output
    } else {
      $null = $pendingIndices.Add($i)  # check-suppress:suppression_doc: List.Add return discarded; mutation is the side effect
    }
  }

  # Only applicable, selected steps count toward the run progress.
  $totalSteps = $pendingIndices.Count

  # Work queue: keep up to $maxJobs runspaces running and launch the next
  # pending step the moment a slot frees, instead of waiting out a batch.
  $pos = 0
  $stopLaunching = $false
  $failFastNumbers = [System.Collections.Generic.HashSet[int]]::new()
  $runspaceFailedNumbers = [System.Collections.Generic.HashSet[int]]::new()
  $active = [System.Collections.Generic.List[hashtable]]::new()

  while ($true) {
    while (-not $stopLaunching -and $active.Count -lt $maxJobs -and $pos -lt $pendingIndices.Count) {
      $i = $pendingIndices[$pos]
      $pos++
      $n = $script:StepNumbers[$i]
      $name = $script:StepNames[$i]
      $action = $script:StepActions[$i]
      # WHY: the runspace body rebuilds the action as a scriptblock via
      # [scriptblock]::Create($ActionText). $Action is a [scriptblock] stored by
      # Register-Step; .ToString() recovers the source text for re-creation.
      $actionText = $action.ToString()

      # WHY: each runspace must get its OWN InitialSessionState. The default
      # InitialSessionState is shared process-wide; parallel runspaces autoloading
      # core modules into it race and corrupt the shared command table ("An item
      # with the same key has already been added"), which silently kills runspaces.
      # WHY: the runspace body must NOT call Join-Path (or any cmdlet that autoloads
      # Microsoft.PowerShell.Management) during parallel startup: 14 runspaces
      # autoloading it into fresh ISS instances at once races and kills them, so
      # per-step temp paths are built by string concatenation.
      $iss = [System.Management.Automation.Runspaces.InitialSessionState]::CreateDefault()
      $ps = [System.Management.Automation.PowerShell]::Create($iss)

      # WHY: dot-source the framework lib SYNCHRONOUSLY in the main thread (before
      # BeginInvoke). 14 runspaces dot-sourcing it in parallel corrupt the shared
      # module and command state and die silently during the dot-source, while the
      # step itself still runs in parallel through BeginInvoke.
      $setup = {
        param($LibPath)
        if ($LibPath -and (Test-Path -LiteralPath $LibPath)) {
          # WHY: check-lib.ps1 / test-lib.ps1 expect $FrameworkDir and $RepoRoot in
          # their scope. A runspace does not inherit the caller's scope, so both
          # are derived from the lib path here.
          # $LibPath = <RepoRoot>/src/scripts/{checks,tests}/<lib>.ps1
          #   Split-Path x2 -> <RepoRoot>/src/scripts ; join 'lib' -> FrameworkDir
          #   Split-Path x4 -> <RepoRoot>
          $FrameworkDir = Join-Path (Split-Path -Parent (Split-Path -Parent $LibPath)) 'lib'
          $RepoRoot = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $LibPath))
          # WHY: $RepoRoot is consumed by the dot-sourced lib (test-lib.ps1 /
          # check-lib.ps1 read it for module paths) via shared dot-source scope.
          # PSSA cannot see the cross-scope read, so reference it here to avoid a
          # false PSUseDeclaredVarsMoreThanAssignments warning.
          $null = $RepoRoot  # check-suppress:suppression_doc: cross-scope read by dot-sourced lib; PSSA cannot track it
          # WHY: $PSScriptRoot is empty inside a runspace, so step-runner.ps1's own
          # deny-list.ps1 dot-source silently fails. Load it explicitly from the
          # lib dir so Select-GitIgnored and friends reach the step body.
          . (Join-Path $FrameworkDir 'deny-list.ps1')
          . $LibPath
        }
      }
      # check-suppress:suppression_doc: AddScript/AddParameters return the pipeline for chaining; discarded
      $null = $ps.AddScript($setup).AddParameters(@{
        LibPath = $script:StepLibPath
      })
      $null = $ps.Invoke()  # check-suppress:suppression_doc: Invoke runs setup synchronously; output discarded

      # WHY: clone the shared context per step so StepNumber reflects THIS step, and
      # $MyInvocation.PSCommandPath is empty inside a runspace so the
      # filename-derived fallback is unavailable.
      $stepContext = $contextObject.PSObject.Copy()
      $stepContext.StepNumber = $n
      $stepContext.StepId = $id

      $null = $ps.AddScript({  # check-suppress:suppression_doc: AddScript returns the pipeline for chaining; discarded
        param($Number, $Name, $ActionText, $Context, $WaveTmpDir, $FAIL_FAST, $Dim, $Reset)

        # WHY: the framework lib was already dot-sourced synchronously (see $setup
        # above), so this runs the step action only. The step context goes to
        # script scope because Get-StepNumber cannot see this scriptblock's
        # $Context parameter.
        $script:Context = $Context
        $stepStart = [System.Diagnostics.Stopwatch]::StartNew()
        $outFile = "$WaveTmpDir/step-$Number.out"
        "`n=== [$Number] $Name ===" | Out-File -FilePath $outFile -Encoding utf8
        $Name | Out-File -FilePath "$WaveTmpDir/step-$Number.name" -Encoding utf8 -NoNewline
        [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds().ToString() | Out-File -FilePath "$WaveTmpDir/step-$Number.start" -Encoding utf8 -NoNewline

        $exitCode = 0
        try {
          # WHY: create the action scriptblock in THIS scope (after the lib was
          # dot-sourced) so its Write-* calls resolve to the lib helpers, not the
          # absent main-session function table.
          $stepBlock = [scriptblock]::Create($ActionText)
          # WHY: stream each object into step-N.out as the action emits it. A
          # timeout Stop() ends the runspace before a post-action write could
          # run, which silently dropped output the step had already produced.
          $isVerbose = $Context.VerboseIds -contains '*' -or $Context.VerboseIds -contains $Context.StepId
          $stepOutput = & $stepBlock $Context 2>&1 | ForEach-Object {
            $line = $_
            $text = if ($line -is [System.Management.Automation.ErrorRecord]) { $line.ToString() } else { "$line" }
            Add-Content -Path $outFile -Value $text
            if ($isVerbose) {
              Write-Error ("{0}[step {1,2}]{2} {3}" -f $Dim, $Number, $Reset, $text)
            }
            $line
          }
          $status = @($stepOutput)[-1]
          if ($status -eq $false) { $exitCode = 1 }
        } catch {
          $exitCode = 1
          "$_" | Out-File -FilePath $outFile -Encoding utf8 -Append
        }

        "$exitCode" | Out-File -FilePath "$WaveTmpDir/step-$Number.exit" -Encoding utf8 -NoNewline
        $stepStart.Stop()
        "$($stepStart.ElapsedMilliseconds)" | Out-File -FilePath "$WaveTmpDir/step-$Number.time" -Encoding utf8 -NoNewline

        if ($exitCode -ne 0 -and $FAIL_FAST) {
          exit $exitCode
        }
      }).AddParameters(@{
        Number     = $n
        Name       = $name
        ActionText = $actionText
        Context    = $stepContext
        WaveTmpDir = $script:WaveTmpDir
        FAIL_FAST  = $script:FAIL_FAST
        Dim        = $script:NucStyleDim
        Reset      = $script:NucStyleReset
      })
      $handle = $ps.BeginInvoke()
      # A step may declare a longer bound than the pipeline default; 0 means inherit.
      $stepTimeout = if ($script:StepTimeouts[$i] -gt 0) { $script:StepTimeouts[$i] } else { $stepTimeoutSeconds }
      $deadlineMs = 0
      if ($stepTimeout -gt 0) {
        $deadlineMs = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() + ([int64]$stepTimeout * 1000)
      }
      $null = $active.Add(@{ PowerShell = $ps; AsyncResult = $handle; Number = $n; DeadlineMs = $deadlineMs; TimeoutSeconds = $stepTimeout })  # check-suppress:suppression_doc: List.Add return discarded; mutation is the side effect
      $startedSteps++
      $null = $spawnedNumbers.Add($n)  # check-suppress:suppression_doc: List.Add return discarded; mutation is the side effect
      Write-Output ("$($script:NucStyleDim)[{0}/{1}] step {2} {3} started$($script:NucStyleReset)" -f $startedSteps, $totalSteps, $n, $name)
    }

    if ($active.Count -eq 0) { break }

    # Block until the next step finishes, then drain every finished one in
    # launch order so the fail-fast report keeps that order. The bounded wait
    # wakes the loop for the heartbeat and for step timeouts.
    $waitHandles = [System.Threading.WaitHandle[]]::new($active.Count)
    for ($k = 0; $k -lt $active.Count; $k++) {
      $waitHandles[$k] = $active[$k].AsyncResult.AsyncWaitHandle
    }
    $waitMs = -1
    $nowMs = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
    if ($progressSeconds -gt 0) { $waitMs = $progressSeconds * 1000 }
    foreach ($rs in $active) {
      if ($rs.DeadlineMs -gt 0) {
        $remaining = [int]([Math]::Max(0, $rs.DeadlineMs - $nowMs))
        if ($waitMs -lt 0 -or $remaining -lt $waitMs) { $waitMs = $remaining }
      }
    }
    $waitIndex = if ($waitMs -ge 0) {
      [System.Threading.WaitHandle]::WaitAny($waitHandles, $waitMs)
    } else {
      [System.Threading.WaitHandle]::WaitAny($waitHandles)
    }
    if ($waitIndex -eq [System.Threading.WaitHandle]::WaitTimeout) {
      $nowMs = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
      $timedOut = @($active | Where-Object { $_.DeadlineMs -gt 0 -and $nowMs -ge $_.DeadlineMs })
      if ($timedOut.Count -gt 0) {
        for ($k = 0; $k -lt $active.Count;) {
          $rs = $active[$k]
          $isTimedOut = $rs.DeadlineMs -gt 0 -and $nowMs -ge $rs.DeadlineMs
          if (-not $isTimedOut) { $k++; continue }
          $null = $rs.PowerShell.Stop()  # check-suppress:suppression_doc: Stop() requests runspace termination; the timeout answer is authoritative and Stop() must not change it
          $outFile = Join-Path $script:WaveTmpDir ("step-{0}.out" -f $rs.Number)
          $exitFile = Join-Path $script:WaveTmpDir ("step-{0}.exit" -f $rs.Number)
          $timeFile = Join-Path $script:WaveTmpDir ("step-{0}.time" -f $rs.Number)
          $boundSeconds = $rs.TimeoutSeconds
          $msg = "step $($rs.Number) exceeded its ${boundSeconds}s timeout"
          Add-Content -Path $outFile -Value $msg -Encoding utf8
          "124" | Out-File -FilePath $exitFile -Encoding utf8 -NoNewline
          if (-not (Test-Path -LiteralPath $timeFile)) {
            "$($boundSeconds * 1000)" | Out-File -FilePath $timeFile -Encoding utf8 -NoNewline
          }
          Write-Output $msg
          $null = $failFastNumbers.Add($rs.Number)  # check-suppress:suppression_doc: HashSet.Add returns bool; membership is the only effect needed
          $rs.PowerShell.Dispose()
          $active.RemoveAt($k)
          if ($script:FAIL_FAST) { $stopLaunching = $true }
        }
        continue
      }
      foreach ($rs in $active) {
        $startFile = Join-Path $script:WaveTmpDir ("step-{0}.start" -f $rs.Number)
        if (Test-Path -LiteralPath $startFile) {
          $started = [int64](Get-Content -LiteralPath $startFile -Raw)
          $elapsed = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() - $started
          Write-Output ("$($script:NucStyleDim)step {0} still running ({1})$($script:NucStyleReset)" -f $rs.Number, (Format-StepDuration -Milliseconds $elapsed))
        }
      }
      continue
    }

    for ($k = 0; $k -lt $active.Count;) {
      $rs = $active[$k]
      if (-not $rs.AsyncResult.IsCompleted) {
        $k++
        continue
      }
      $rsRunspaceFailed = $false
      try {
        $null = $rs.PowerShell.EndInvoke($rs.AsyncResult)  # check-suppress:suppression_doc: EndInvoke returns runspace output; already redirected to step out-file
      } catch {
        $rsRunspaceFailed = $true
        $null = $runspaceFailedNumbers.Add($rs.Number)  # check-suppress:suppression_doc: HashSet.Add returns bool; membership is the only effect needed
        Write-StepRunspaceFailure -Number $rs.Number -Reason "$_"
        if ($script:FAIL_FAST) { $stopLaunching = $true }
      } finally {
        $rs.PowerShell.Dispose()
      }
      if (-not $rsRunspaceFailed) {
        $timeFile = Join-Path $script:WaveTmpDir ("step-{0}.time" -f $rs.Number)
        $elapsedMs = 0
        if (Test-Path -LiteralPath $timeFile) { $elapsedMs = [long](Get-Content -LiteralPath $timeFile -Raw) }
        Write-Output ("$($script:NucStyleDim)step {0} finished ({1})$($script:NucStyleReset)" -f $rs.Number, (Format-StepDuration -Milliseconds $elapsedMs))
      }
      # Removing at $k without advancing keeps the launch order intact.
      $active.RemoveAt($k)
      if ($script:FAIL_FAST) {
        $exitFile = Join-Path $script:WaveTmpDir "step-$($rs.Number).exit"
        if ((Test-Path -LiteralPath $exitFile) -and (Get-Content -LiteralPath $exitFile -Raw) -ne '0') {
          $null = $failFastNumbers.Add($rs.Number)  # check-suppress:suppression_doc: HashSet.Add returns bool; membership is the only effect needed
          $stopLaunching = $true
        }
      }
    }
  }

  if ($script:FAIL_FAST -and $runspaceFailedNumbers.Count -gt 0) {
    # Report the runspace failure on the abort path, which exits before
    # Format-StepSummary renders the step it was recorded against. The drain's
    # catch records every one there, so the set is the single source for this
    # branch.
    Write-ErrorMessage "step runspace failed (fail-fast)"
    $ExitCode.Value = 1
    return
  }

  if ($script:FAIL_FAST -and $failFastNumbers.Count -gt 0) {
    # WHY: failures are recorded as runspaces complete, so the set carries no
    # order. $spawnedNumbers holds every launched number in launch order and the
    # failed set is a subset of it, so scanning it reports the failures in launch
    # order whichever runspace failed first.
    $orderedFailed = @()
    foreach ($n in $spawnedNumbers) {
      if ($failFastNumbers.Contains($n)) { $orderedFailed += $n }
    }
    Format-FailFastReport -Number $orderedFailed
    $ExitCode.Value = 1
    return
  }

  $pipelineStart.Stop()
  "$($pipelineStart.ElapsedMilliseconds)" | Out-File -FilePath (Join-Path $script:WaveTmpDir 'pipeline.wall_ms') -Encoding utf8 -NoNewline
  # Step finished lines are printed at drain time so a slow step does not hide a
  # fast step's completion. The trailing loop is intentionally absent.
  } catch {
    $isParseOrValidation = $_.Exception -is [System.Management.Automation.ParseException] -or
      $_.Exception -is [System.ArgumentException] -or
      $_.Exception -is [System.ArgumentNullException]
    if ($startedSteps -eq 0 -and -not $isParseOrValidation) {
      $abortExitCode = if ((Get-Variable -Name LASTEXITCODE -ErrorAction SilentlyContinue) -and $LASTEXITCODE -and $LASTEXITCODE -ne 0) { [int]$LASTEXITCODE } else { 1 } # check-suppress:suppression_doc: LASTEXITCODE may be unset in a fresh session; absence means no native exit code
      $msg = "error: runner aborted before any step started (exit $abortExitCode): $($_.Exception.Message)"
      if (Get-Command -Name Write-ErrorMessage -ErrorAction SilentlyContinue) { # check-suppress:suppression_doc: Write-ErrorMessage is optional in minimal harnesses; fall back to Write-Error
        Write-ErrorMessage $msg
      } else {
        Write-Error $msg
      }
      $ExitCode.Value = $abortExitCode
      return
    }
    throw
  }
}

# One step's summary line (state glyph, duration, name). Shared by the fail-fast
# abort and Format-StepSummary so a failing step renders identically either way.
function Format-StepLine {
  param(
    [Parameter(Mandatory)][int]$Number,
    # AllowEmptyString: colors are empty strings when output decoration is disabled (NO_COLOR).
    [Parameter(Mandatory)][AllowEmptyString()][string]$Glyph,
    [Parameter(Mandatory)][AllowEmptyString()][string]$Color
  )
  $i = $script:StepNumbers.IndexOf($Number)
  $name = $script:StepNames[$i]
  # check-suppress:suppression_doc: probe -- time file may not exist if step never ran; $null defaulted to '0' below
  $elapsed = Get-Content -Path (Join-Path $script:WaveTmpDir "step-$Number.time") -ErrorAction SilentlyContinue
  if (-not $elapsed) { $elapsed = "0" }
  "$($script:NucStyleDim)  step {0,2}  $Color{1}$($script:NucStyleReset)$($script:NucStyleDim)  {2,8}  $($script:NucStyleReset){3}" -f $Number, $Glyph, (Format-StepDuration -Milliseconds ([int]$elapsed)), $name | Write-Output
}

# Replays a step's captured stdout/stderr, highlighting header-only lines the way
# the summary does.
function Write-StepReplay {
  param([Parameter(Mandatory)][int]$Number)
  $outFile = Join-Path $script:WaveTmpDir "step-$Number.out"
  if (Test-Path $outFile) {
    Get-Content -Path $outFile | ForEach-Object {
      if ($_ -match '^=== .* ===') { "$($script:NucStyleBold)$($script:NucStyleCyan)$_$($script:NucStyleReset)" }
      else { $_ }
    } | Write-Output
  }
}

# Records a runspace that threw against its step. The throw happens outside the
# runspace's own try/catch, so no exit file was written: Format-StepSummary reads
# a missing exit file as a failure with no output, and the pipeline would report
# the step as finished. Writing the exit code and the reason puts the step on the
# same report path as any other failure. It runs inside the drain's catch, so a
# throw from the writes here escapes as a terminating error in place of the
# runspace's own exception.
function Write-StepRunspaceFailure {
  param(
    [Parameter(Mandatory)][int]$Number,
    [Parameter(Mandatory)][string]$Reason
  )
  "step runspace failed: $Reason" | Out-File -FilePath (Join-Path $script:WaveTmpDir "step-$Number.out") -Encoding utf8 -Append
  "1" | Out-File -FilePath (Join-Path $script:WaveTmpDir "step-$Number.exit") -Encoding utf8 -NoNewline
}

# True when a step's captured output carries the no-scope convention. A
# filtering step whose scope was empty exits 0, so without this its only news,
# why it checked nothing, is discarded and a ✓ sits beside a step that did no
# work. Matching the message couples the runner to prose, which
# no-scope-message-tests.sh turns into an enforced invariant over every step.
function Test-StepReportsNoScope {
  param([Parameter(Mandatory)][int]$Number)
  $outFile = Join-Path $script:WaveTmpDir "step-$Number.out"
  if (-not (Test-Path $outFile)) { return $false }
  # WHY the label branch: Write-Message renders "<label>: <message>", so a real
  # line reads "05-lockfile-validation: 0 lockfile files in scope" and never
  # starts with "0". This mirrors the POSIX pattern in step-runner.sh.
  foreach ($line in @(Get-Content -Path $outFile)) {
    if ($line -match '(^|: )0 .+ in scope') { return $true }
  }
  return $false
}

# Reports the steps that failed before a fail-fast abort. The abort exits before
# Format-StepSummary, the only other place step output is replayed, so without
# this the run reports that steps started and never why one failed, and the
# pre-push hook cannot pass --no-fail-fast to work around it.
function Format-FailFastReport {
  param([Parameter(Mandatory)][int[]]$Number)
  $failed = ""
  "" | Write-Output
  foreach ($n in $Number) {
    Format-StepLine -Number $n -Glyph "✗" -Color $script:NucStyleRed
    Write-StepReplay -Number $n
    $failed = "$failed$n "
  }
  "" | Write-Output
  Write-ErrorMessage "$($script:NucStyleRed)some checks failed: steps $failed$($script:NucStyleReset)"
  "  Failed steps: $failed" | Write-Output
}

# --- Format-StepSummary ---
# WHY: the body renders the summary and reports its outcome through -ExitCode;
# the wrapper sets the process exit after the body returns, so a caller's
# try/catch cannot intercept it. [Environment]::Exit skips the
# PowerShell.Exiting event that normally calls Remove-WaveTempDir, so the
# explicit call here preserves step output and removes the wave tree. The same
# call after a plain exit is a no-op because both helpers guard on path
# existence.
function Format-StepSummary {
  $summaryExitCode = 0
  Format-StepSummaryBody -ExitCode ([ref]$summaryExitCode)
  Remove-WaveTempDir
  [Environment]::Exit($summaryExitCode)
}

function Format-StepSummaryBody {
  param(
    [Parameter(Mandatory)]
    [ref]$ExitCode
  )
  $totalSteps = $script:StepActions.Count
  $failedSteps = ""
  $totalElapsed = 0

  "" | Write-Output
  for ($i = 0; $i -lt $totalSteps; $i++) {
    $n = $script:StepNumbers[$i]
    $name = $script:StepNames[$i]

    if ($script:NotRunStates.ContainsKey($n)) {
      "$($script:NucStyleDim)  step {0,2}  $($script:NucStyleYellow){1}$($script:NucStyleReset)$($script:NucStyleDim)  {2,8}  $($script:NucStyleReset){3}" -f $n, "–", "–", $name | Write-Output
      continue
    }

    # check-suppress:suppression_doc: probe -- exit file may not exist if step never ran; $null defaulted to '1' below
    $stepExitCode = Get-Content -Path (Join-Path $script:WaveTmpDir "step-$n.exit") -ErrorAction SilentlyContinue
    if (-not $stepExitCode) { $stepExitCode = "1" }
    # check-suppress:suppression_doc: probe -- time file may not exist if step never ran; $null defaulted to '0' below
    $elapsed = Get-Content -Path (Join-Path $script:WaveTmpDir "step-$n.time") -ErrorAction SilentlyContinue
    if (-not $elapsed) { $elapsed = "0" }
    $totalElapsed += [int]$elapsed

    if ($stepExitCode -eq "0") {
      Format-StepLine -Number $n -Glyph "✓" -Color $script:NucStyleGreen
    } else {
      Format-StepLine -Number $n -Glyph "✗" -Color $script:NucStyleRed
      $failedSteps = "$failedSteps$n "
    }

    # Replay step output (verbose mode, failed steps, or nothing in scope)
    $stepId = $script:StepIds[$i]
    $isVerbose = $script:VerboseIds -contains '*' -or $script:VerboseIds -contains $stepId
    $isFailed = $stepExitCode -ne '0'
    # WHY: a passing step that had nothing in scope is replayed too. Its exit code
    # is 0 and its output is otherwise dropped, so the run would print the same ✓
    # for "checked and found nothing" and "never ran".
    $isNoScope = Test-StepReportsNoScope -Number $n
    if ($isVerbose -or $isFailed -or $isNoScope) {
      Write-StepReplay -Number $n
    }
  }

  $wallMs = 0
  $wallFile = Join-Path $script:WaveTmpDir 'pipeline.wall_ms'
  if (Test-Path -LiteralPath $wallFile) {
    $wallMs = [int](Get-Content -LiteralPath $wallFile -Raw)
  }

  "$($script:NucStyleDim)`n  sum of steps:$($script:NucStyleReset) {0,8}" -f (Format-StepDuration -Milliseconds $totalElapsed) | Write-Output
  "$($script:NucStyleDim)  wall clock:  $($script:NucStyleReset){0,8}" -f (Format-StepDuration -Milliseconds $wallMs) | Write-Output
  "`n" | Write-Output

  if ($failedSteps) {
    Write-ErrorMessage "$($script:NucStyleRed)some checks failed: steps $failedSteps$($script:NucStyleReset)"
    "  Failed steps: $failedSteps" | Write-Output
    $ExitCode.Value = 1
    return
  }
  Write-Message "$($script:NucStyleGreen)all checks passed.$($script:NucStyleReset)"
  $ExitCode.Value = 0
}

function Test-Prerequisite {
  for ($i = 0; $i -lt $script:StepIds.Count; $i++) {
    $stepId = $script:StepIds[$i]
    $state = Get-StepRunState -Id $stepId -Platform $script:StepPlatforms[$i] -Mode $script:StepModes[$i] -Requires $script:StepRequires[$i]
    if ($null -ne $state) { continue }
    foreach ($toolName in @($script:StepTools[$i] -split '\s+' | Where-Object { $_ })) {
      Assert-ToolAvailable -Name $toolName -Type 'Command'
    }
  }
  # WHY: deny-list filtering shells out to git in the runner itself, before any step runs.
  Assert-ToolAvailable -Name 'git' -Type 'Command'
}
