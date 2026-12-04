<#
.SYNOPSIS
  Runs the consolidated Windows update workflow.

.DESCRIPTION
  Executes the native Windows update sequence in one command. The -Action
  parameter selects the scope:
    all      (default) flake input updates + SOPS rewrap + lockfile bump
    lockfile           only the lockfile-bumping step

  The lockfile-bumping logic was folded in from the deleted
  scripts/bump-lockfile.ps1 (the nucleus command surface merged
  `bump-lockfile` into `nucleus-update lockfile`).

  Uses the NUCLEUS_REPO_ROOT environment variable to locate the repository
  root; falls back to the parent of the script directory.

.PARAMETER Action
  Scope to run: 'all' (default) or 'lockfile'.

.PARAMETER NoFlake
  Do not run nix flake update (default: $false). Only applies to -Action all.

.PARAMETER NoSops
  Do not run sops updatekeys (default: $false). Only applies to -Action all.

.PARAMETER Sections
  Comma-separated section names to update (default: all). Only applies to
  -Action lockfile. Legacy bare tokens (nixos-iso, tart-images) and the cargo
  alias normalize to their canonical dotted form; unknown tokens are rejected.

.PARAMETER Verify
  Check for updates without writing; exit 1 if changes would be made. Only
  applies to -Action lockfile.

.PARAMETER VerifyInstalled
  Verify installed tool versions against the pinned lockfile sections; exit 1
  on drift. Never writes. Only applies to -Action lockfile.

.PARAMETER ListSections
  Print valid section names, one per line, and exit 0. Only applies to
  -Action lockfile.

.EXAMPLE
  .\update.ps1

.EXAMPLE
  .\update.ps1 -Action lockfile

.EXAMPLE
  .\update.ps1 -NoFlake -NoSops

.NOTES
  Environment variables: NUCLEUS_NO_FLAKE, NUCLEUS_NO_SOPS, NUCLEUS_REPO_ROOT.
  Exit codes: 0 on success; non-zero on failure.
#>

param(
  [string]$Action = 'all',

  [switch]$Flake,
  [Alias('no-flake')]
  [switch]$NoFlake,
  [switch]$Sops,
  [Alias('no-sops')]
  [switch]$NoSops,
  [switch]$Force,
  [string]$Sections = '',
  [switch]$Verify,
  [Alias('verify-installed')]
  [switch]$VerifyInstalled,
  [Alias('list-sections')]
  [switch]$ListSections,
  [Alias('h')]
  [switch]$Help,

  [Parameter(ValueFromRemainingArguments = $true)]
  [string[]]$RemainingArgs = @()
)

# Manual argument parsing: accepts PowerShell-style named params and POSIX
# spellings (--list-sections, --sections, --verify, --verify-installed, lockfile
# subcommand, action words). Bare flags mean no action word was given (B10).
if (-not $PSBoundParameters.ContainsKey('Action')) { $Action = 'all' }
if (-not $PSBoundParameters.ContainsKey('NoFlake')) {
  $NoFlake = ($env:NUCLEUS_NO_FLAKE -eq 'true')
}
if (-not $PSBoundParameters.ContainsKey('NoSops')) {
  $NoSops = ($env:NUCLEUS_NO_SOPS -eq 'true')
}
if (-not $PSBoundParameters.ContainsKey('Sections')) { $Sections = '' }
if (-not $PSBoundParameters.ContainsKey('Verify')) { $Verify = $false }
if (-not $PSBoundParameters.ContainsKey('VerifyInstalled')) { $VerifyInstalled = $false }
if (-not $PSBoundParameters.ContainsKey('ListSections')) { $ListSections = $false }
if (-not $PSBoundParameters.ContainsKey('Help')) { $Help = $false }
if ($Flake) { $NoFlake = $false }
if ($Sops) { $NoSops = $false }

# Prefer raw invocation args so POSIX --flags are not rejected by parameter binding.
# WHY: without positional binding a leading flag lands in $Action instead of $RemainingArgs,
# so the action slot is folded back into the scanned token list.
$_ua = @($RemainingArgs)
# WHY: under -Command with a subcommand word present, PowerShell binds a following
# --flag into the [string]$Sections parameter instead of the matching switch, so the
# flag never reaches the scan loop below and silently becomes a section name.
# A flag-shaped $Sections is therefore a misbinding; return it to the token list.
if ($Sections -match '^-') {
  $_ua = @($Sections) + $_ua
  $Sections = ''
}
if ($Action -match '^-') { $_ua = @($Action) + $_ua; $Action = 'all' }
$i = 0
while ($i -lt $_ua.Count) {
  $a = [string]$_ua[$i]
  switch -Regex ($a) {
    '^(-h|--help|-Help)$' { $Help = $true; $i++; continue }
    '^(-ListSections|--list-sections)$' { $ListSections = $true; $Action = 'lockfile'; $i++; continue }
    '^(-VerifyInstalled|--verify-installed)$' { $VerifyInstalled = $true; $Action = 'lockfile'; $i++; continue }
    '^(-Verify|--verify)$' { $Verify = $true; $Action = 'lockfile'; $i++; continue }
    '^(-Sections|--sections)$' {
      if ($i + 1 -ge $_ua.Count) { Write-Error "nucleus: update: --sections requires a value"; exit 1 }
      $Sections = [string]$_ua[$i + 1]; $Action = 'lockfile'; $i += 2; continue
    }
    '^--sections=(.+)$' { $Sections = $Matches[1]; $Action = 'lockfile'; $i++; continue }
    '^(-NoFlake|--no-flake)$' { $NoFlake = $true; $i++; continue }
    '^--flake$' { $NoFlake = $false; $i++; continue }
    '^(-NoSops|--no-sops)$' { $NoSops = $true; $i++; continue }
    '^--sops$' { $NoSops = $false; $i++; continue }
    '^--force$' { $i++; continue } # POSIX update option; accepted (no-op on Windows update flow today)
    '^(-Action|--action)$' {
      if ($i + 1 -ge $_ua.Count) { Write-Error "nucleus: update: -Action requires a value"; exit 1 }
      $Action = [string]$_ua[$i + 1]; $i += 2; continue
    }
    '^(all|lockfile|update)$' { $Action = $a; $i++; continue }
    default {
      # Allow PowerShell-style named values that may arrive as separate tokens in some hosts.
      if ($a -like '-*') {
        Write-Error "nucleus: update: unsupported argument '$a'"
        exit 1
      }
      $i++; continue
    }
  }
}

$ErrorActionPreference = 'Stop'

$modulePath = Join-Path $PSScriptRoot '..\src\platforms\Windows\modules\Format-NucleusOutput.psm1'
Import-Module $modulePath -Force -DisableNameChecking
. (Join-Path $PSScriptRoot '..\src\scripts\lib\nucleus-cli-flags.ps1')

if ($ListSections -or $RemainingArgs -contains '--list-sections' -or $RemainingArgs -contains '-ListSections') {
  $ListSections = $true
  $Action = 'lockfile'
}
if ($Verify -or $VerifyInstalled -or $PSBoundParameters.ContainsKey('Sections')) {
  $Action = 'lockfile'
}

if ($Help) {
  Get-Help $PSCommandPath -Detailed
  return
}

$repoRoot = if ($env:NUCLEUS_REPO_ROOT) { $env:NUCLEUS_REPO_ROOT } else { (Resolve-Path -Path (Join-Path -Path $PSScriptRoot -ChildPath '..')).Path }
if ($Action -eq 'update') { $Action = 'all' }

$ValidActions = @('all', 'lockfile', 'update')
Assert-NucleusCliAction -Action $Action -Valid $ValidActions -CommandName update

# ---------------------------------------------------------------------------
# Invoke-UpdateAll: flake input updates + SOPS recipient rewrap
# ---------------------------------------------------------------------------
function Invoke-UpdateAll {
  [CmdletBinding()]
  param(
    [switch]$NoFlake,
    [switch]$NoSops
  )

. (Join-Path $PSScriptRoot '..\src\scripts\lib\pwsh-guard.ps1')
Assert-NucleusPowerShell -Minimum '7.0'

  # check-suppress:suppression_doc: probe whether tool is installed; Get-Command throws when absent.
  if (-not $NoFlake -and (Get-Command -Name 'nix.exe' -ErrorAction SilentlyContinue)) {
    $flakeOutput = & nix.exe --option warn-dirty false flake update --flake (Join-Path -Path $repoRoot -ChildPath 'src') 2>&1
    if ($LASTEXITCODE -ne 0) {
      $joined = ($flakeOutput | Out-String)
      if ($joined -match 'API rate limit exceeded|unable to download|HTTP error 403') {
        Write-NucleusWarning 'flake update skipped due to transient fetch/rate-limit error.'
      }
      else {
        throw 'nucleus: nix flake update failed.'
      }
    }
  }

  # check-suppress:suppression_doc: probe whether tool is installed; Get-Command throws when absent.
  if (-not $NoSops -and -not (Get-Command -Name 'sops.exe' -ErrorAction SilentlyContinue)) {
    throw 'nucleus: sops.exe is required for update secret rewrap step.'
  }

  $sopsConfig = Join-Path -Path $repoRoot -ChildPath '.sops.yaml'

  if (-not $NoSops) {
    $usersSecretsDir = Join-Path -Path $repoRoot -ChildPath 'src\secrets\users'
    if (Test-Path -Path $usersSecretsDir) {
      Get-ChildItem -Path $usersSecretsDir -Filter '*.yml' -File | ForEach-Object {
        & sops --config $sopsConfig updatekeys --yes $_.FullName
        if ($LASTEXITCODE -ne 0) {
          throw "nucleus: failed to rewrap per-user secret file '$($_.FullName)'."
        }
      }
    }
    # check-suppress:suppression_doc: probe -- no encrypted wallpaper blobs may exist; empty result handled.
    $wallpaperList = @(Get-ChildItem -Path (Join-Path -Path $repoRoot -ChildPath 'src\users') -Recurse -Filter '*.sops' -File -ErrorAction SilentlyContinue |
      Where-Object { $_.FullName -match '[\\/]wallpapers[\\/]encrypted[\\/]' })
    foreach ($encryptedWallpaper in $wallpaperList) {
      & sops --config $sopsConfig updatekeys --yes $encryptedWallpaper.FullName
      if ($LASTEXITCODE -ne 0) {
        throw "nucleus: failed to rewrap wallpaper blob '$($encryptedWallpaper.FullName)'."
      }
    }
  }
}

# ---------------------------------------------------------------------------
# Invoke-LockfileBump: query each available tool for the current version of
# each pinned item and write an updated lockfile atomically. Inlined from the
# deleted scripts/bump-lockfile.ps1 (folded into `nucleus-update lockfile`).
function Invoke-LockfileBump {
  [CmdletBinding()]
  param(
    [string]$Sections = '',
    [switch]$Verify,
    [switch]$VerifyInstalled,
    [switch]$ListSections
  )

  . (Join-Path $repoRoot 'src/platforms/Windows/modules/lib/JsonSort.ps1')
  . (Join-Path $repoRoot 'src/platforms/Windows/modules/lib/PsGalleryPin.ps1')

  # Shared by --list-sections and token validation so the two cannot drift.
  # whisper and deepfilternet have no updater: a (revision, hash) pair has to be
  # chosen together, so nothing can recompute one from the other.
  $validSectionsCsv = 'bun,cargo,cargo-binstall,cursor,deepfilternet,nix-index-database,nltk,pi,psgallery,qmd,rustup,scoop,source-builds,uv,version,vm-setup,vm-setup.nixos-iso,vm-setup.tart-images,vscode,whisper,winget,suggestions.cursor,suggestions.homebrew,suggestions.homebrew.masApps,suggestions.ollama,suggestions.opencode,suggestions.vscode,suggestions.vm-setup.windows'

  # Exits before any lockfile read, matching the bash twin.
  if ($ListSections) {
    foreach ($s in ($validSectionsCsv -split ',')) {
      Write-Output $s
    }
    exit 0
  }

  $lockfileRel = 'src/lockfiles/lockfile.json'
  $lockfileAbs = Join-Path -Path $repoRoot -ChildPath $lockfileRel

  if (-not (Test-Path -Path $lockfileAbs)) {
    Write-NucleusError -CommandName update -Message "lockfile not found at $lockfileAbs" -ErrorAction Continue
    exit 1
  }

  # No selection means all sections. Tokens are trimmed, legacy bare names and
  # the cargo alias map to their dotted form, and unknown tokens are rejected.
  $sectionTokens = @()
  if (-not [string]::IsNullOrEmpty($Sections)) {
    foreach ($tok in ($Sections -split ',')) {
      $tok = $tok.Trim()
      if ([string]::IsNullOrEmpty($tok)) { continue }
      switch ($tok) {
        'nixos-iso' { $tok = 'vm-setup.nixos-iso' }
        'tart-images' { $tok = 'vm-setup.tart-images' }
        'cargo' { $tok = 'cargo-binstall' }
      }
      if (",$validSectionsCsv," -notmatch ",$tok,") {
        Write-NucleusError -CommandName update -Message "unknown section '$tok' (valid: $validSectionsCsv)" -ErrorAction Continue
        exit 1
      }
      $sectionTokens += $tok
    }
  }

  # Sections with no updater stay manual; warn instead of skipping silently.
  foreach ($tok in $sectionTokens) {
    if (",source-builds,cursor,deepfilternet,nix-index-database,nltk,qmd,vscode,whisper,suggestions.homebrew.masApps,suggestions.opencode,suggestions.vm-setup.windows,version," -match ",$tok,") {
      Write-NucleusWarning "section '$tok' has no updater — kept manual"
    }
  }

  function Write-Update {
    param([string]$Section, [string]$Key, [string]$OldValue, [string]$NewValue)
    # $script: is required; a plain assignment in a function only updates the local copy.
    $script:changed = $true
    Write-NucleusInfo "updating ${Section}.${Key} from ${OldValue} to ${NewValue}"
  }

  function Test-SectionEnabled {
    param([string]$Name)
    if ([string]::IsNullOrEmpty($Sections)) { return $true }
    foreach ($token in $sectionTokens) {
      if ($Name -eq $token -or $Name.StartsWith("$token.")) { return $true }
    }
    return $false
  }

  function Test-SuggestionsEnabled {
    param([string]$Name)
    # Warn-only audit data, never authoritative pins. A parent token
    # (suggestions, suggestions.homebrew) also selects its dotted children.
    if ([string]::IsNullOrEmpty($Sections)) { return $true }
    foreach ($token in $sectionTokens) {
      if ($token.StartsWith('suggestions') -and ($Name -eq $token -or $Name.StartsWith("$token."))) { return $true }
    }
    return $false
  }

  function ConvertTo-Hashtable {
    param([object]$InputObject)
    if ($InputObject -is [System.Management.Automation.PSCustomObject]) {
      $ht = @{}
      $InputObject.PSObject.Properties | ForEach-Object {
        $ht[$_.Name] = ConvertTo-Hashtable $_.Value
      }
      return $ht
    } elseif ($InputObject -is [object[]]) {
      $list = @()
      foreach ($item in $InputObject) {
        $list += ConvertTo-Hashtable $item
      }
      return ,$list  # comma preserves array
    } else {
      return $InputObject
    }
  }

  $rawJson = Get-Content -Path $lockfileAbs -Raw -Encoding UTF8
  $lockfile = $rawJson | ConvertFrom-Json -Depth 32
  $ht = ConvertTo-Hashtable $lockfile

  # Delegates to the probe library the check step uses, so both stay identical.
  if ($VerifyInstalled) {
    . (Join-Path $repoRoot 'src/scripts/checks/lockfile-enforcement-lib.ps1')
    $drift = Invoke-LockfileEnforcement `
      -Lockfile $ht `
      -InfoFn { param($m) Write-NucleusInfo $m } `
      -WarnFn { param($m) Write-NucleusWarning $m } `
      -ErrorFn { param($m) Write-NucleusError -CommandName update -Message $m -ErrorAction Continue }
    exit $drift
  }

  # Stamp and write only after a section changed; stamping first would rewrite
  # the file on every run.
  $changed = $false

  if (Test-SectionEnabled 'winget') {
    if (-not (Get-Command -Name 'gh' -ErrorAction SilentlyContinue)) {  # check-suppress:suppression_doc: probe -- gh absence is the condition under test; the branch hard-errors
      Write-NucleusError 'winget: gh is required to read microsoft/winget-pkgs'
      throw 'winget: gh is required to read microsoft/winget-pkgs'
    }
    $enablePath = Join-Path $repoRoot 'src/hosts/Windows/system/winget-packages.json'
    if (-not (Test-Path -Path $enablePath)) {
      Write-NucleusError "winget: enable list not found at $enablePath"
      throw "winget: enable list not found at $enablePath"
    }
    $enableIds = @((Get-Content -Path $enablePath -Raw -Encoding UTF8 | ConvertFrom-Json).packages)

    # Canary: one package that must exist, so a per-id miss below is a data miss
    # in microsoft/winget-pkgs, not a broken gh or network.
    $canary = & gh api 'repos/microsoft/winget-pkgs/contents/manifests/7/7zip' --jq '.[].name'
    if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace(($canary -join ''))) {
      Write-NucleusError 'winget: cannot read microsoft/winget-pkgs through gh'
      throw 'winget: cannot read microsoft/winget-pkgs through gh'
    }

    # Numeric segment compare with an ordinal tie-break, matching the bash twin's
    # sort -V.
    function Compare-ManifestVersion {
      param([string] $Left, [string] $Right)
      $lp = @([regex]::Matches($Left, '\d+') | ForEach-Object { [int64]$_.Value })
      $rp = @([regex]::Matches($Right, '\d+') | ForEach-Object { [int64]$_.Value })
      $n = [Math]::Max($lp.Count, $rp.Count)
      for ($i = 0; $i -lt $n; $i++) {
        $lv = if ($i -lt $lp.Count) { $lp[$i] } else { 0 }
        $rv = if ($i -lt $rp.Count) { $rp[$i] } else { 0 }
        # WHY the casts: the 0 filler branches are Int32 while the array
        # elements are Int64, and Int32.CompareTo(Int64) throws.
        if ($lv -ne $rv) { return ([int64]$lv).CompareTo([int64]$rv) }
      }
      return [string]::CompareOrdinal($Left, $Right)
    }

    # Entry names of one package directory; an absent path yields no names,
    # which the caller treats as the per-id miss it reports.
    function Get-WingetEntryName {
      param([string] $Path)
      $names = & gh api "repos/microsoft/winget-pkgs/contents/$Path" --jq '.[].name' 2>$null  # check-suppress:suppression_doc: probe -- an absent path exits non-zero and is reported through the empty result
      if ($LASTEXITCODE -ne 0) { return @() }
      return @($names)
    }

    # Newest manifest for one id, relative to the id's canonical package
    # directory. That directory holds the version directories, but a package may
    # keep a variant or an architecture level above them (LTS, MSVC,
    # Canary/x86), so each level is listed and the newest entry descended into
    # until a manifest file named for the id appears.
    function Get-WingetManifestPath {
      param([string] $Dir, [string] $Id)
      $esc = [regex]::Escape($Id)
      $rel = ''
      for ($depth = 0; $depth -lt 4; $depth++) {
        $prefix = if ($rel) { "$rel/" } else { '' }
        $nameList = @(Get-WingetEntryName -Path $(if ($rel) { "$Dir/$rel" } else { $Dir }))
        if ($nameList.Count -eq 0) { return $null }
        foreach ($candidate in @("$Id.yaml", "$Id.version.yaml", "$Id.installer.yaml")) {
          if ($nameList -contains $candidate) { return "$prefix$candidate" }
        }
        $variant = @($nameList | Where-Object { $_ -match "^$esc\..*\.yaml$" } | Select-Object -First 1)
        if ($variant.Count -gt 0) { return "$prefix$($variant[0])" }
        $numeric = @($nameList | Where-Object { $_ -match '^[0-9]' })
        $pool = if ($numeric.Count -gt 0) { $numeric } else { @($nameList | Where-Object { $_ -notmatch '^\.' }) }
        $newest = $null
        foreach ($entry in $pool) { if ($null -eq $newest -or (Compare-ManifestVersion $entry $newest) -gt 0) { $newest = $entry } }
        if ($null -eq $newest) { return $null }
        $rel = "$prefix$newest"
      }
      return $null
    }

    # WHY: the bash twin reads `(.winget // {})`, so an absent section must not
    # be indexed here either.
    if (-not ($ht.ContainsKey('winget') -and $ht['winget'] -is [hashtable])) { $ht['winget'] = @{} }

    foreach ($id in $enableIds) {
      $ns = ($id -split '\.', 2)[0]
      $letter = $ns.Substring(0, 1).ToLowerInvariant()
      $dir = "manifests/$letter/" + ($id -replace '\.', '/')
      $mpath = Get-WingetManifestPath -Dir $dir -Id $id
      if ($null -eq $mpath) {
        Write-NucleusWarning "winget: $id : no manifest in microsoft/winget-pkgs; left unpinned"
        continue
      }
      $raw = & gh api -H 'Accept: application/vnd.github.raw+json' "repos/microsoft/winget-pkgs/contents/$dir/$mpath"
      if ($LASTEXITCODE -ne 0) {
        Write-NucleusWarning "winget: $id : cannot read $dir/$mpath; left unpinned"
        continue
      }
      $new = ''
      $versionLine = @($raw | Where-Object { $_ -like 'PackageVersion:*' } | Select-Object -First 1)
      if ($versionLine.Count -gt 0) { $new = (($versionLine[0] -split ':\s*', 2)[-1]).Trim().Trim("'", '"') }
      if ([string]::IsNullOrEmpty($new)) {
        Write-NucleusWarning "winget: $id : no PackageVersion in $dir/$mpath; left unpinned"
        continue
      }
      $old = $ht['winget'][$id]
      if ($old -eq $new) { continue }
      $oldLabel = if ([string]::IsNullOrEmpty([string]$old)) { '<absent>' } else { [string]$old }
      Write-Update -Section 'winget' -Key $id -OldValue $oldLabel -NewValue $new
      $ht['winget'][$id] = $new
    }
  }

  if (Test-SectionEnabled 'scoop') {
    if (Get-Command -Name 'scoop' -ErrorAction SilentlyContinue) {  # check-suppress:suppression_doc: probe -- tool may not be installed on this platform; the else branch warns and skips the section
      if ($ht.ContainsKey('scoop') -and $ht['scoop'] -is [hashtable]) {
        foreach ($key in @($ht['scoop'].Keys)) {
          $old = $ht['scoop'][$key]
          # check-suppress:suppression_doc: probe -- package may not exist; stderr suppressed for clean output.
          $result = & scoop info $key 2>$null | Select-String -Pattern '^Version '
          if ($result) {
            $new = ($result -split ':\s*', 2)[-1].Trim()
            if (-not [string]::IsNullOrEmpty($new) -and $new -ne $old) {
              Write-Update -Section 'scoop' -Key $key -OldValue $old -NewValue $new
              $ht['scoop'][$key] = $new
            }
          }
        }
      }
    } else {
      Write-NucleusWarning 'scoop not found — skipping scoop section'
    }
  }

  if (Test-SectionEnabled 'cargo-binstall') {
    if ($ht.ContainsKey('cargo-binstall') -and $ht['cargo-binstall'] -is [hashtable]) {
      foreach ($key in @($ht['cargo-binstall'].Keys)) {
        if ($ht['cargo-binstall'][$key] -is [hashtable]) {
          continue  # object entry: no version query applies
        }
        $old = $ht['cargo-binstall'][$key]
        $new = $null
        try {
          # check-suppress:suppression_doc: probe -- crate may not exist or network unavailable; cargo search is the fallback below
          $resp = Invoke-RestMethod -Uri "https://crates.io/api/v1/crates/$key" -Headers @{ 'User-Agent' = 'nucleus-update-lockfile' }
          if ($resp.versions -and $resp.versions.Count -gt 0) {
            $ageSeconds = if ($env:MINIMUM_RELEASE_AGE) { [int]$env:MINIMUM_RELEASE_AGE } else {
              $raFile = if ($env:NUCLEUS_RELEASE_AGES_FILE) { $env:NUCLEUS_RELEASE_AGES_FILE } else { Join-Path $repoRoot 'src/modules/configs/release-ages.json' }  # check-suppress:config-method: release-age threshold source lookup for update gating, not deployment consumption
              $raVal = 432000
              if (Test-Path -LiteralPath $raFile) { try { $raVal = [int]((Get-Content -Raw -LiteralPath $raFile | ConvertFrom-Json).cargo.minimumReleaseAge) } catch { $raVal = 432000 } }
              if ($raVal -le 0) { $raVal = 432000 }
              $raVal
            }
            $nowEpoch = [int][double]::Parse((Get-Date -UFormat '%s'))
            $candidates = @($resp.versions | Where-Object { -not $_.yanked } | ForEach-Object {
              $pubEpoch = [int][double]::Parse((Get-Date ([datetime]::Parse($_.created_at).ToUniversalTime()) -UFormat '%s'))
              $age = $nowEpoch - $pubEpoch
              if ($age -ge $ageSeconds) { [pscustomobject]@{ Version = $_.num; Age = $age; CreatedAt = $_.created_at } }
            })
            $new = ($candidates | Sort-Object { [version]$_.Version } -Descending | Select-Object -First 1).Version
          }
        } catch {
          $new = $null  # check-suppress:suppression_doc: API failure; cargo search below is the only other version source
        }
        if ([string]::IsNullOrEmpty($new)) {
          # check-suppress:suppression_doc: probe -- crate may not exist; stderr suppressed for clean output.
          $searchOutput = & cargo search --limit 1 $key 2>$null
          if ($searchOutput) {
            foreach ($line in $searchOutput) {
              $match = [regex]::Match($line.Trim(), '^[^\s=]+\s*=\s*"([^"]+)"')
              if ($match.Success) {
                $new = $match.Groups[1].Value.Trim()
                break
              }
            }
          }
        }
        if ([string]::IsNullOrEmpty($new)) {
          Write-NucleusWarning "cargo-binstall.${key}: no version source (crates.io API and cargo search both failed)"
          continue
        }
        if ($new -ne $old) {
          Write-Update -Section 'cargo-binstall' -Key $key -OldValue $old -NewValue $new
          $ht['cargo-binstall'][$key] = $new
        }
      }
    }
  }

  if (Test-SectionEnabled 'bun') {
    if (Get-Command -Name 'curl' -ErrorAction SilentlyContinue) {  # check-suppress:suppression_doc: probe -- tool may not be installed on this platform; the else branch warns and skips the section
      if ($ht.ContainsKey('bun') -and $ht['bun'] -is [hashtable]) {
        $ageSeconds = if ($env:MINIMUM_RELEASE_AGE) { [int]$env:MINIMUM_RELEASE_AGE } else {
          $raFile = if ($env:NUCLEUS_RELEASE_AGES_FILE) { $env:NUCLEUS_RELEASE_AGES_FILE } else { Join-Path $repoRoot 'src/modules/configs/release-ages.json' }  # check-suppress:config-method: release-age threshold source lookup for update gating, not deployment consumption
          $raVal = 432000
          if (Test-Path -LiteralPath $raFile) { try { $raVal = [int]((Get-Content -Raw -LiteralPath $raFile | ConvertFrom-Json).bun.minimumReleaseAge) } catch { $raVal = 432000 } }
          if ($raVal -le 0) { $raVal = 432000 }
          $raVal
        }
        foreach ($key in @($ht['bun'].Keys)) {
          $old = $ht['bun'][$key]
          if ($old -isnot [string]) { continue }
          # check-suppress:suppression_doc: probe -- package may not exist; stderr suppressed for clean output.
          $result = & curl -fsSL "https://registry.npmjs.org/$key" 2>$null
          if ($result) {
            $parsed = $result | ConvertFrom-Json
            $versions = @($parsed.PSObject.Properties |
              Where-Object { $_.Name -match '^[0-9]' -and $parsed.time.$($_.Name) } |
              ForEach-Object {
                $pubEpoch = [int][double]::Parse((Get-Date ([datetime]::Parse($parsed.time.$($_.Name)).ToUniversalTime()) -UFormat '%s'))
                $age = [int][double]::Parse((Get-Date -UFormat '%s')) - $pubEpoch
                if ($age -ge $ageSeconds) { [pscustomobject]@{ Version = $_.Name; Age = $age } }
              })
            $new = ($versions | Sort-Object { [version]$_.Version } -Descending | Select-Object -First 1).Version
            if ([string]::IsNullOrEmpty($new)) {
              Write-NucleusWarning "bun.${key}: no version older than the minimum release age -- keeping $old"
            } elseif ($new -ne $old) {
              Write-Update -Section 'bun' -Key $key -OldValue $old -NewValue $new
              $ht['bun'][$key] = $new
            }
          }
        }
      }
    } else {
      Write-NucleusWarning 'curl: command not found — skipping bun section'
    }
  }

  # Object-shaped pins are VCS/rev pins, which the registry cannot update.
  # Versions published within the minimumReleaseAge window are skipped, or bun
  # install would reject the pin (supply-chain hardening).
  if (Test-SectionEnabled 'pi') {
    if (Get-Command -Name 'curl' -ErrorAction SilentlyContinue) {  # check-suppress:suppression_doc: probe -- tool may not be installed on this platform; the else branch warns and skips the section
      if ($ht.ContainsKey('pi') -and $ht['pi'] -is [hashtable]) {
        $ageSeconds = if ($env:MINIMUM_RELEASE_AGE) { [int]$env:MINIMUM_RELEASE_AGE } else {
          $raFile = if ($env:NUCLEUS_RELEASE_AGES_FILE) { $env:NUCLEUS_RELEASE_AGES_FILE } else { Join-Path $repoRoot 'src/modules/configs/release-ages.json' }  # check-suppress:config-method: release-age threshold source lookup for update gating, not deployment consumption
          $raVal = 432000
          if (Test-Path -LiteralPath $raFile) { try { $raVal = [int]((Get-Content -Raw -LiteralPath $raFile | ConvertFrom-Json).bun.minimumReleaseAge) } catch { $raVal = 432000 } }
          if ($raVal -le 0) { $raVal = 432000 }
          $raVal
        }
        foreach ($key in @($ht['pi'].Keys)) {
          $old = $ht['pi'][$key]
          if ($old -isnot [string]) { continue }
          # check-suppress:suppression_doc: probe -- package may not exist; stderr suppressed for clean output.
          $result = & curl -fsSL "https://registry.npmjs.org/$key" 2>$null
          if ($result) {
            $parsed = $result | ConvertFrom-Json
            $versions = @($parsed.PSObject.Properties |
              Where-Object { $_.Name -match '^[0-9]' -and $parsed.time.$($_.Name) } |
              ForEach-Object {
                $pubEpoch = [int][double]::Parse((Get-Date ([datetime]::Parse($parsed.time.$($_.Name)).ToUniversalTime()) -UFormat '%s'))
                $age = [int][double]::Parse((Get-Date -UFormat '%s')) - $pubEpoch
                if ($age -ge $ageSeconds) { [pscustomobject]@{ Version = $_.Name; Age = $age } }
              })
            $new = ($versions | Sort-Object { [version]$_.Version } -Descending | Select-Object -First 1).Version
            if ([string]::IsNullOrEmpty($new)) {
              Write-NucleusWarning "pi.$key`: no version older than the minimum release age -- keeping $old"
            } elseif ($new -ne $old) {
              Write-Update -Section 'pi' -Key $key -OldValue $old -NewValue $new
              $ht['pi'][$key] = $new
            }
          }
        }
      }
    } else {
      Write-NucleusWarning 'curl: command not found -- skipping pi section'
    }
  }

  if (Test-SectionEnabled 'uv') {
    if (Get-Command -Name 'uv' -ErrorAction SilentlyContinue) {  # check-suppress:suppression_doc: probe -- tool may not be installed on this platform; the else branch warns and skips the section
      # check-suppress:suppression_doc: probe -- uv may not be installed; stderr suppressed for clean output.
      $uvOutput = & uv tool list 2>$null
      if ($uvOutput) {
        # uv tool list prints "package@version", "package v1.0.0", or "- package@version"
        $uvInstalled = @{}
        foreach ($line in $uvOutput) {
          $line = $line.Trim()
          if ([string]::IsNullOrEmpty($line)) { continue }
          $line = $line -replace '^-\s+', ''
          if ($line -match '@') {
            $parts = $line -split '@', 2
            $pkg = $parts[0].Trim()
            $ver = $parts[1].Trim()
          } else {
            $parts = $line -split '\s+', 2
            $pkg = $parts[0].Trim()
            $ver = if ($parts.Count -gt 1) { $parts[1].Trim() } else { '' }
          }
          $ver = $ver -replace '^v', ''
          if (-not [string]::IsNullOrEmpty($pkg) -and -not [string]::IsNullOrEmpty($ver)) {
            $uvInstalled[$pkg] = $ver
          }
        }

        if ($ht.ContainsKey('uv') -and $ht['uv'] -is [hashtable]) {
          foreach ($key in @($ht['uv'].Keys)) {
            if ($ht['uv'][$key] -is [hashtable]) {
              continue  # VCS hash-pin entry: no CLI query can update the rev
            }
            $old = $ht['uv'][$key]
            if ($uvInstalled.ContainsKey($key)) {
              $new = $uvInstalled[$key]
              if (-not [string]::IsNullOrEmpty($new) -and $new -ne $old) {
                Write-Update -Section 'uv' -Key $key -OldValue $old -NewValue $new
                $ht['uv'][$key] = $new
              }
            }
          }
        }
      }
    } else {
      Write-NucleusWarning 'uv not found — skipping uv section'
    }
  }

  if (Test-SectionEnabled 'rustup') {
    if (Get-Command -Name 'rustup' -ErrorAction SilentlyContinue) {  # check-suppress:suppression_doc: probe -- tool may not be installed on this platform; the else branch warns and skips the section
      # check-suppress:suppression_doc: probe -- rustup may not be installed; stderr suppressed for clean output.
      $toolchains = & rustup toolchain list 2>$null
      $toolchainSet = @{}
      if ($toolchains) {
        foreach ($tc in $toolchains) {
          # Toolchain line format: "stable-aarch64-pc-windows-msvc (default)"
          $channel = ($tc -split '-', 2)[0].Trim()
          if (-not [string]::IsNullOrEmpty($channel)) {
            $toolchainSet[$channel] = $true
          }
        }
      }

      if ($ht.ContainsKey('rustup') -and $ht['rustup'] -is [hashtable]) {
        foreach ($key in @($ht['rustup'].Keys)) {
          $old = $ht['rustup'][$key]
          if ($toolchainSet.ContainsKey($key)) {
            # check-suppress:suppression_doc: probe -- toolchain may not be installed; stderr suppressed for clean output.
            $versionOutput = & rustc "+$key" --version 2>$null
            if ($versionOutput) {
              # nightly pins carry a -YYYY-MM-DD archive suffix, so record the full
              # nightly-YYYY-MM-DD spec; stable and beta are pinned by version
              # (X.Y.Z), where a date suffix is invalid.
              if ($key -eq 'nightly' -or $key -match '^nightly-\d{4}-\d{2}-\d{2}$') {
                $match = [regex]::Match($versionOutput, 'nightly-\d{4}-\d{2}-\d{2}')
              } else {
                $match = [regex]::Match($versionOutput, '\d+\.\d+\.\d+')
              }
              if ($match.Success) {
                $new = $match.Value
                if (-not [string]::IsNullOrEmpty($new) -and $new -ne $old) {
                  Write-Update -Section 'rustup' -Key $key -OldValue $old -NewValue $new
                  $ht['rustup'][$key] = $new
                }
              }
            }
          }
        }
      }
    } else {
      Write-NucleusWarning 'rustup not found — skipping rustup section'
    }
  }

  if (Test-SectionEnabled 'psgallery') {
    if (Get-Command -Name 'pwsh' -ErrorAction SilentlyContinue) {  # check-suppress:suppression_doc: probe -- tool may not be installed on this platform; the else branch warns and skips the section
      if ($ht.ContainsKey('psgallery') -and $ht['psgallery'] -is [hashtable]) {
        foreach ($key in @($ht['psgallery'].Keys)) {
          $pin = $ht['psgallery'][$key]
          $isObjectPin = $pin -is [hashtable]
          $old = if ($isObjectPin) { $pin['version'] } else { $pin }
          # check-suppress:suppression_doc: probe -- module may not exist in PSGallery; stderr suppressed for clean output.
          $result = & pwsh -NoProfile -Command "Find-Module -Name '$key' | Select-Object -ExpandProperty Version" 2>$null
          if ($result) {
            $new = $result.Trim()
            # WHY: Find-Module renders its warnings on stdout, so an unreachable
            # PSGallery yields escape-coded noise; never write that as a pin.
            if (-not [string]::IsNullOrEmpty($new) -and $new -notmatch '^[0-9A-Za-z.+-]+$') {
              Write-NucleusWarning "psgallery.$key`: could not resolve a version — leaving the entry unchanged"
              continue
            }
            if (-not [string]::IsNullOrEmpty($new) -and $new -ne $old) {
              if ($isObjectPin) {
                # Recompute the nupkg hash so a bump never leaves a stale hash behind.
                $newHash = Get-PsgalleryNupkgHash -ModuleName $key -Version $new
                if ([string]::IsNullOrEmpty($newHash)) {
                  Write-NucleusWarning "psgallery.$key`: could not fetch the nupkg hash for $new — leaving the entry unchanged"
                  continue
                }
                Write-Update -Section 'psgallery' -Key $key -OldValue $old -NewValue $new
                $ht['psgallery'][$key] = @{ hash = $newHash; version = $new }
              } else {
                Write-Update -Section 'psgallery' -Key $key -OldValue $old -NewValue $new
                $ht['psgallery'][$key] = $new
              }
            }
          }
        }
      }
    } else {
      Write-NucleusWarning 'pwsh not found — skipping psgallery section'
    }
  }

  if (Test-SuggestionsEnabled 'suggestions.cursor') {
    $cursorOutput = $null
    # check-suppress:suppression_doc: probe whether tool is installed; Get-Command throws when absent.
    if (Get-Command -Name 'cursor' -ErrorAction SilentlyContinue) {
      # check-suppress:suppression_doc: probe -- tool may not be installed; stderr suppressed for clean output.
      $cursorOutput = & cursor --list-extensions --show-versions 2>$null
    } else {
      Write-NucleusWarning 'cursor not found — skipping suggestions.cursor section'
    }

    if ($cursorOutput) {
      # Build extension map from output lines "publisher.extension@version"
      $cursorExts = @{
      }
      foreach ($line in $cursorOutput) {
        $line = $line.Trim()
        if ([string]::IsNullOrEmpty($line)) { continue }
        $atIdx = $line.LastIndexOf('@')
        if ($atIdx -ge 0) {
          $pkg = $line.Substring(0, $atIdx)
          $ver = $line.Substring($atIdx + 1)
          if (-not [string]::IsNullOrEmpty($pkg) -and -not [string]::IsNullOrEmpty($ver)) {
            $cursorExts[$pkg] = $ver
          }
        }
      }

      if ($ht.ContainsKey('suggestions') -and $ht['suggestions'] -is [hashtable] -and $ht['suggestions'].ContainsKey('cursor') -and $ht['suggestions']['cursor'] -is [hashtable]) {
        foreach ($key in @($ht['suggestions']['cursor'].Keys)) {
          $old = $ht['suggestions']['cursor'][$key]
          if ($cursorExts.ContainsKey($key)) {
            $new = $cursorExts[$key]
            if (-not [string]::IsNullOrEmpty($new) -and $new -ne $old) {
              Write-Update -Section 'suggestions.cursor' -Key $key -OldValue $old -NewValue $new
              $ht['suggestions']['cursor'][$key] = $new
            }
          }
        }
      }
    }
  }

  if (Test-SuggestionsEnabled 'suggestions.cursor') {
    $cursorOutput = $null
    # check-suppress:suppression_doc: probe whether tool is installed; Get-Command throws when absent.
    if (Get-Command -Name 'cursor' -ErrorAction SilentlyContinue) {
      # check-suppress:suppression_doc: probe -- tool may not be installed; stderr suppressed for clean output.
      $cursorOutput = & cursor --list-extensions --show-versions 2>$null
    } else {
      Write-NucleusWarning 'cursor not found — skipping suggestions.cursor section'
    }

    if ($cursorOutput) {
      # Build extension map from output lines "publisher.extension@version"
      $cursorExts = @{}
      foreach ($line in $cursorOutput) {
        $line = $line.Trim()
        if ([string]::IsNullOrEmpty($line)) { continue }
        $atIdx = $line.LastIndexOf('@')
        if ($atIdx -ge 0) {
          $pkg = $line.Substring(0, $atIdx)
          $ver = $line.Substring($atIdx + 1)
          if (-not [string]::IsNullOrEmpty($pkg) -and -not [string]::IsNullOrEmpty($ver)) {
            $cursorExts[$pkg] = $ver
          }
        }
      }

      if ($ht.ContainsKey('suggestions') -and $ht['suggestions'] -is [hashtable] -and $ht['suggestions'].ContainsKey('cursor') -and $ht['suggestions']['cursor'] -is [hashtable]) {
        foreach ($key in @($ht['suggestions']['cursor'].Keys)) {
          $old = $ht['suggestions']['cursor'][$key]
          if ($cursorExts.ContainsKey($key)) {
            $new = $cursorExts[$key]
            if (-not [string]::IsNullOrEmpty($new) -and $new -ne $old) {
              Write-Update -Section 'suggestions.cursor' -Key $key -OldValue $old -NewValue $new
              $ht['suggestions']['cursor'][$key] = $new
            }
          }
        }
      }
    }
  }

  # Warn-only audit data (Windows installs --pre-release --force; POSIX uses flake.lock).
  if (Test-SuggestionsEnabled 'suggestions.vscode') {
    $vscodeOutput = $null
    # check-suppress:suppression_doc: probe whether tool is installed; Get-Command throws when absent.
    if (Get-Command -Name 'code' -ErrorAction SilentlyContinue) {
      # check-suppress:suppression_doc: probe -- tool may not be installed; stderr suppressed for clean output.
      $vscodeOutput = & code --list-extensions --show-versions 2>$null
    # check-suppress:suppression_doc: probe whether tool is installed; Get-Command throws when absent.
    } elseif (Get-Command -Name 'code-insiders' -ErrorAction SilentlyContinue) {
      # check-suppress:suppression_doc: probe -- tool may not be installed; stderr suppressed for clean output.
      $vscodeOutput = & code-insiders --list-extensions --show-versions 2>$null
    } else {
      Write-NucleusWarning 'code/code-insiders not found — skipping suggestions.vscode section'
    }

    if ($vscodeOutput) {
      # Build extension map from output lines "publisher.extension@version"
      $vscodeExts = @{}
      foreach ($line in $vscodeOutput) {
        $line = $line.Trim()
        if ([string]::IsNullOrEmpty($line)) { continue }
        $atIdx = $line.LastIndexOf('@')
        if ($atIdx -ge 0) {
          $pkg = $line.Substring(0, $atIdx)
          $ver = $line.Substring($atIdx + 1)
          if (-not [string]::IsNullOrEmpty($pkg) -and -not [string]::IsNullOrEmpty($ver)) {
            $vscodeExts[$pkg] = $ver
          }
        }
      }

      if ($ht.ContainsKey('suggestions') -and $ht['suggestions'] -is [hashtable] -and $ht['suggestions'].ContainsKey('vscode') -and $ht['suggestions']['vscode'] -is [hashtable]) {
        foreach ($key in @($ht['suggestions']['vscode'].Keys)) {
          $old = $ht['suggestions']['vscode'][$key]
          if ($vscodeExts.ContainsKey($key)) {
            $new = $vscodeExts[$key]
            if (-not [string]::IsNullOrEmpty($new) -and $new -ne $old) {
              Write-Update -Section 'suggestions.vscode' -Key $key -OldValue $old -NewValue $new
              $ht['suggestions']['vscode'][$key] = $new
            }
          }
        }
      }
    }
  }

  if (Test-SuggestionsEnabled 'suggestions.ollama') {
    # Point at the Ollama daemon directly, bypassing the LiteLLM proxy that
    # home.sessionVariables.OLLAMA_HOST (127.0.0.1:4000) normally routes to.
    if (Get-Command -Name 'ollama' -ErrorAction SilentlyContinue) {  # check-suppress:suppression_doc: probe -- tool may not be installed on this platform; the else branch warns and skips the section
      if ($ht.ContainsKey('suggestions') -and $ht['suggestions'] -is [hashtable] -and $ht['suggestions'].ContainsKey('ollama') -and $ht['suggestions']['ollama'] -is [hashtable]) {
        foreach ($hostName in $ht['suggestions']['ollama'].Keys) {
          $models = $ht['suggestions']['ollama'][$hostName]
          if ($models -isnot [System.Collections.IList]) { continue }

          for ($idx = 0; $idx -lt $models.Count; $idx++) {
            $entry = $models[$idx]
            $name = $entry['name']
            $tag = $entry['tag']
            if ([string]::IsNullOrEmpty($name) -or [string]::IsNullOrEmpty($tag)) { continue }

            $hasDigest = $entry.ContainsKey('digest')
            $oldDigest = if ($hasDigest) { $entry['digest'] } else { $null }

            $ollamaHostAddr = if ($env:NUCLEUS_OLLAMA_HOST) { $env:NUCLEUS_OLLAMA_HOST } else { # check-suppress:suppression_doc: probe -- services.json may not exist yet; falls back to default localhost port
            $svc = Get-Content -Raw (Join-Path $repoRoot 'src/modules/services.json') -ErrorAction SilentlyContinue | ConvertFrom-Json; if ($svc.ollama.network.default) { "$($svc.ollama.network.default.host):$($svc.ollama.network.default.port)" } else { '127.0.0.1:11434' } }
            try {
              $oldOllamaHost = $env:OLLAMA_HOST
              $env:OLLAMA_HOST = $ollamaHostAddr
              # check-suppress:suppression_doc: probe -- model may not exist in registry; stderr suppressed for clean output.
              $ollamaInfo = & ollama show "${name}:${tag}" --format json 2>$null
              $env:OLLAMA_HOST = $oldOllamaHost
              if ($ollamaInfo) {
                $ollamaJson = $ollamaInfo | Out-String | ConvertFrom-Json -Depth 10
                $newDigest = $ollamaJson.digest
                if (-not [string]::IsNullOrEmpty($newDigest) -and $newDigest -ne $oldDigest) {
                  Write-Update -Section "ollama ($hostName)" -Key "${name}:${tag}" -OldValue ($oldDigest ?? 'none') -NewValue $newDigest
                  $entry['digest'] = $newDigest
                }
              }
            } catch {
              Write-NucleusWarning "ollama show failed for ${name}:${tag}; keeping existing digest"
            }
          }
        }
      }
    } else {
      Write-NucleusWarning 'ollama not found — skipping ollama section'
    }
  }

  if (Test-SectionEnabled 'vm-setup.nixos-iso') {
    if ($ht.ContainsKey('vm-setup') -and $ht['vm-setup'].ContainsKey('nixos-iso') -and $ht['vm-setup']['nixos-iso'] -is [hashtable]) {
      foreach ($arch in @($ht['vm-setup']['nixos-iso'].Keys)) {
        $entry = $ht['vm-setup']['nixos-iso'][$arch]
        $oldUrl = $entry['url']
        $oldDigest = $entry['digest']

        $latestUrl = "https://channels.nixos.org/nixos-unstable/latest-nixos-minimal-${arch}.iso"
        try {
          $request = [System.Net.WebRequest]::Create($latestUrl)
          $request.Method = 'HEAD'
          $request.AllowAutoRedirect = $true
          $response = $request.GetResponse()
          $resolvedUrl = $response.ResponseUri.AbsoluteUri
          $response.Close()
        } catch {
          Write-NucleusWarning "could not resolve ${latestUrl} for ${arch}: $($_.Exception.Message)"
          continue
        }

        $sha256Url = "${resolvedUrl}.sha256"
        try {
          $sha256Content = (Invoke-WebRequest -Uri $sha256Url -UseBasicParsing).Content
          if ($sha256Content -match '^([0-9a-f]{64})') {
            $newSha256 = $Matches[1]
          } else {
            Write-NucleusWarning "could not parse checksum from ${sha256Url}"
            continue
          }
        } catch {
          Write-NucleusWarning "could not fetch checksum for ${arch}: $($_.Exception.Message)"
          continue
        }
        $newDigest = "sha256:${newSha256}"

        if ($oldUrl -ne $resolvedUrl -or $oldDigest -ne $newDigest) {
          Write-Update -Section 'vm-setup.nixos-iso' -Key $arch -OldValue ($oldDigest -replace '^sha256:', '') -NewValue "${newSha256:0:12}..."
          $ht['vm-setup']['nixos-iso'][$arch] = @{ url = $resolvedUrl; digest = $newDigest }
        }
      }
    }
  }

  if (Test-SectionEnabled 'vm-setup.tart-images') {
    if ($ht.ContainsKey('vm-setup') -and $ht['vm-setup'].ContainsKey('tart-images') -and $ht['vm-setup']['tart-images'] -is [hashtable]) {
      foreach ($osVersion in $ht['vm-setup']['tart-images'].Keys) {
        $entry = $ht['vm-setup']['tart-images'][$osVersion]
        $oldImage = $entry['image']
        $oldDigest = $entry['digest']
        if ([string]::IsNullOrEmpty($oldImage)) { continue }

        $imageRepo = $oldImage -replace '^ghcr\.io/', ''
        if ([string]::IsNullOrEmpty($imageRepo)) {
          Write-NucleusWarning "no image repo found for ${osVersion}, skipping"
          continue
        }

        try {
          $tokenResp = Invoke-RestMethod -Uri "https://ghcr.io/token?service=ghcr.io&scope=repository:${imageRepo}:pull"
          $token = $tokenResp.token

          $headers = @{
            'Authorization' = "Bearer $token"
            'Accept' = 'application/vnd.oci.image.index.v1+json, application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json'
          }
          $manifestResp = Invoke-WebRequest -Uri "https://ghcr.io/v2/${imageRepo}/manifests/latest" -Headers $headers -Method GET
          $newDigest = if ($manifestResp.Headers['Docker-Content-Digest']) {
            $manifestResp.Headers['Docker-Content-Digest'][0]
          } else { $null }

          if ([string]::IsNullOrEmpty($newDigest)) {
            Write-NucleusWarning "could not fetch digest for ${oldImage}, skipping"
            continue
          }

          if ($oldDigest -ne $newDigest) {
            Write-Update -Section 'vm-setup.tart-images' -Key $osVersion -OldValue "${oldDigest:0:20}..." -NewValue "${newDigest:0:20}..."
            $entry['digest'] = $newDigest
          }
        } catch {
          Write-NucleusWarning "error fetching digest for ${oldImage}: $($_.Exception.Message)"
        }
      }
    }
  }

  # --verify: compare the mutated lockfile against the file on disk and exit
  # without writing; the write path below stamps the timestamp instead.
  if ($Verify) {
    $newJson = ($ht | ConvertTo-Json -Depth 10)
    $oldJson = (Get-Content -Path $lockfileAbs -Raw -Encoding UTF8).Trim()
    if ($newJson -ne $oldJson) {
      Write-NucleusInfo 'lockfile out of date — changes would be made:'
      $oldLines = ($oldJson -split "`n")
      $newLines = ($newJson -split "`n")
      $diff = Compare-Object -ReferenceObject $oldLines -DifferenceObject $newLines
      foreach ($d in $diff) {
        $marker = if ($d.SideIndicator -eq '=>') { '+' } else { '-' }
        Write-NucleusInfo "${marker} $($d.InputObject)"
      }
      exit 1
    }
    Write-NucleusInfo 'lockfile is up to date.'
    exit 0
  }

  if (-not $changed) {
    Write-NucleusInfo 'no changes — lockfile up to date'
    return
  }

  $ht['updated'] = (Get-Date -Format 'yyyy-MM-ddTHH:mm:ssZ' -AsUTC)

  # depth 10 covers nested objects; ConvertTo-SortedJson matches the bash
  # writer's `jq -S`, and the trailing newline matches its printf contract.
  $outputJson = ($ht | ConvertTo-SortedJson -Depth 10) + [Environment]::NewLine

  $tmpFile = [System.IO.Path]::GetTempFileName()
  try {
    # Use UTF8 without BOM
    [System.IO.File]::WriteAllText($tmpFile, $outputJson, [System.Text.UTF8Encoding]::new($false))
    Move-Item -Path $tmpFile -Destination $lockfileAbs -Force
    Write-NucleusInfo "wrote ${lockfileRel}"
  } catch {
    if (Test-Path -Path $tmpFile) {
      Remove-Item -Path $tmpFile -Force
    }
    throw
  }
}

if ($Action -eq 'lockfile') {
  Invoke-LockfileBump -Sections $Sections -Verify:$Verify -VerifyInstalled:$VerifyInstalled -ListSections:$ListSections
} else {
  Invoke-UpdateAll -NoFlake:$NoFlake -NoSops:$NoSops
  Invoke-LockfileBump -Sections $Sections -Verify:$Verify -VerifyInstalled:$VerifyInstalled -ListSections:$ListSections
}

Write-NucleusInfo "update workflow completed"
