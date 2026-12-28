#!/usr/bin/env pwsh
# Hands nucleus bootstrap to Python. Kept because the machine this runs on has
# no Nix and may have no packaged nucleus command yet.

$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
. (Join-Path $root 'src/nucleus_utils/shell/bootstrap-output.ps1')

$strictPrivilege = $false
$forwardedArgs = @($args)
if ($forwardedArgs.Length -gt 0 -and $forwardedArgs[0] -ceq '--non-interactive') {
  $strictPrivilege = $true
  if ($forwardedArgs.Length -gt 1) {
    $forwardedArgs = @($forwardedArgs[1..($forwardedArgs.Length - 1)])
  } else {
    $forwardedArgs = @()
  }
}
if ($forwardedArgs -ccontains '--non-interactive') {
  Write-BootstrapError "unknown option '--non-interactive'"
  $usageLine = Get-Content -LiteralPath (Join-Path $root 'src/nucleus_bootstrap/usage.txt') -TotalCount 1
  [Console]::Error.WriteLine($usageLine)
  exit 2
}

# Help grammar mirrors: scripts/bootstrap.sh, src/nucleus_bootstrap/cli.py,
# and scripts/apply.py. PowerShell matching is case-sensitive.
function Get-BootstrapHelpTarget {
  param([string[]]$Arguments)
  $command = ''
  $index = 0
  while ($index -lt $Arguments.Length) {
    $token = $Arguments[$index]
    switch -CaseSensitive ($token) {
      '-h' {
        if ($command -eq 'deps') { return 'deps' }
        return 'bootstrap'
      }
      '--help' {
        if ($command -eq 'deps') { return 'deps' }
        return 'bootstrap'
      }
      '--with-check-deps' { }
      '--force-admin' { }
      '--verbose' { }
      'deps' {
        if ($command) { return $null }
        $command = 'deps'
      }
      'apply' {
        if ($command) { return $null }
        $rest = @()
        if ($index + 1 -lt $Arguments.Length) {
          $rest = @($Arguments[($index + 1)..($Arguments.Length - 1)])
        }
        if ($rest.Length -eq 1 -and ($rest[0] -ceq '--help' -or $rest[0] -ceq '-h')) {
          # Only the canonical apply help forms count; nucleus_windows.entry rejects positional tokens.
          return 'apply'
        }
        return $null
      }
      default { return $null }
    }
    $index += 1
  }
  return $null
}

function Test-BootstrapVerboseRequested {
  param([string[]]$Arguments)
  foreach ($token in $Arguments) {
    if ($token -ceq 'apply') { return $false }
    if ($token -ceq '--verbose') { return $true }
  }
  return $false
}

$helpTarget = Get-BootstrapHelpTarget -Arguments $forwardedArgs
if ($helpTarget -eq 'bootstrap') {
  [Console]::Out.Write([System.IO.File]::ReadAllText((Join-Path $root 'src/nucleus_bootstrap/usage.txt')))
  [Console]::Out.WriteLine('  --non-interactive  Forbid privilege prompts (equivalent to NUCLEUS_NONINTERACTIVE=1).')
  exit 0
}
if ($helpTarget -eq 'deps') {
  [Console]::Out.Write([System.IO.File]::ReadAllText((Join-Path $root 'src/nucleus_bootstrap/deps-usage.txt')))
  [Console]::Out.WriteLine('  --non-interactive  Forbid privilege prompts (equivalent to NUCLEUS_NONINTERACTIVE=1).')
  exit 0
}
if ($helpTarget -eq 'apply') {
  [Console]::Out.Write([System.IO.File]::ReadAllText((Join-Path $root 'src/nucleus_windows/apply-usage.txt')))
  [Console]::Out.WriteLine('  --non-interactive  Forbid privilege prompts (equivalent to NUCLEUS_NONINTERACTIVE=1).')
  exit 0
}

if ($strictPrivilege) {
  $env:NUCLEUS_NONINTERACTIVE = '1'
}

$verboseBootstrap = Test-BootstrapVerboseRequested -Arguments $forwardedArgs

function Test-VersionGe {
  param(
    [string]$Installed,
    [string]$Required
  )
  $installedParts = $Installed.Split('.')
  $requiredParts = $Required.Split('.')
  $count = $installedParts.Length
  if ($requiredParts.Length -gt $count) { $count = $requiredParts.Length }
  for ($i = 0; $i -lt $count; $i++) {
    $a = 0
    $b = 0
    if ($i -lt $installedParts.Length) {
      # check-suppress:suppression_doc: TryParse returns a bool we do not need; the parsed value is in the ref
      $null = [int]::TryParse($installedParts[$i], [ref]$a)
    }
    if ($i -lt $requiredParts.Length) {
      # check-suppress:suppression_doc: TryParse returns a bool we do not need; the parsed value is in the ref
      $null = [int]::TryParse($requiredParts[$i], [ref]$b)
    }
    if ($a -gt $b) { return $true }
    if ($a -lt $b) { return $false }
  }
  return $true
}

function Test-VersionGt {
  param(
    [string]$Installed,
    [string]$Required
  )
  $installedParts = $Installed.Split('.')
  $requiredParts = $Required.Split('.')
  $count = $installedParts.Length
  if ($requiredParts.Length -gt $count) { $count = $requiredParts.Length }
  for ($i = 0; $i -lt $count; $i++) {
    $a = 0
    $b = 0
    if ($i -lt $installedParts.Length) {
      # check-suppress:suppression_doc: TryParse returns a bool we do not need; the parsed value is in the ref
      $null = [int]::TryParse($installedParts[$i], [ref]$a)
    }
    if ($i -lt $requiredParts.Length) {
      # check-suppress:suppression_doc: TryParse returns a bool we do not need; the parsed value is in the ref
      $null = [int]::TryParse($requiredParts[$i], [ref]$b)
    }
    if ($a -gt $b) { return $true }
    if ($a -lt $b) { return $false }
  }
  return $false
}

function Write-BootstrapInstallerTail {
  param([string[]]$Lines)
  $all = @()
  foreach ($entry in $Lines) {
    if ($null -eq $entry) { continue }
    $all += @($entry.ToString() -split "`r?`n")
  }
  if ($all.Length -gt 20) {
    $all = @($all[($all.Length - 20)..($all.Length - 1)])
  }
  $text = $all -join "`n"
  if ($text.Length -eq 0) {
    return
  }
  $encoded = [System.Text.Encoding]::UTF8.GetBytes($text)
  if ($encoded.Length -gt 4096) {
    $start = $encoded.Length - 4096
    while ($start -lt $encoded.Length -and ($encoded[$start] -band 0xC0) -eq 0x80) {
      $start += 1
    }
    $text = [System.Text.Encoding]::UTF8.GetString($encoded, $start, $encoded.Length - $start)
  }
  if ($text.Length -eq 0) {
    return
  }
  foreach ($line in @($text -split "`n")) {
    [Console]::Error.WriteLine("bootstrap: $line")
  }
  [Console]::Error.WriteLine('bootstrap: run again with --verbose for full output')
}

$problems = @()

$psVersion = $PSVersionTable.PSVersion
if (($psVersion.Major -lt 5) -or (($psVersion.Major -eq 5) -and ($psVersion.Minor -lt 1))) {
  $problems += "PowerShell 5.1 or newer is required, but this shell is $($psVersion.ToString())"
}

$winget = $null
# check-suppress:suppression_doc: probing for winget; an absent winget is reported as a prerequisite problem
$wingetCmd = Get-Command -Name winget -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $wingetCmd) {
  $problems += "winget is required but was not found on PATH"
} else {
  $winget = $wingetCmd.Source
  $wingetVersionOk = $false
  $prevWingetPref = $ErrorActionPreference
  $ErrorActionPreference = "Continue"
  try {
    # check-suppress:suppression_doc: probing winget version output; only exit code matters
    & $winget --version *> $null
    if ($LASTEXITCODE -eq 0) { $wingetVersionOk = $true }
  } catch {
    $wingetVersionOk = $false
  }
  $ErrorActionPreference = $prevWingetPref
  if (-not $wingetVersionOk) {
    $problems += "winget was found at $winget but 'winget --version' failed"
  }
}

$envFile = Join-Path $PSScriptRoot "bootstrap.windows.env"
$uvVersion = ""
if (-not (Test-Path -LiteralPath $envFile)) {
  $problems += "missing bootstrap pin file: $envFile"
} else {
  foreach ($line in Get-Content -LiteralPath $envFile) {
    if ($line.StartsWith("NUCLEUS_UV_VERSION=")) {
      $uvVersion = $line.Substring("NUCLEUS_UV_VERSION=".Length)
    }
  }
  if (-not $uvVersion) {
    $problems += "NUCLEUS_UV_VERSION is missing in $envFile"
  }
}

if ($problems.Count -gt 0) {
  foreach ($problem in $problems) {
    Write-BootstrapError $problem
  }
  Write-BootstrapError "bootstrap stopped after $($problems.Count) problems"
  exit 1
}

$userHome = $env:USERPROFILE
if (-not $userHome) { $userHome = $env:HOME }
$uvBinDir = Join-Path $userHome ".local"
$uvBinDir = Join-Path $uvBinDir "bin"

function Get-UvCommand {
  # check-suppress:suppression_doc: probing for uv; an absent uv triggers the pinned installer
  $cmd = Get-Command -Name uv -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($cmd) { return $cmd.Source }
  return $null
}

function Get-UvVersion {
  param([string]$UvPath)
  $prev = $ErrorActionPreference
  $ErrorActionPreference = "Continue"
  $output = ""
  $exitCode = 0
  # check-suppress:suppression_doc: probing uv version; a broken uv is reported before install
  try {
    $output = (& $UvPath --version 2>&1 | Out-String).Trim()
    $exitCode = $LASTEXITCODE
  } catch {
    $output = $_.ToString()
    $exitCode = 1
  }
  $ErrorActionPreference = $prev
  if (-not $output) {
    $output = "uv --version produced no output"
  }
  $firstLine = ($output -split "`n")[0].Trim()
  $parts = $firstLine -split '\s+'
  if ($exitCode -eq 0 -and $parts.Length -ge 2 -and $parts[0] -eq "uv") {
    return @{ Version = $parts[1].Trim(); Output = $firstLine }
  }
  return @{ Version = ""; Output = $firstLine }
}

$uv = Get-UvCommand
$uvInstalled = ""
if ($uv) {
  $uvInfo = Get-UvVersion -UvPath $uv
  $uvInstalled = $uvInfo.Version
  if (-not $uvInstalled) {
    Write-BootstrapError "uv was found at $uv but its version could not be read: $($uvInfo.Output)"
    exit 1
  }
}

$needsInstall = $false
if (-not $uv) {
  Write-BootstrapInfo "uv $uvVersion missing; installing"
  $needsInstall = $true
} elseif (-not (Test-VersionGe -Installed $uvInstalled -Required $uvVersion)) {
  Write-BootstrapInfo "uv $uvInstalled at $uv; older than required $uvVersion, installing"
  $needsInstall = $true
}

if ($needsInstall) {
  [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
  $installerUrl = "https://astral.sh/uv/$uvVersion/install.ps1"
  $installerPath = Join-Path ([System.IO.Path]::GetTempPath()) "nucleus-uv-install.ps1"
  try {
    Invoke-WebRequest -Uri $installerUrl -OutFile $installerPath -UseBasicParsing
  } catch {
    Write-BootstrapError "uv installer download failed for ${installerUrl}: $($_.ToString())"
    exit 1
  }
  $installerOutput = @()
  $installerExit = 0
  if ($verboseBootstrap) {
    try {
      $env:UV_INSTALL_DIR = $uvBinDir
      & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $installerPath
      $installerExit = $LASTEXITCODE
    } catch {
      Write-BootstrapError "uv installer failed for ${installerUrl}: $($_.ToString())"
      exit 1
    }
  } else {
    $previousErrorActionPreference = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
      $env:UV_INSTALL_DIR = $uvBinDir
      $installerOutput = @(
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $installerPath 2>&1 |
          Select-Object -Last 20
      )
      $installerExit = $LASTEXITCODE
    } catch {
      $ErrorActionPreference = $previousErrorActionPreference
      Write-BootstrapError "uv installer failed for ${installerUrl}: $($_.ToString())"
      exit 1
    } finally {
      $ErrorActionPreference = $previousErrorActionPreference
    }
  }
  if ($installerExit -ne 0) {
    Write-BootstrapError "uv installer failed for $installerUrl"
    if (-not $verboseBootstrap) {
      Write-BootstrapInstallerTail -Lines $installerOutput
    }
    exit 1
  }
  $pathSeparator = [System.IO.Path]::PathSeparator
  if (-not ($env:PATH.Split($pathSeparator) -contains $uvBinDir)) {
    $env:PATH = "$uvBinDir$pathSeparator$env:PATH"
  }

  $uv = Get-UvCommand
  if (-not $uv) {
    $uvCandidate = Join-Path $uvBinDir "uv.exe"
    if (Test-Path -LiteralPath $uvCandidate) {
      $uv = $uvCandidate
    }
  }
  if (-not $uv) {
    Write-BootstrapError "uv was installed but was not found on PATH"
    exit 1
  }
  $uvInfo = Get-UvVersion -UvPath $uv
  $uvInstalled = $uvInfo.Version
  if (-not $uvInstalled) {
    Write-BootstrapError "uv was installed but its version could not be read: $($uvInfo.Output)"
    exit 1
  }
  if (-not (Test-VersionGe -Installed $uvInstalled -Required $uvVersion)) {
    Write-BootstrapError "uv $uvInstalled at $uv is older than required $uvVersion after install"
    exit 1
  }
  $after = "uv $uvInstalled installed at $uv"
  if (Test-VersionGt -Installed $uvInstalled -Required $uvVersion) {
    $after = "$after; newer than required $uvVersion"
  }
  Write-BootstrapInfo $after
} else {
  $ready = "uv $uvInstalled ready at $uv"
  if (Test-VersionGt -Installed $uvInstalled -Required $uvVersion) {
    $ready = "$ready; newer than required $uvVersion"
  }
  Write-BootstrapInfo $ready
}

& $uv run --locked --project $root nucleus bootstrap @forwardedArgs
exit $LASTEXITCODE
