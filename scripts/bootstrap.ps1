<#
.SYNOPSIS
  Install bootstrap dependencies for the nucleus environment on Windows.

.DESCRIPTION
  Installs the PROVISION section of scripts/bootstrap-versions.env: GnuPG
  (directly from the NSIS installer), SOPS, Packer and Bun via winget, and uv.
  The CHECK-ONLY section is installed only with -WithCheckDeps.

.PARAMETER ApplyArgs
  Optional arguments passed through to src/hosts/Windows/apply.ps1 (default: empty).
  Use -- before positional passthrough args (e.g., .\bootstrap.ps1 -Apply -- -DryRun).

.PARAMETER NoApply
  Install dependencies only; cancels -Apply.

.PARAMETER AISync
  Run AI model sync after apply when -Apply is used.

.PARAMETER NoAISync
  Do not run AI model sync after apply when -Apply is used.

.PARAMETER WithCheckDeps
  Also install the check-only dependencies declared in bootstrap-versions.env
  (default: from NUCLEUS_BOOTSTRAP_CHECK_DEPS; off when absent).

.PARAMETER ForceAdmin
  Override the guard that refuses to run as Administrator.

.PARAMETER ReplicaSync
  Run replica sync after apply when -Apply is used (default: from NUCLEUS_REPLICA_SYNC).

.PARAMETER NoReplicaSync
  Do not run replica sync after apply when -Apply is used.

.NOTES
  Environment variables: NUCLEUS_APPLY, NUCLEUS_AI_SYNC, NUCLEUS_REPLICA_SYNC,
  NUCLEUS_BOOTSTRAP_CHECK_DEPS.
#>

[CmdletBinding()]
param(
  [Alias("a")]
  [Parameter()]
  [switch]$Apply = $(if ($env:NUCLEUS_APPLY -eq 'true') { $true } else { $false }),

  [Parameter()]
  [switch]$NoApply,

  [Parameter(ValueFromRemainingArguments)]
  [string[]]$ApplyArgs = @(),

  [Alias('ai-sync')]
  [Parameter()]
  [switch]$AISync,

  [Parameter()]
  [switch]$NoAISync = $(if ($env:NUCLEUS_AI_SYNC -eq 'false') { $true } else { $false }),

  [Parameter()]
  [switch]$WithCheckDeps = $(if ($env:NUCLEUS_BOOTSTRAP_CHECK_DEPS -eq 'true') { $true } else { $false }),

  [Parameter()]
  [switch]$ForceAdmin,

  [Parameter()]
  [switch]$ReplicaSync = $(if ($env:NUCLEUS_REPLICA_SYNC -eq 'true') { $true } else { $false }),

  [Parameter()]
  [switch]$NoReplicaSync,

  [Alias("h")]
  [Parameter()]
  [switch]$Help
)

. (Join-Path $PSScriptRoot '../src/scripts/lib/pwsh-guard.ps1')
Assert-NucleusPowerShell -Minimum '7.0'

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot '../src/scripts/lib/nucleus-cli-flags.ps1')
$ApplyArgs = @(Resolve-NucleusArgument -Arguments $ApplyArgs -CommandPath $PSCommandPath -CommandName 'bootstrap' -PassThroughUnknownFlags -BoundParameters $PSBoundParameters)

if ($NoApply) { $Apply = $false }
if ($NoReplicaSync) { $ReplicaSync = $false }
if ($PSBoundParameters.ContainsKey('AISync') -and $PSBoundParameters.ContainsKey('NoAISync')) {
  Write-NucleusError -CommandName 'bootstrap' 'cannot pass both -AISync and -NoAISync'
  exit 1
}
if ($AISync) { $NoAISync = $false }

if ($Help -or ($ApplyArgs -contains '--help') -or ($ApplyArgs -contains '-h')) {
  Get-Help $PSCommandPath -Detailed
  return
}

$modulePath = Join-Path $PSScriptRoot '..\src\platforms\Windows\modules\Format-NucleusOutput.psm1'
Import-Module $modulePath -Force -DisableNameChecking

# WHY refuse: elevation is managed internally when needed, so an already-elevated
# caller hides whether a step actually needs it.
$isAdmin = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if ($isAdmin -and -not $ForceAdmin) {
  Write-NucleusError "this script must not be run as Administrator. Run as a regular user (elevation is managed internally when needed)."
  exit 1
}

$VersionsFilePath = Join-Path -Path $PSScriptRoot -ChildPath "bootstrap-versions.env"
$BootstrapProvisionMarker = '# --- PROVISION: always installed -------------------------------------------'
$BootstrapCheckMarker = '# --- CHECK-ONLY: installed only with --with-check-deps ----------------------'

function Get-RequiredVersionSetting {
  <#
  .SYNOPSIS
    Returns a required string value from a parsed settings dictionary.

  .DESCRIPTION
    Returns the trimmed value of $Key, throwing when it is absent or blank so a
    missing version pin cannot fail silently.

  .OUTPUTS
    [string] The non-empty value associated with $Key.
  #>
  param(
    [Parameter(Mandatory = $true)]
    [System.Collections.IDictionary]$Settings,

    [Parameter(Mandatory = $true)]
    [string]$Key
  )

  if (-not $Settings.Contains($Key) -or [string]::IsNullOrWhiteSpace([string]$Settings[$Key])) {
    throw "Missing required setting '$Key' in $VersionsFilePath."
  }

  return [string]$Settings[$Key]
}

function Import-BootstrapVersionTable {
  <#
  .SYNOPSIS
    Parses a shell-compatible KEY=value env file into an ordered hashtable.

  .DESCRIPTION
    Reads $FilePath line by line and extracts KEY=value pairs using
    ^([A-Za-z_][A-Za-z0-9_]*)=(.*)$. Comments and blank lines are skipped, outer
    quotes are stripped, and keys keep their original casing.

  .OUTPUTS
    [ordered hashtable] Parsed key/value pairs in file order.
  #>
  param(
    [Parameter(Mandatory = $true)]
    [string]$FilePath
  )

  if (-not (Test-Path -Path $FilePath)) {
    throw "Bootstrap versions file not found: $FilePath"
  }

  $settings = [ordered]@{}

  foreach ($line in Get-Content -Path $FilePath) {
    $trimmed = $line.Trim()

    if (-not $trimmed -or $trimmed.StartsWith("#")) {
      continue
    }

    if ($trimmed -notmatch "^([A-Za-z_][A-Za-z0-9_]*)=(.*)$") {
      continue
    }

    $key = $Matches[1]
    $value = $Matches[2].Trim()

    if (($value.StartsWith('"') -and $value.EndsWith('"')) -or ($value.StartsWith("'") -and $value.EndsWith("'"))) {
      $value = $value.Substring(1, $value.Length - 2)
    }

    $settings[$key] = $value
  }

  return $settings
}

function ConvertFrom-BootstrapKeyToTool {
  <#
  .SYNOPSIS
    Maps an env key to the tool it declares.
  #>
  param(
    [Parameter(Mandatory = $true)]
    [string]$Key
  )

  $name = $Key -replace '^NUCLEUS_', ''
  $name = $name -replace '_(INSTALLER_DATE|INSTALLER_SHA256|INSTALLER_URL|VERSION|SCOPE|SHA256|URL)$', ''
  return (($name.ToLowerInvariant()) -replace '_', '-')
}

function Import-BootstrapSectionToolList {
  <#
  .SYNOPSIS
    Reads the ordered, de-duplicated tool list from one env-file section.
  #>
  param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('provision', 'check')]
    [string]$Section
  )

  $marker = if ($Section -eq 'provision') { $BootstrapProvisionMarker } else { $BootstrapCheckMarker }
  $tools = [System.Collections.Generic.List[string]]::new()
  $inside = $false
  foreach ($line in Get-Content -LiteralPath $VersionsFilePath) {
    if ($line -eq $marker) {
      $inside = $true
      continue
    }
    if ($line.StartsWith('# ---')) {
      $inside = $false
      continue
    }
    if (-not $inside -or $line -notmatch '^NUCLEUS_[A-Z0-9_]+=') {
      continue
    }
    $tool = ConvertFrom-BootstrapKeyToTool -Key ($line -replace '=.*$', '')
    if ($tool -and -not $tools.Contains($tool)) {
      $tools.Add($tool)
    }
  }
  return @($tools)
}

function Get-BootstrapToolVersion {
  <#
  .SYNOPSIS
    Returns the declared version of a tool from the parsed env table.
  #>
  param(
    [Parameter(Mandatory = $true)]
    [string]$Tool
  )

  $key = 'NUCLEUS_' + (($Tool -replace '-', '_').ToUpperInvariant()) + '_VERSION'
  return Get-RequiredVersionSetting -Settings $BootstrapVersions -Key $key
}

function Install-BootstrapWingetTool {
  <#
  .SYNOPSIS
    Installs a declared tool whose version comes from the env file.
  #>
  param(
    [Parameter(Mandatory = $true)]
    [string]$Id,

    [Parameter(Mandatory = $true)]
    [string]$Version
  )

  if ($Version -eq 'latest') {
    Invoke-WingetPackageInstall -Id $Id
    return
  }
  Invoke-WingetPackageInstall -Id $Id -Version $Version
}

function Invoke-WingetPackageInstall {
  <#
  .SYNOPSIS
    Installs or verifies a winget package at an optional pinned version.

  .DESCRIPTION
    Runs `winget install` with non-interactive flags. Exit code 0 and
    -1978335189 (WINGET_ERROR_NO_APPLICABLE_UPDATE) both return without
    throwing; any other code falls back to the latest available version, so a
    withdrawn pin degrades instead of failing.

  .PARAMETER Version
    Optional. Exact version string to install. When omitted, the latest
    available version is installed.
  #>
  # check-suppress:SuppressMessageAttribute: PSAvoidUsingEmptyCatchBlock -- catch guards against terminating errors from Stop-Process when the process already exited; -ErrorAction SilentlyContinue handles the common case
  [System.Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSAvoidUsingEmptyCatchBlock', '')]
  param(
    [Parameter(Mandatory = $true)]
    [string]$Id,

    [Parameter()]
    [string]$Version
  )

  # winget returns this code when the package is already installed and no newer
  # version is available from configured sources.
  $NoApplicableUpgradeExitCode = -1978335189

  $installArgs = @(
    "install"
    "--accept-package-agreements"
    "--accept-source-agreements"
    "--disable-interactivity"
    "--exact"
    "--id"
    $Id
    "--silent"
    # WHY the winget source: msstore lacks the HashiCorp/SOPS packages and its
    # agreement prompt blocks source resolution on fresh CI runners.
    "--source"
    "winget"
  )

  # WHY 300s: a safety net for an install that hangs on a resident child process.
  # Ref: https://github.com/fleetdm/fleet/pull/50025
  $TimeoutSeconds = 300

  if ($Version) {
    $versionedArgs = @($installArgs + @("--version", $Version))
    $proc = Start-Process -FilePath "winget" -ArgumentList $versionedArgs `
      -PassThru -NoNewWindow
    if (-not $proc.WaitForExit($TimeoutSeconds * 1000)) {
      try {
        # check-suppress:suppression_doc: process may already have exited; -ErrorAction SilentlyContinue handles the common case
        Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
      } catch {
        # check-suppress:suppression_doc: process may already have exited; -ErrorAction SilentlyContinue handles the common case
        $null = $null
      }
      throw "winget install for '$Id' (version $Version) timed out after $TimeoutSeconds seconds"
    }
    $LASTEXITCODE = $proc.ExitCode

    if ($LASTEXITCODE -eq 0) {
      return
    }

    if ($LASTEXITCODE -eq $NoApplicableUpgradeExitCode) {
      Write-NucleusInfo "Package '$Id' is already installed at the requested version (or newer available version is not applicable)."
      return
    }

    Write-NucleusInfo "Requested version '$Version' for '$Id' not available. Falling back to latest."
  }

  $proc = Start-Process -FilePath "winget" -ArgumentList $installArgs `
    -PassThru -NoNewWindow
  if (-not $proc.WaitForExit($TimeoutSeconds * 1000)) {
    try {
      # check-suppress:suppression_doc: process may already have exited; -ErrorAction SilentlyContinue handles the common case
      Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
    } catch {
      # check-suppress:suppression_doc: process may already have exited; -ErrorAction SilentlyContinue handles the common case
      $null = $null
    }
    throw "winget install for '$Id' timed out after $TimeoutSeconds seconds"
  }
  $LASTEXITCODE = $proc.ExitCode

  if ($LASTEXITCODE -eq 0) {
    return
  }

  if ($LASTEXITCODE -eq $NoApplicableUpgradeExitCode) {
    Write-NucleusInfo "Package '$Id' is already installed and up to date."
    return
  }

  throw "Failed to install package '$Id' with winget. Exit code: $LASTEXITCODE"
}

function Install-GnuPGDirect {
  <#
  .SYNOPSIS
    Installs GnuPG directly from the NSIS installer, bypassing winget.

  .DESCRIPTION
    winget --silent does not suppress the GpgEX regsvr32 dialog on headless CI,
    and the NSIS installer blocks on a modal MessageBox even with /S (no /SD
    default). The installer's own MainWindowHandle is polled and closed after a
    grace period; success is verified through the Add/Remove Programs entry,
    which inst.nsi writes in its last hidden section, so the exit code alone is
    unreliable on the timeout path.

    Ref: https://github.com/fleetdm/fleet/pull/50025
    Ref: https://github.com/fleetdm/fleet/commit/5326bed
  #>
  param(
    [Parameter(Mandatory = $true)]
    [string]$Version,

    [Parameter(Mandatory = $true)]
    [string]$InstallerDate,

    [Parameter(Mandatory = $true)]
    [string]$InstallerSha256
  )

  $installDir = Join-Path ${env:ProgramFiles} 'GnuPG'
  $gpgExe = Join-Path $installDir 'gpg.exe'

  if (Test-Path -Path $gpgExe -PathType Leaf) {
    $installedVersion = & $gpgExe --version 2>&1 | Select-Object -First 1
    if ($installedVersion -match [regex]::Escape($Version)) {
      Write-NucleusInfo "GnuPG $Version is already installed at $installDir."
      return
    }
  }

  $installerName = "gnupg-w32-${Version}_${InstallerDate}.exe"
  $installerUrl = "https://gnupg.org/ftp/gcrypt/binary/$installerName"
  $tempDir = Join-Path $env:TEMP "gnupg-install-$Version"
  $installerPath = Join-Path $tempDir $installerName

  if (-not (Test-Path -Path $tempDir)) {
    New-Item -ItemType Directory -Path $tempDir -Force > $null
  }

  Write-NucleusInfo "Downloading GnuPG $Version from $installerUrl"
  [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
  try {
    $webClient = [System.Net.WebClient]::new()
    $webClient.DownloadFile($installerUrl, $installerPath)
  } catch {
    throw "Failed to download GnuPG installer from $installerUrl : $_"
  }

  $actualHash = (Get-FileHash -Path $installerPath -Algorithm SHA256).Hash
  if ($actualHash -ne $InstallerSha256) {
    throw "GnuPG installer hash mismatch: expected $InstallerSha256, got $actualHash"
  }

  # WHY the window polling: the GnuPG NSIS installer calls RegDLL on gpgex6.dll,
  # and on headless CI regsvr32 fails and opens a modal MessageBox with no /SD
  # default that /S does not suppress. The dialog belongs to the installer
  # process itself, not to regsvr32/gpgex children (Fleet 5326bed).
  Write-NucleusInfo "Installing GnuPG $Version to $installDir"
  $proc = Start-Process -FilePath $installerPath -ArgumentList "/S", "/D=$installDir" -PassThru -NoNewWindow
  $TimeoutSeconds = 420
  $pollSeconds = 10
  $graceSeconds = 30
  $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
  $graceDeadline = (Get-Date).AddSeconds($graceSeconds)
  while (-not $proc.HasExited -and (Get-Date) -lt $deadline) {
    Start-Sleep -Seconds $pollSeconds
    $proc.Refresh()
    if ($proc.HasExited) { break }

    if ((Get-Date) -gt $graceDeadline -and $proc.MainWindowHandle -ne [IntPtr]::Zero) {
      Write-NucleusInfo "Closing installer dialog window ('$($proc.MainWindowTitle)')"
      # check-suppress:suppression_doc: return value discarded; close is best-effort
      $null = $proc.CloseMainWindow()
    }
  }
  if (-not $proc.HasExited) {
    # Timeout: kill the installer and any leftover children.
    Write-NucleusInfo "Installer still running after ${TimeoutSeconds}s; stopping it."
    try {
      # check-suppress:suppression_doc: process may already have exited; -ErrorAction SilentlyContinue handles the common case
      Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
    } catch {
      # check-suppress:suppression_doc: process may already have exited
      $null = $null
    }
  } else {
    Write-NucleusInfo "Install exit code: $($proc.ExitCode)"
  }

  $daemons = @('gpg-agent', 'dirmngr', 'keyboxd', 'scdaemon', 'gpg-connect-agent', 'gpgme-w32spawn', 'gpa', 'launch-gpa')
  foreach ($daemon in $daemons) {
    # check-suppress:suppression_doc: daemon may not be running; best-effort stop
    Stop-Process -Name $daemon -Force -ErrorAction SilentlyContinue
  }

  # WHY the ARP entry: a killed installer (timeout path) has a meaningless exit
  # code, and inst.nsi writes the entry in its last hidden section.
  $arpKey = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*'
  $arpKey32 = 'HKLM:\SOFTWARE\Wow6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*'
  $arpKeyUser = 'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*'
  # check-suppress:suppression_doc: registry keys may not exist on all systems; probe is best-effort
  $registered = $null -ne (Get-ChildItem -Path @($arpKey, $arpKey32, $arpKeyUser) -ErrorAction SilentlyContinue |
    # check-suppress:suppression_doc: subkey may not exist or be accessible; probe is best-effort
    ForEach-Object { Get-ItemProperty $_.PSPath -ErrorAction SilentlyContinue } |
    Where-Object { $_.DisplayName -like 'GNU Privacy Guard*' } |
    Select-Object -First 1)

  if (-not $registered) {
    throw 'GnuPG did not register in Add/Remove Programs after installation'
  }

  Write-NucleusInfo "GnuPG $Version installed successfully at $installDir"
}

function Install-Uv {
  <#
  .SYNOPSIS
    Installs uv if not already available.

  .DESCRIPTION
    Downloads and runs the official uv installer from astral.sh. uv is needed
    for the Python check tools (yamllint, check-jsonschema) that have no WinGet
    or Scoop package.
  #>
  [CmdletBinding()]
  param()

  # check-suppress:suppression_doc: probe whether uv is installed; throws when absent
  if (Get-Command -Name uv -ErrorAction SilentlyContinue) {
    Write-NucleusInfo "uv is already available at $(Get-Command uv | Select-Object -ExpandProperty Source)"
    return
  }

  Write-NucleusInfo "Installing uv from astral.sh..."
  $installScript = Join-Path $env:TEMP 'uv-install.ps1'
  try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $webClient = [System.Net.WebClient]::new()
    $webClient.DownloadFile('https://astral.sh/uv/install.ps1', $installScript)
  } catch {
    throw "Failed to download uv installer: $_"
  }

  # WHY -NoModifyPath: the installer is a PowerShell script invoked with & in this
  # process, so $LASTEXITCODE stays $null and the Get-Command check below is the
  # reliable post-condition guard.
  & $installScript -NoModifyPath

  $uvDir = Join-Path $env:USERPROFILE '.local\bin'
  if ($env:PATH -notlike "*$uvDir*") {
    $env:PATH = "$uvDir;$env:PATH"
  }

  # check-suppress:suppression_doc: probe whether uv is installed; throws when absent
  if (-not (Get-Command -Name uv -ErrorAction SilentlyContinue)) {
    throw "uv installed but not found on PATH after refresh (expected at $uvDir)"
  }
  Write-NucleusInfo "uv installed successfully at $uvDir"
}

function Install-BootstrapUvTool {
  <#
  .SYNOPSIS
    Installs a declared Python check tool with uv tool install.
  #>
  param(
    [Parameter(Mandatory = $true)]
    [string]$Name,

    [Parameter(Mandatory = $true)]
    [string]$Version
  )

  # check-suppress:suppression_doc: probe whether uv is installed; Get-Command throws when absent.
  if (-not (Get-Command -Name uv -ErrorAction SilentlyContinue)) {
    throw "uv is required to install $Name"
  }
  $spec = if ($Version -eq 'latest') { $Name } else { "$Name==$Version" }
  & uv tool install $spec
  if ($LASTEXITCODE -ne 0) {
    throw "failed to install $Name via 'uv tool install $spec' (exit $LASTEXITCODE)"
  }
}

# check-suppress:suppression_doc: probe whether tool is installed; Get-Command throws when absent.
if (-not (Get-Command -Name winget -ErrorAction SilentlyContinue)) {
  throw "winget is required but was not found in PATH."
}

$BootstrapVersions = Import-BootstrapVersionTable -FilePath $VersionsFilePath

# WHY here rather than winget: --silent does not suppress the GpgEX regsvr32
  # dialog on headless CI, so the install hangs.
# Ref: https://github.com/fleetdm/fleet/pull/50025
$gnupgVersion = Get-RequiredVersionSetting -Settings $BootstrapVersions -Key "NUCLEUS_GNUPG_VERSION"
$gnupgDate = Get-RequiredVersionSetting -Settings $BootstrapVersions -Key "NUCLEUS_GNUPG_INSTALLER_DATE"
$gnupgHash = Get-RequiredVersionSetting -Settings $BootstrapVersions -Key "NUCLEUS_GNUPG_INSTALLER_SHA256"
$provisionTools = Import-BootstrapSectionToolList -Section 'provision'

# --- PROVISION: always installed -------------------------------------------
foreach ($tool in $provisionTools) {
  switch ($tool) {
    'bun' { Install-BootstrapWingetTool -Id 'Oven-sh.Bun' -Version (Get-BootstrapToolVersion -Tool 'bun') }
    'gnupg' { Install-GnuPGDirect -Version $gnupgVersion -InstallerDate $gnupgDate -InstallerSha256 $gnupgHash }
    'libnotify' {
      # WHY: notify-send is Linux-only; the shared key has scope=linux and the
      # POSIX bootstrap mounts pkgs.libnotify there.
      Write-NucleusInfo "libnotify is Linux-only; no Windows install."
    }
    'packer' { Install-BootstrapWingetTool -Id 'Hashicorp.Packer' -Version (Get-BootstrapToolVersion -Tool 'packer') }
    'sops' { Install-BootstrapWingetTool -Id 'SecretsOPerationS.SOPS' -Version (Get-BootstrapToolVersion -Tool 'sops') }
    'ssh-to-age' {
      # WHY: Windows apply converts SSH keys with
      # ConvertFrom-SshEd25519PublicKeyToAgePubKey.ps1, so no ssh-to-age binary
      # carrier is needed here. The key stays shared for exact-match parity.
      Write-NucleusInfo "ssh-to-age is POSIX-only; Windows apply uses the PowerShell converter."
    }
    'treefmt' {
      # WHY: treefmt is a POSIX Nix wrapper; Windows checks do not use treefmt.
      # The key stays shared for exact-match parity.
      Write-NucleusInfo "treefmt is POSIX-only; Windows checks do not use it."
    }
    'uv' { Install-Uv }
    default { throw "PROVISION tool '$tool' has no Windows install mapping in bootstrap.ps1" }
  }
}

# Provisioning: install lockfile-pinned PowerShell modules (Pester,
# PSScriptAnalyzer, powershell-yaml). Preflight in check.ps1/test.ps1 only
# asserts availability.
$moduleSetupPath = Join-Path $PSScriptRoot '..\src\platforms\Windows\modules\setup\Invoke-PowerShellModuleSetup.ps1'
if (Test-Path -Path $moduleSetupPath) {
  . $moduleSetupPath
  Invoke-PowerShellModuleSetup
}

# WHY: WinGet writes PATH in the registry, invisible to this and child
# processes until the terminal restarts (winget-cli#549). GITHUB_PATH is the
# only mechanism that propagates PATH additions across CI steps.
$env:Path = [System.Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [System.Environment]::GetEnvironmentVariable('Path', 'User')
$uvToolBin = Join-Path $env:USERPROFILE '.local\bin'
if ($env:PATH -notlike "*$uvToolBin*") {
    $env:PATH = "$uvToolBin;$env:PATH"
}
# WHY after uv (installed from the PROVISION section): the harness Python venv
# installs its pinned PyYAML through uv
# and is read by the check pipeline in later CI steps.
$harnessPythonSetupPath = Join-Path $PSScriptRoot '..\src\platforms\Windows\modules\setup\Invoke-HarnessPythonSetup.ps1'
. $harnessPythonSetupPath
$harnessPythonSetup = Invoke-HarnessPythonSetup

if ($env:GITHUB_PATH) {
    $winGetLinks = Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Links'
    if (Test-Path $winGetLinks) {
        Add-Content -Path $env:GITHUB_PATH -Value $winGetLinks
    }
    # Propagate uv's own binary directory so uv is available in later CI steps.
    $uvDir = Join-Path $env:LOCALAPPDATA 'uv'
    if (Test-Path $uvDir) {
        Add-Content -Path $env:GITHUB_PATH -Value $uvDir
    }
    # Propagate uv tool binary directory so tool-installed binaries
    # (yamllint, check-jsonschema) are available in subsequent CI steps.
    if (Test-Path $uvToolBin) {
        Add-Content -Path $env:GITHUB_PATH -Value $uvToolBin
    }
    # The harness venv is the only interpreter with the pinned PyYAML needed by
    # the check pipeline; the resolver in check step 13 prefers it on apply.
    Add-Content -Path $env:GITHUB_PATH -Value $harnessPythonSetup.VenvScriptsDir
}
# --- CHECK-ONLY: installed only with --with-check-deps ----------------------
# Same WinGet IDs as src/hosts/Windows/system/packages.dsc.yml; the two Python
# packages have no WinGet ID and come from the uv installed above. Every tool
# here is installed only when the check route is explicitly requested.
if ($WithCheckDeps) {
  $checkOnlyTools = Import-BootstrapSectionToolList -Section 'check'
  foreach ($tool in $checkOnlyTools) {
    switch ($tool) {
      'actionlint' { Install-BootstrapWingetTool -Id 'rhysd.actionlint' -Version (Get-BootstrapToolVersion -Tool 'actionlint') }
      'check-jsonschema' { Install-BootstrapUvTool -Name 'check-jsonschema' -Version (Get-BootstrapToolVersion -Tool 'check-jsonschema') }
      'pinact' { Install-BootstrapWingetTool -Id 'suzuki-shunsuke.pinact' -Version (Get-BootstrapToolVersion -Tool 'pinact') }
      'shfmt' { Install-BootstrapWingetTool -Id 'mvdan.shfmt' -Version (Get-BootstrapToolVersion -Tool 'shfmt') }
      'taplo' { Install-BootstrapWingetTool -Id 'tamasfe.taplo' -Version (Get-BootstrapToolVersion -Tool 'taplo') }
      'yamllint' { Install-BootstrapUvTool -Name 'yamllint' -Version (Get-BootstrapToolVersion -Tool 'yamllint') }
      'yq' { Install-BootstrapWingetTool -Id 'MikeFarah.yq' -Version (Get-BootstrapToolVersion -Tool 'yq') }
      'zizmor' { Install-BootstrapWingetTool -Id 'zizmor.zizmor' -Version (Get-BootstrapToolVersion -Tool 'zizmor') }
      default { throw "CHECK-ONLY tool '$tool' has no Windows install mapping in bootstrap.ps1" }
    }
  }
}

if ($Apply) {
  $applyScriptPath = Join-Path -Path $PSScriptRoot -ChildPath "..\src\hosts\Windows\apply.ps1"
  if (-not (Test-Path -Path $applyScriptPath)) {
    throw "Apply script not found: $applyScriptPath"
  }

  # WHY an explicit ModuleDir: operators need to know which helper modules the
  # apply flow loads, so a default is added unless the caller already passed one.
  $effectiveApplyArgs = @($ApplyArgs)
  $applyArgsText = ($effectiveApplyArgs -join " ")
  if ($applyArgsText -notmatch "(?i)(^|\s)-ModuleDir(\s|$)") {
    $defaultModuleDir = Join-Path -Path $PSScriptRoot -ChildPath "..\src\platforms\Windows\modules"
    $effectiveApplyArgs += @("-ModuleDir", $defaultModuleDir)
  }
  if ($applyArgsText -notmatch "(?i)(^|\s)-Users(\s|$)") {
    $effectiveApplyArgs += @("-Users", @($env:USERNAME))
  }

  # Cross-platform CLI parity: forward flags that apply.ps1 accepts.
  if ($NoAISync) { $effectiveApplyArgs += "-NoAISync" }
  if ($ReplicaSync) { $effectiveApplyArgs += "-ReplicaSync" }

  $healthCheckPath = Join-Path -Path $PSScriptRoot -ChildPath "health-check.ps1"
  if (Test-Path -Path $healthCheckPath) {
    & $healthCheckPath -MinFreeGB 10
    if ($LASTEXITCODE -ne 0) {
      throw "Windows pre-flight health check failed with exit code $LASTEXITCODE."
    }
  }

  Write-NucleusInfo "Running apply flow via $applyScriptPath"
  & $applyScriptPath @effectiveApplyArgs

  if ($LASTEXITCODE -ne 0) {
    throw "Apply script exited with code $LASTEXITCODE."
  }

  return
}

Write-NucleusInfo "Bootstrap complete. Run '.\src\hosts\Windows\apply.ps1' to configure this host, or use -Apply."
