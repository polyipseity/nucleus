# F1 output helper for scripts/bootstrap.ps1 only. Sourced library; no guard.
# WHY: bootstrap prints before uv exists, so it cannot use nucleus.core.output.
$script:BootstrapEsc = [char]27
$script:BootstrapReset = "$script:BootstrapEsc[0m"

function Test-BootstrapColourEnabled {
  param([string]$Stream)
  if (-not [string]::IsNullOrEmpty($env:NO_COLOR)) { return $false }
  if (-not [string]::IsNullOrEmpty($env:CLICOLOR_FORCE)) { return $true }
  if (-not [string]::IsNullOrEmpty($env:FORCE_COLOR) -and $env:FORCE_COLOR -ne '0') { return $true }
  if ($env:TERM -eq 'dumb') { return $false }
  $redirected = if ($Stream -eq 'stderr') {
    [Console]::IsErrorRedirected
  } else {
    [Console]::IsOutputRedirected
  }
  if ($redirected) { return $false }
  $supports = $Host.UI.PSObject.Properties['SupportsVirtualTerminal']
  if ($null -eq $supports) { return $false }
  return [bool]$Host.UI.SupportsVirtualTerminal
}

function Write-BootstrapInfo {
  param([string]$Message)
  if (Test-BootstrapColourEnabled -Stream 'stdout') {
    [Console]::Out.WriteLine("$script:BootstrapEsc[1mbootstrap${script:BootstrapReset}: $Message")
  } else {
    [Console]::Out.WriteLine("bootstrap: $Message")
  }
}

function Write-BootstrapError {
  param([string]$Message)
  if (Test-BootstrapColourEnabled -Stream 'stderr') {
    $marker = "$script:BootstrapEsc[1m$script:BootstrapEsc[31merror$script:BootstrapReset"
    [Console]::Error.WriteLine("$script:BootstrapEsc[1mbootstrap${script:BootstrapReset}: ${marker}: $Message")
  } else {
    [Console]::Error.WriteLine("bootstrap: error: $Message")
  }
}
