# Managed by nucleus; manual edits are overwritten on the next apply.
# POSIX: embedded by src/modules/pwsh.nix with the __NUCLEUS_*__ tokens emptied,
# leaving the `if ($IsWindows)` blocks inert. Windows: Sync-ShellProfile.ps1
# substitutes the PATH snippets and the LLVM bin directory.
# pi runs inside srt for filesystem and network isolation; pi-unrestricted skips it.

# Managed PATH: prepend/append dirs, empty on POSIX.
__NUCLEUS_PREPEND_PATH__
__NUCLEUS_APPEND_PATH__

# LiteLLM master key for env-ref clients (hermes key_env, opencode/cursor {env:...}, codex env_key).
# sops-nix materialises the keyfile on POSIX; Windows apply materialises it under ProgramData.
$litellmMasterKeyFile = if ($IsWindows) {
  Join-Path $env:ProgramData 'nucleus\secrets\env_litellm_master_key'
} else {
  '/run/secrets/env_litellm_master_key'
}
if (Test-Path -LiteralPath $litellmMasterKeyFile -PathType Leaf) {
  $litellmMasterKey = (Get-Content -LiteralPath $litellmMasterKeyFile -Raw).Trim()
  if (-not [string]::IsNullOrEmpty($litellmMasterKey)) {
    $env:LITELLM_MASTER_KEY = $litellmMasterKey
  } else {
    [Console]::Error.WriteLine('nucleus: env_litellm_master_key is empty; LITELLM_MASTER_KEY not exported')
  }
}

# File deletion safety: recycle on Windows, delegate to rip/safe-rm on POSIX.
# Applies on every host because pwsh is installable on all three (macOS, NixOS, Windows).
if (-not (Test-Path Variable:Script:OriginalRemoveItem)) {
  # check-suppress:suppression_doc: cmdlet may not exist in constrained environments.
  $script:OriginalRemoveItem = Get-Command Remove-Item -CommandType Cmdlet -ErrorAction SilentlyContinue
}

function Invoke-SafeDelete {
  [CmdletBinding(DefaultParameterSetName='Path', SupportsShouldProcess=$true)]
  param(
    [Parameter(Position=0, ValueFromPipeline=$true, ValueFromPipelineByPropertyName=$true)]
    [string[]]$Path,
    [Parameter(Position=0, ParameterSetName='LiteralPath', ValueFromPipelineByPropertyName=$true)]
    [string[]]$LiteralPath,
    [Switch]$Recurse,
    [Switch]$Force,
    [string]$Filter,
    [string[]]$Include,
    [string[]]$Exclude
  )
  begin {
    if ($IsWindows) {
      # check-suppress:suppression_doc: assembly may already be loaded.
      Add-Type -AssemblyName Microsoft.VisualBasic -ErrorAction SilentlyContinue
    }
    $isInteractive = $false
    try { $isInteractive = [Environment]::UserInteractive -and ($null -ne $Host.UI.RawUI) } catch { $isInteractive = $false }
  }
  process {
    [string[]]$targetPaths = @()
    if ($LiteralPath) { $targetPaths = @($LiteralPath) } else { $targetPaths = @($Path) }
    if ($targetPaths.Count -eq 0) { return }

    if (-not $IsWindows) {
      # POSIX backend: delegate to the platform safe alternative.
      $safeCmd = $null
      foreach ($candidate in @('safe-rm')) {
        # check-suppress:suppression_doc: safe-rm is optional; an absent candidate falls through to the original cmdlet
        $cmd = Get-Command $candidate -ErrorAction SilentlyContinue
        if ($cmd) { $safeCmd = $cmd; break }
      }
      if ($safeCmd) {
        & $safeCmd @targetPaths
        return
      }
      # Fallback: pass through to the original Remove-Item (no recycling available).
      $orig = $script:OriginalRemoveItem
      if ($orig) {
        $params = @{}
        if ($LiteralPath) { $params['LiteralPath'] = $LiteralPath } else { $params['Path'] = $Path }
        if ($Recurse) { $params['Recurse'] = $true }
        if ($Force) { $params['Force'] = $true }
        if ($Filter) { $params['Filter'] = $Filter }
        if ($Include) { $params['Include'] = $Include }
        if ($Exclude) { $params['Exclude'] = $Exclude }
        if ($PSBoundParameters.ContainsKey('WhatIf')) { $params['WhatIf'] = [bool]$PSBoundParameters['WhatIf'] }
        if ($PSBoundParameters.ContainsKey('Confirm')) { $params['Confirm'] = [bool]$PSBoundParameters['Confirm'] }
        & $orig @params
      }
      return
    }

    $allFilesystem = $true
    $resolvedItems = @()
    foreach ($p in $targetPaths) {
      try {
        if ($LiteralPath) {
          # check-suppress:suppression_doc: item may not exist; handled by null check below.
          $items = Get-Item -LiteralPath $p -Force -ErrorAction SilentlyContinue
        } else {
          # check-suppress:suppression_doc: item may not exist; handled by null check below.
          $items = Get-Item -Path $p -Force -ErrorAction SilentlyContinue
        }
        if (-not $items) {
          $allFilesystem = $false
          break
        }
        foreach ($item in $items) {
          if ($item.PSProvider.Name -ne 'FileSystem') {
            $allFilesystem = $false
            break
          }
          $resolvedItems += $item
        }
        if (-not $allFilesystem) { break }
      } catch {
        $allFilesystem = $false
        break
      }
    }

    if (-not $allFilesystem) {
      $orig = $script:OriginalRemoveItem
      if ($orig) {
        $params = @{}
        if ($LiteralPath) { $params['LiteralPath'] = $LiteralPath } else { $params['Path'] = $Path }
        if ($Recurse) { $params['Recurse'] = $true }
        if ($Force) { $params['Force'] = $true }
        if ($Filter) { $params['Filter'] = $Filter }
        if ($Include) { $params['Include'] = $Include }
        if ($Exclude) { $params['Exclude'] = $Exclude }
        if ($PSBoundParameters.ContainsKey('WhatIf')) { $params['WhatIf'] = [bool]$PSBoundParameters['WhatIf'] }
        if ($PSBoundParameters.ContainsKey('Confirm')) { $params['Confirm'] = [bool]$PSBoundParameters['Confirm'] }
        & $orig @params
        return
      }
    }

    if ($isInteractive -and $allFilesystem) {
      # WHY: Write-Information needs no host object and stays suppressible; $PSStyle
      # is an automatic variable in pwsh 7.2+, so the colour costs no import. The
      # gate mirrors the shared helpers: non-empty NO_COLOR wins, and colour also
      # needs a VT-capable terminal with stdout not redirected.
      $tip = '[SafeDelete] Routed to Recycle Bin. Tip: use rip for instant undo.'
      if ((Test-Path Variable:PSStyle) -and (-not $env:NO_COLOR) -and
        $Host.UI.SupportsVirtualTerminal -and (-not [Console]::IsOutputRedirected)) {
        $tip = "$($PSStyle.Foreground.Cyan)$tip$($PSStyle.Reset)"
      }
      Write-Information -MessageData $tip -InformationAction Continue
    }

    foreach ($item in $resolvedItems) {
      $itemPath = $item.ProviderPath
      if ($PSCmdlet.ShouldProcess($itemPath, 'Recycle')) {
        if ($item.PSIsContainer) {
          try { [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteDirectory($itemPath, 'OnlyErrorDialogs', 'SendToRecycleBin') } catch { throw }
        } else {
          try { [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile($itemPath, 'OnlyErrorDialogs', 'SendToRecycleBin') } catch { throw }
        }
      }
    }
  }
}

# check-suppress:suppression_doc: alias may not exist; idempotent cleanup.
Remove-Item alias:rm -Force -ErrorAction SilentlyContinue
# check-suppress:suppression_doc: alias may not exist; idempotent cleanup.
Remove-Item alias:del -Force -ErrorAction SilentlyContinue
# check-suppress:suppression_doc: alias may not exist; idempotent cleanup.
Remove-Item alias:rd -Force -ErrorAction SilentlyContinue
# check-suppress:suppression_doc: alias may not exist; idempotent cleanup.
Remove-Item alias:erase -Force -ErrorAction SilentlyContinue
# check-suppress:suppression_doc: alias may not exist; idempotent cleanup.
Remove-Item alias:ri -Force -ErrorAction SilentlyContinue
# check-suppress:suppression_doc: alias may not exist; idempotent cleanup.
Remove-Item alias:rmdir -Force -ErrorAction SilentlyContinue
# check-suppress:suppression_doc: alias may not exist; idempotent cleanup.
Remove-Item alias:unlink -Force -ErrorAction SilentlyContinue
# check-suppress:suppression_doc: alias may not exist; idempotent cleanup.
Remove-Item alias:shred -Force -ErrorAction SilentlyContinue
# check-suppress:suppression_doc: alias may not exist; idempotent cleanup.
Remove-Item alias:Remove-Item -Force -ErrorAction SilentlyContinue
Set-Alias rm Invoke-SafeDelete -Force
Set-Alias del Invoke-SafeDelete -Force
Set-Alias rd Invoke-SafeDelete -Force
Set-Alias erase Invoke-SafeDelete -Force
Set-Alias ri Invoke-SafeDelete -Force
Set-Alias rmdir Invoke-SafeDelete -Force
Set-Alias unlink Invoke-SafeDelete -Force
Set-Alias shred Invoke-SafeDelete -Force
Set-Alias Remove-Item Invoke-SafeDelete -Force


if ($IsWindows) {
  # WHY: conditional: secret file may be absent before apply has materialized it.
  $_rclonePassFile = Join-Path $HOME "AppData\Local\nucleus\secrets\rclone-config-pass"
  if (Test-Path -Path $_rclonePassFile -PathType Leaf) {
    # check-suppress:suppression_doc: file may not exist yet (first provision); absence is expected and handled downstream.
    $env:RCLONE_CONFIG_PASS = (Get-Content -Path $_rclonePassFile -Raw -ErrorAction SilentlyContinue).Trim()
    # check-suppress:suppression_doc: resource may already be released; idempotent cleanup, not error swallowing.
    Remove-Variable -Name _rclonePassFile -ErrorAction SilentlyContinue
  }
  # Session PATH only. CC/CXX/LD are set at Machine scope in system/env.dsc.yml;
  # source: src/modules/lib/env-secrets.nix.
  $llvmBinDir = "__NUCLEUS_LLVM_BIN_DIR__"
  if ((Test-Path $llvmBinDir) -and ($env:PATH -notlike "*$llvmBinDir*")) {
    $env:PATH = "$env:PATH;$llvmBinDir"
  }
  function Test-NucleusAgentSession {
    if (Test-Path env:AGENT) { return $true }
    if (Test-Path env:AI_AGENT) { return $true }
    if (Test-Path env:VSCODE_AGENT) { return $true }
    if (Test-Path env:CLAUDECODE) { return $true }
    if (Test-Path env:CLAUDE_CODE) { return $true }
    if (Test-Path env:CURSOR_AGENT) { return $true }
    if (Test-Path env:GOOSE_TERMINAL) { return $true }
    if (Test-Path env:CLINE_ACTIVE) { return $true }
    if (Test-Path env:GEMINI_CLI) { return $true }
    if (Test-Path env:CODEX_SANDBOX) { return $true }
    if (Test-Path env:TRAE_AI_SHELL_ID) { return $true }
    if (Test-Path env:AUGMENT_AGENT) { return $true }
    if (Test-Path env:NUCLEUS_AGENT_SESSION) { return $true }
    if (Test-Path env:OPENCODE_CLIENT) { return $true }
    if (Test-Path "/opt/.devin") { return $true }
    if (Test-Path "C:\opt\.devin") { return $true }
    return $false
  }
}

# direnv: load per-directory environments defined in .envrc files.
# check-suppress:suppression_doc: tool-availability guard -- direnv may not be installed
if (Get-Command direnv -ErrorAction SilentlyContinue) {
  . ([ScriptBlock]::Create((& direnv hook pwsh | Out-String)))
}

if (Get-Module -ListAvailable -Name PSReadLine) {
  Import-Module PSReadLine
  Set-PSReadLineOption -PredictionSource History
  Set-PSReadLineOption -PredictionViewStyle ListView
  Set-PSReadLineKeyHandler -Key Tab -Function MenuComplete
  Set-PSReadLineOption -HistoryNoDuplicates
  Set-PSReadLineOption -AddToHistoryHandler {
    param($line)
    $line -notmatch '^\s'
  }
}

# zoxide: smart directory navigation learned from visit history.
# check-suppress:suppression_doc: tool-availability guard -- zoxide may not be installed
if (Get-Command zoxide -ErrorAction SilentlyContinue) {
  . ([ScriptBlock]::Create((& zoxide init powershell | Out-String)))
}

# Starship prompt: cross-shell prompt with git/nix/status info.
# check-suppress:suppression_doc: tool-availability guard -- starship may not be installed
if (Get-Command starship -ErrorAction SilentlyContinue) {
  . ([ScriptBlock]::Create((& starship init powershell | Out-String)))
}

if (Test-NucleusAgentSession) {
  # check-suppress:suppression_doc: module may not be loaded in non-interactive sessions
  Remove-Module PSReadLine -ErrorAction SilentlyContinue
  $ConfirmPreference = 'None'
  function prompt { "PS> " }
}

# check-suppress:suppression_doc: tool-availability guard -- pay-respects may not be installed
if ([Environment]::UserInteractive -and -not (Test-NucleusAgentSession) -and (Get-Command pay-respects -ErrorAction SilentlyContinue)) {
  . ([ScriptBlock]::Create((& pay-respects pwsh --alias | Out-String)))
}

# prek: install repository-local Git hooks automatically the first time a
# shell session enters a repo that opted into prek via prek.toml.
# `prek install --quiet` is idempotent and self-healing (it always rewrites the
# managed shims), so we run it at most once per session per repo and cache
# both success and failure to avoid per-prompt retries.
$script:__nucleusPrekCheckedRepos = @{}
$script:__nucleusPrekInstallInProgress = $false
function Invoke-PrekHookInstallIfNeeded {
  # Get-Command is a presence probe here; absence is expected on unmanaged
  # shells, and the function returns immediately after the check.
  # check-suppress:suppression_doc: tool-availability guard -- git may not be installed
  if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    return
  }
  # check-suppress:suppression_doc: tool-availability guard -- prek may not be installed
  if (-not (Get-Command prek -ErrorAction SilentlyContinue)) {
    return
  }

  # git rev-parse is a repo-membership probe here; suppress the expected
  # stderr from non-repository directories and branch on the result.
  # check-suppress:suppression_doc: repo-membership probe -- expected stderr outside a git repo
  $repoRootOutput = & git -C (Get-Location).Path rev-parse --show-toplevel 2>$null
  if ($null -eq $repoRootOutput) {
    return
  }
  $repoRoot = ($repoRootOutput | Out-String).Trim()
  if ([string]::IsNullOrWhiteSpace($repoRoot)) {
    return
  }

  $prekConfigPath = Join-Path $repoRoot "prek.toml"
  if (-not (Test-Path -Path $prekConfigPath -PathType Leaf)) {
    return
  }
  if ($script:__nucleusPrekInstallInProgress) {
    return
  }
  if ($script:__nucleusPrekCheckedRepos.ContainsKey($repoRoot)) {
    return
  }

  $script:__nucleusPrekInstallInProgress = $true
  Push-Location $repoRoot
  try {
    & prek install --quiet
    if ($LASTEXITCODE -ne 0) {
      throw "prek install failed with exit code $LASTEXITCODE"
    }

    $script:__nucleusPrekCheckedRepos[$repoRoot] = $true
  }
  catch {
    Write-Warning "prek: warning: failed to install hooks in $repoRoot — $($_.Exception.Message)"
    $script:__nucleusPrekCheckedRepos[$repoRoot] = $true
  }
  finally {
    $script:__nucleusPrekInstallInProgress = $false
    Pop-Location
  }
}

if (-not $script:__nucleusPrekPromptWrapped) {
  $script:__nucleusPrekPromptWrapped = $true
  $script:__nucleusPrekPreviousPrompt = if (Test-Path Function:\prompt) {
    (Get-Command prompt -CommandType Function).ScriptBlock
  } else {
    $null
  }

  function global:prompt {
    Invoke-PrekHookInstallIfNeeded
    if ($null -ne $script:__nucleusPrekPreviousPrompt) {
      & $script:__nucleusPrekPreviousPrompt
    } else {
      "PS $(Get-Location)> "
    }
  }
}

Invoke-PrekHookInstallIfNeeded

# check-suppress:suppression_doc: tool-availability guard -- fzf may not be installed
if ((Get-Command fzf -ErrorAction SilentlyContinue) -and (Get-Module -ListAvailable -Name PSReadLine)) {
  Set-PSReadLineKeyHandler -Key "Ctrl+r" -ScriptBlock {
    $line = $null
    $cursor = $null
    [Microsoft.PowerShell.PSConsoleReadLine]::GetBufferState([ref]$line, [ref]$cursor)
    $histFile = (Get-PSReadLineOption).HistorySavePath
    # check-suppress:suppression_doc: history file may not exist if PSReadLine was never used
    $selected = Get-Content -Path $histFile -ErrorAction SilentlyContinue |
      Where-Object { $_ } | Sort-Object -Unique |
      & fzf --tac --no-sort --height 40% --query $line
    if ($LASTEXITCODE -eq 0 -and $selected) {
      [Microsoft.PowerShell.PSConsoleReadLine]::RevertLine()
      [Microsoft.PowerShell.PSConsoleReadLine]::Insert($selected)
    }
  }
}

# Naming conventions:
# - Prefix = base git command (all `git log` aliases start with `-gl`).
# - `-gca*` = amend (every alias starting with `-gca` expands to `git commit --amend ...`).
# - No casing distinction (case-insensitive on Windows).
# - Double letter = more: more verbose, more forceful, or full form.
# - All options MUST use long form (--patch, --all, --message, etc.). See aliases.nix header.
function Add-ShellAlias {
  param([string]$Name, [scriptblock]$Value)
  # check-suppress:suppression_doc: Set-Item returns Nothing, discarded
  Set-Item -Path "Function:global:$Name" -Value $Value
}
Add-ShellAlias '-g' { & git @Args }
Add-ShellAlias '-ga' { & git add @Args }
Add-ShellAlias '-gap' { & git add --patch @Args }
Add-ShellAlias '-gb' { & git branch @Args }
Add-ShellAlias '-gba' { & git branch --all @Args }
Add-ShellAlias '-gbd' { & git branch --delete @Args }
Add-ShellAlias '-gbdd' { & git branch --delete --force @Args }
Add-ShellAlias '-gbm' { & git branch --move @Args }
Add-ShellAlias '-gc' { & git commit @Args }
Add-ShellAlias '-gca' { & git commit --amend @Args }
Add-ShellAlias '-gcaa' { & git commit --all --amend @Args }
Add-ShellAlias '-gcam' { & git commit --amend --message @Args }
Add-ShellAlias '-gcl' { & git clone @Args }
# git clean matrix: prefix = force level, suffix = ignore scope (see aliases.nix).
Add-ShellAlias '-gclean' { & git clean --dry-run -d @Args }
Add-ShellAlias '-gcleanf' { & git clean --force -d @Args }
Add-ShellAlias '-gcleanff' { & git clean --force --force -d @Args }
Add-ShellAlias '-gcleanffx' { & git clean --force --force -d -x @Args }
Add-ShellAlias '-gcleanffxx' { & git clean --force --force -d -X @Args }
Add-ShellAlias '-gcleanfx' { & git clean --force -d -x @Args }
Add-ShellAlias '-gcleanfxx' { & git clean --force -d -X @Args }
Add-ShellAlias '-gcleanx' { & git clean --dry-run -d -x @Args }
Add-ShellAlias '-gcleanxx' { & git clean --dry-run -d -X @Args }
Add-ShellAlias '-gcm' { & git commit --message @Args }
Add-ShellAlias '-gcma' { & git commit --all --message @Args }
Add-ShellAlias '-gco' { & git checkout @Args }
Add-ShellAlias '-gcob' { & git checkout --branch @Args }
Add-ShellAlias '-gd' { & git diff @Args }
Add-ShellAlias '-gdc' { & git diff --cached @Args }
Add-ShellAlias '-gds' { & git diff --stat @Args }
Add-ShellAlias '-gf' { & git fetch @Args }
Add-ShellAlias '-gfa' { & git fetch --all @Args }
Add-ShellAlias '-gff' { & git fetch --force @Args }
Add-ShellAlias '-gg' { & git grep @Args }
Add-ShellAlias '-gl' { & git log --oneline --decorate --graph @Args }
Add-ShellAlias '-gla' { & git log --oneline --decorate --graph --all @Args }
Add-ShellAlias '-gll' { & git log --decorate --graph --show-signature --stat @Args }
Add-ShellAlias '-glla' { & git log --decorate --graph --show-signature --stat --all @Args }
Add-ShellAlias '-glp' { & git log --oneline --decorate --graph --patch @Args }
Add-ShellAlias '-gls' { & git log --oneline --decorate --graph --stat @Args }
Add-ShellAlias '-gm' { & git merge @Args }
Add-ShellAlias '-gma' { & git merge --abort @Args }
Add-ShellAlias '-gmnff' { & git merge --no-ff @Args }
Add-ShellAlias '-gp' { & git push @Args }
Add-ShellAlias '-gpf' { & git push --force-with-lease @Args }
Add-ShellAlias '-gpff' { & git push --force @Args }
Add-ShellAlias '-gpl' { & git pull @Args }
Add-ShellAlias '-gplf' { & git pull --force @Args }
Add-ShellAlias '-gplo' { & git pull origin @Args }
Add-ShellAlias '-gplr' { & git pull --rebase @Args }
Add-ShellAlias '-gpo' { & git push origin @Args }
Add-ShellAlias '-gr' { & git remote @Args }
Add-ShellAlias '-grb' { & git rebase @Args }
Add-ShellAlias '-grba' { & git rebase --abort @Args }
Add-ShellAlias '-grbc' { & git rebase --continue @Args }
Add-ShellAlias '-grbi' { & git rebase --interactive @Args }
Add-ShellAlias '-grbm' { & git rebase main @Args }
Add-ShellAlias '-grbo' { & git rebase --onto @Args }
Add-ShellAlias '-grbs' { & git rebase --skip @Args }
Add-ShellAlias '-grev' { & git revert @Args }
Add-ShellAlias '-grs' { & git reset @Args }
Add-ShellAlias '-grsh' { & git reset --soft HEAD~ @Args }
Add-ShellAlias '-grshh' { & git reset --hard HEAD~ @Args }
Add-ShellAlias '-grv' { & git remote --verbose @Args }
Add-ShellAlias '-gs' { & git status --short --branch @Args }
Add-ShellAlias '-gsh' { & git show @Args }
Add-ShellAlias '-gss' { & git status @Args }
# WHY: bare `git stash` (not `push`): no-arg still pushes (default subcommand),
# and any stash subcommand works via args (e.g. `-gst list`).
Add-ShellAlias '-gst' { & git stash @Args }
Add-ShellAlias '-gstd' { & git stash drop @Args }
Add-ShellAlias '-gstl' { & git stash list @Args }
Add-ShellAlias '-gstp' { & git stash pop @Args }
Add-ShellAlias '-gstsh' { & git stash show --patch @Args }
Add-ShellAlias '-gsw' { & git switch @Args }
Add-ShellAlias '-gswc' { & git switch --create @Args }
Add-ShellAlias '-gt' { & git tag @Args }
Add-ShellAlias '-gtd' { & git tag --delete @Args }
Add-ShellAlias '-gtl' { & git tag --list @Args }

function Invoke-NucleusGhostscript {
  # check-suppress:suppression_doc: tool-availability guard -- Ghostscript CLI may not be installed
  if (Get-Command gs -ErrorAction SilentlyContinue) {
    & gs @Args
    return
  }
  # check-suppress:suppression_doc: tool-availability guard -- Ghostscript CLI may not be installed
  if (Get-Command gswin64c -ErrorAction SilentlyContinue) {
    & gswin64c @Args
    return
  }
  # check-suppress:suppression_doc: tool-availability guard -- Ghostscript CLI may not be installed
  if (Get-Command gswin32c -ErrorAction SilentlyContinue) {
    & gswin32c @Args
    return
  }
  throw "Ghostscript CLI not found. Expected one of: gs, gswin64c, gswin32c"
}

Add-ShellAlias '-optimize-pdf-default' { Invoke-NucleusGhostscript -sDEVICE=pdfwrite -dCompatibilityLevel=2.0 -dPDFSETTINGS=/default  -dNOPAUSE -dQUIET -dBATCH @Args }
Add-ShellAlias '-optimize-pdf-prepress' { Invoke-NucleusGhostscript -sDEVICE=pdfwrite -dCompatibilityLevel=2.0 -dPDFSETTINGS=/prepress -dNOPAUSE -dQUIET -dBATCH @Args }
Add-ShellAlias '-optimize-pdf-printer' { Invoke-NucleusGhostscript -sDEVICE=pdfwrite -dCompatibilityLevel=2.0 -dPDFSETTINGS=/printer  -dNOPAUSE -dQUIET -dBATCH @Args }
Add-ShellAlias '-optimize-pdf-ebook' { Invoke-NucleusGhostscript -sDEVICE=pdfwrite -dCompatibilityLevel=2.0 -dPDFSETTINGS=/ebook    -dNOPAUSE -dQUIET -dBATCH @Args }
Add-ShellAlias '-optimize-pdf-screen' { Invoke-NucleusGhostscript -sDEVICE=pdfwrite -dCompatibilityLevel=2.0 -dPDFSETTINGS=/screen   -dNOPAUSE -dQUIET -dBATCH @Args }

Add-ShellAlias '-strip-metadata' { Invoke-NucleusExifTool -all= @Args }

# check-suppress:suppression_doc: tool-availability guard -- eza may not be installed
if (Get-Command eza -ErrorAction SilentlyContinue) {
  Add-ShellAlias '-la' { & eza --long --all @Args }
  Add-ShellAlias '-ll' { & eza --long --all @Args }
} else {
  Add-ShellAlias '-la' { Get-ChildItem -Force @Args }
  Add-ShellAlias '-ll' { Get-ChildItem -Force @Args }
}

# check-suppress:suppression_doc: tool-availability guard -- bun may not be installed
if (Get-Command bun -ErrorAction SilentlyContinue) {
  Add-ShellAlias '-n' { & bun @Args }
  Add-ShellAlias '-na' { & bun add @Args }
  Add-ShellAlias '-nb' { & bun build @Args }
  Add-ShellAlias '-nc' { & bun create @Args }
  Add-ShellAlias '-nci' { & bun ci @Args }
  Add-ShellAlias '-ncl' { & bun clean @Args }
  Add-ShellAlias '-nf' { & bun fmt @Args }
  Add-ShellAlias '-nff' { & bun format @Args }
  Add-ShellAlias '-ni' { & bun install @Args }
  Add-ShellAlias '-nl' { & bun link @Args }
  Add-ShellAlias '-no' { & bun outdated @Args }
  Add-ShellAlias '-nr' { & bun run @Args }
  Add-ShellAlias '-nrm' { & bun remove @Args }
  Add-ShellAlias '-nt' { & bun test @Args }
  Add-ShellAlias '-nu' { & bun update @Args }
  Add-ShellAlias '-nup' { & bun upgrade @Args }
  Add-ShellAlias '-nw' { & bun why @Args }
  Add-ShellAlias '-nx' { & bun x @Args }
}

Add-ShellAlias '-v' { & nvim @Args }

function Test-NucleusPythonScopeActive {
  return (-not [string]::IsNullOrWhiteSpace($env:VIRTUAL_ENV)) -or (-not [string]::IsNullOrWhiteSpace($env:CONDA_PREFIX))
}

function Invoke-NucleusPythonScopedTool {
  param(
    [Parameter(Mandatory = $true)]
    [string]$ToolName,

    [Parameter(ValueFromRemainingArguments = $true)]
    [object[]]$ToolArguments
  )

  if (-not (Test-NucleusPythonScopeActive)) {
    return $false
  }

  # check-suppress:suppression_doc: tool-availability guard -- tool may not be installed in venv
  $application = Get-Command -Name $ToolName -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($null -eq $application) {
    return $false
  }

  & $application.Source @ToolArguments
  return $true
}

function python {
  if (Invoke-NucleusPythonScopedTool -ToolName "python" @Args) {
    return
  }
  if ($IsWindows) {
    # Pass through only to the WinGet-managed Python from this repo.
    $nucleusPythonPath = Join-Path $env:LOCALAPPDATA "Programs\Python\Python313\python.exe"
    if (Test-Path $nucleusPythonPath) {
      & $nucleusPythonPath @Args
      return
    }
  }
  Write-Warning "shell: warning: system-wide Python is banned to prevent accidental modifications."
  Write-Warning "         Use one of these approaches instead:"
  Write-Warning "         - nix develop     (activate project devShell with scoped Python)"
  Write-Warning "         - uv run <cmd>    (run Python via uv package manager)"
  Write-Warning "         - uv venv         (create per-project venv managed by uv)"
  $venvHint = if ($IsWindows) { '.\venv\Scripts\python' } else { './venv/bin/python' }
  Write-Warning "         - $venvHint (use pre-existing project venv)"
  return 1
}
function python3 {
  if (Invoke-NucleusPythonScopedTool -ToolName "python3" @Args) {
    return
  }
  python @Args
}
function pip {
  if (Invoke-NucleusPythonScopedTool -ToolName "pip" @Args) {
    return
  }
  Write-Warning "shell: warning: system-wide pip is banned to prevent breaking system dependencies."
  Write-Warning "         Use one of these approaches instead:"
  Write-Warning "         - nix develop     (activate project devShell with scoped Python+pip)"
  Write-Warning "         - uv pip install  (use uv to manage project dependencies)"
  Write-Warning "         - uv venv         (create per-project venv managed by uv)"
  $venvHint = if ($IsWindows) { '.\venv\Scripts\pip' } else { './venv/bin/pip' }
  Write-Warning "         - $venvHint (use pre-existing project venv)"
  return 1
}
function pip3 {
  if (Invoke-NucleusPythonScopedTool -ToolName "pip3" @Args) {
    return
  }
  pip @Args
}

function npm {
  Write-Warning "shell: warning: system-wide npm is not used in this environment."
  Write-Warning "         Use bun equivalents instead:"
  Write-Warning "         - bun install     (install packages)"
  Write-Warning "         - bun add <pkg>   (add a dependency)"
  Write-Warning "         - bun x <cmd>     (run one-shot package commands, replaces npx)"
  Write-Warning "         - bun run         (run package.json scripts)"
  Write-Warning "         Shell shortcuts -n* (bun) also work."
  return 1
}
function npx {
  Write-Warning "shell: warning: system-wide npx is not used in this environment."
  Write-Warning "         Use bun x <cmd> for one-shot package execution instead."
  return 1
}
function node {
  # check-suppress:SuppressMessageAttribute: PSAvoidOverwritingBuiltInCmdlets -- intentional: shadows native node; warns to use bun equivalents
  [System.Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSAvoidOverwritingBuiltInCmdlets', '')]
  param()
  Write-Warning "shell: warning: system-wide Node.js is not used in this environment."
  Write-Warning "         Use bun as the JavaScript runtime instead:"
  Write-Warning "         - bun <script>   (run a script)"
  Write-Warning "         - bun run        (run package.json scripts)"
  return 1
}
function corepack {
  Write-Warning "shell: warning: corepack is not used in this environment."
  Write-Warning "         Use bun for package management instead."
  return 1
}

function Invoke-NucleusManagedDevTool {
  param(
    [Parameter(Mandatory = $true)]
    [string]$ToolName,

    [Parameter(Mandatory = $false)]
    [string]$FallbackBinDirectory,

    [Parameter(ValueFromRemainingArguments = $true)]
    [object[]]$ToolArguments
  )

  # check-suppress:suppression_doc: presence probe -- tool may be absent; conditional branch handles the result immediately.
  $application = Get-Command -Name $ToolName -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($IsWindows -and $null -eq $application) {
    return $false
  }

  if ($env:DIRENV_DIR) {
    # check-suppress:suppression_doc: tool-availability guard -- tool may not be in direnv PATH
    if ($null -ne $application) {
      & $application.Source @ToolArguments
      return $true
    }
  }

  if ($ToolName -in @('cargo', 'rustc') -and (Test-Path -Path (Join-Path (Get-Location).Path 'rust-toolchain.toml') -PathType Leaf)) {
    # check-suppress:suppression_doc: tool-availability guard -- tool may not be in project context
    if ($null -ne $application) {
      & $application.Source @ToolArguments
      return $true
    }
  }

  if (-not [string]::IsNullOrWhiteSpace($FallbackBinDirectory)) {
    $fallbackToolPath = Join-Path $FallbackBinDirectory $ToolName
    if (Test-Path -Path $fallbackToolPath -PathType Leaf) {
      & $fallbackToolPath @ToolArguments
      return $true
    }
  }

  return $false
}

function bun {
  $fallbackBinDirectory = if ($IsWindows) { $null } else { "${NUCLEUS_DEFAULT_DEV_TOOLS}/bin" }
  if (Invoke-NucleusManagedDevTool -ToolName "bun" -FallbackBinDirectory $fallbackBinDirectory @Args) {
    return
  }
  Write-Warning "shell: warning: managed bun is unavailable right now."
  Write-Warning "         For development, use one of these managed entrypoints:"
  Write-Warning "         - Enter a project directory with .envrc (direnv auto-loads the devShell)"
  Write-Warning "         - Or use the user-scoped default toolchain installed by nucleus apply"
  Write-Warning "         Shell shortcuts -n* (bun) also work inside a devShell."
  return 1
}
function cargo {
  $fallbackBinDirectory = if ($IsWindows) { $null } else { "${NUCLEUS_DEFAULT_DEV_TOOLS}/bin" }
  if (Invoke-NucleusManagedDevTool -ToolName "cargo" -FallbackBinDirectory $fallbackBinDirectory @Args) {
    return
  }
  Write-Warning "shell: warning: managed cargo is unavailable right now."
  Write-Warning "         For Rust development, use one of these managed entrypoints:"
  Write-Warning "         - Enter a project directory with .envrc (direnv auto-loads the devShell)"
  Write-Warning "         - Or add a rust-toolchain.toml file to this directory"
  return 1
}
function rustc {
  $fallbackBinDirectory = if ($IsWindows) { $null } else { "${NUCLEUS_DEFAULT_DEV_TOOLS}/bin" }
  if (Invoke-NucleusManagedDevTool -ToolName "rustc" -FallbackBinDirectory $fallbackBinDirectory @Args) {
    return
  }
  Write-Warning "shell: warning: managed rustc is unavailable right now."
  Write-Warning "         For Rust development, use one of these managed entrypoints:"
  Write-Warning "         - Enter a project directory with .envrc (direnv auto-loads the devShell)"
  Write-Warning "         - Or add a rust-toolchain.toml file to this directory"
  return 1
}
function uv {
  $fallbackBinDirectory = if ($IsWindows) { $null } else { "${NUCLEUS_DEFAULT_DEV_TOOLS}/bin" }
  if (Invoke-NucleusManagedDevTool -ToolName "uv" -FallbackBinDirectory $fallbackBinDirectory @Args) {
    return
  }
  Write-Warning "shell: warning: managed uv is unavailable right now."
  Write-Warning "         For Python development, use one of these managed entrypoints:"
  Write-Warning "         - Enter a project directory with .envrc (direnv auto-loads the devShell)"
  Write-Warning "         - Or use the user-scoped default toolchain installed by nucleus apply"
  return 1
}

function pi {
  # check-suppress:suppression_doc: probe whether srt is installed; throws when absent
  if (-not (Get-Command srt -ErrorAction SilentlyContinue)) {
    Write-Error "srt (sandbox-runtime) is required but not installed. Run 'nucleus-apply' to install it." -ErrorAction Stop
  }
  # WHY: srt parses its own options (-h, -V, -d, -s, -c, --control-fd) wherever
  #      they appear, so without "--" a plain `pi --help` prints srt's help and
  #      `pi -c <arg>` loses the argument without an error.
  # WHY: nodejs-24 spends only 250 ms per address family before starting the
  #      next. Where an IPv6 attempt answers EHOSTUNREACH at once, the IPv4
  #      attempt is still dialling when that window closes, so node cancels it
  #      and reports ETIMEDOUT, and srt's CONNECT proxy answers 502 for an
  #      allowlisted host. The wider window keeps address racing on, so an
  #      IPv6-only network still works.
  $nodeOptionsFlag = '--network-family-autoselection-attempt-timeout=10000'
  $previousNodeOptions = $env:NODE_OPTIONS
  if ($previousNodeOptions) {
    $env:NODE_OPTIONS = "$previousNodeOptions $nodeOptionsFlag"
  } else {
    $env:NODE_OPTIONS = $nodeOptionsFlag
  }
  try {
    srt command pi -- @args
    $exitCode = $LASTEXITCODE
  } finally {
    # WHY: $env: is process-wide, so the caller's own node children must not
    #      inherit a sandbox-only flag.
    $env:NODE_OPTIONS = $previousNodeOptions
  }
  $global:LASTEXITCODE = $exitCode
}

function pi-unrestricted {
  # check-suppress:SuppressMessageAttribute: PSUseApprovedVerbs -- name is the user-facing command that bypasses the srt sandbox; renaming would break muscle memory
  [System.Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseApprovedVerbs', '')]
  param()
  # WHY: calling `pi` here would re-enter the wrapper above and stay sandboxed.
  #      Every PATH entry carries its own pi under Nix, so the first application
  #      is the one a bare lookup resolves to.
  # check-suppress:suppression_doc: probe whether pi is installed; throws when absent
  $piApplication = Get-Command pi -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
  if (-not $piApplication) {
    Write-Error "pi is not installed. Run 'nucleus-apply' to install it." -ErrorAction Stop
  }
  & $piApplication.Source @args
}


# --- BEGIN GENERATED completer flag inventory ---
# GENERATED by src/scripts/completions/gen-completions.ps1 - do not hand-edit.
$nucleusAiFlags = @(
  '--ai-profile',
  '--dry-run',
  '--gc-only',
  '--help',
  '--json',
  '--no-gc-only',
  '--ollama-profile',
  '--profile'
)

$nucleusApplyFlags = @(
  '--ai-sync',
  '--health-check',
  '--help',
  '--history',
  '--json',
  '--log-health',
  '--min-free-bytes',
  '--no-ai-sync',
  '--no-health-check',
  '--no-replica-sync',
  '--no-secret-health',
  '--no-store-audit',
  '--no-vm-setup',
  '--no-vm-sync',
  '--replica-sync',
  '--secret-health',
  '--store-audit',
  '--target-user',
  '--username',
  '--vm-setup',
  '--vm-sync'
)

$nucleusBootstrapFlags = @(
  '--ai-sync',
  '--apply',
  '--force-admin',
  '--help',
  '--no-ai-sync',
  '--no-apply',
  '--no-replica-sync',
  '--replica-sync',
  '--with-check-deps'
)

$nucleusCheckFlags = @(
  '--fail-fast',
  '--full',
  '--help',
  '--list-steps',
  '--no-fail-fast',
  '--no-verbose',
  '--online',
  '--only-steps',
  '--scoped',
  '--validate-only',
  '--verbose'
)

$nucleusCloudFlags = @(
  '--apply',
  '--dry-run',
  '--help',
  '--json',
  '--list-replicas',
  '--no-apply',
  '--replica-id',
  '--repo-root'
)

$nucleusConfigFlags = @(
  '--help',
  '--json'
)

$nucleusGcFlags = @(
  '--compress',
  '--dry-run',
  '--expiry',
  '--git-cache-gc',
  '--harness',
  '--help',
  '--json',
  '--kind',
  '--lines',
  '--list-logs',
  '--log',
  '--log-compress',
  '--log-gc',
  '--log-max-files',
  '--log-max-size',
  '--max-files',
  '--max-size',
  '--no-dry-run',
  '--no-git-cache-gc',
  '--no-log-gc',
  '--no-ollama-gc',
  '--no-sccache-gc',
  '--no-scoop-gc',
  '--no-tool-cache-gc',
  '--no-vm-data-gc',
  '--no-vm-gc',
  '--no-wallpaper-gc',
  '--note',
  '--ollama-gc',
  '--sccache-gc',
  '--scoop-gc',
  '--scope',
  '--since',
  '--tool-cache-gc',
  '--vm-data-gc',
  '--vm-gc',
  '--wallpaper-gc'
)

$nucleusLogsFlags = @(
  '--compress',
  '--dry-run',
  '--expiry',
  '--harness',
  '--help',
  '--json',
  '--kind',
  '--lines',
  '--list-logs',
  '--log',
  '--max-files',
  '--max-size',
  '--note',
  '--scope',
  '--since'
)

$nucleusPackagesFlags = @(
  '--help'
)

$nucleusSvcFlags = @(
  '--disable',
  '--enable',
  '--help',
  '--json',
  '--lines',
  '--list-endpoints',
  '--list-services',
  '--raw',
  '--since',
  '--system',
  '--unblock',
  '--user',
  '--verbose'
)

$nucleusTestFlags = @(
  '--fail-fast',
  '--help',
  '--list-steps',
  '--no-fail-fast',
  '--no-verbose',
  '--only-steps',
  '--verbose'
)

$nucleusUpdateFlags = @(
  '--flake',
  '--force',
  '--help',
  '--list-sections',
  '--no-flake',
  '--no-sops',
  '--sections',
  '--sops',
  '--verify',
  '--verify-installed'
)

$nucleusUtilsFlags = @(
  '--check',
  '--command',
  '--dialog',
  '--format',
  '--harness',
  '--help',
  '--home',
  '--hook',
  '--host',
  '--preset',
  '--registry',
  '--repo-root',
  '--rm-bak',
  '--session-id',
  '--settings'
)

$nucleusVmFlags = @(
  '--accelerator',
  '--accept-gsi-license',
  '--adb-keys',
  '--allow-shrink',
  '--dry-run',
  '--fake-wifi',
  '--fake-wifi-revert',
  '--force',
  '--gapps',
  '--gc',
  '--gc-data',
  '--gc-disabled',
  '--headful',
  '--help',
  '--json',
  '--magisk',
  '--mido-patch-file',
  '--mido-script',
  '--no-accept-gsi-license',
  '--no-gc',
  '--no-gc-data',
  '--no-gc-disabled',
  '--no-headful',
  '--repo-root',
  '--root',
  '--vm-dir-override',
  '--windows-iso',
  '--windows-iso-retries',
  '--windows-iso-source'
)

# --- END GENERATED ---

function Resolve-NucleusRepoRoot {
  if ($env:NUCLEUS_REPO_ROOT) {
    return $env:NUCLEUS_REPO_ROOT
  }
  # check-suppress:suppression_doc: repo-membership probe -- may run outside the nucleus repo
  $gitRoot = git rev-parse --show-toplevel 2>$null
  if ($gitRoot -and (Test-Path (Join-Path $gitRoot "src/flake.nix"))) {
    return $gitRoot
  }
  if ($IsWindows) {
    throw "Resolve-NucleusRepoRoot: NUCLEUS_REPO_ROOT not set; run via apply.ps1"
  }
  return $null
}

if ($IsWindows) {
  function Invoke-NucleusRepoScript {
    param(
      [Parameter(Mandatory = $true)]
      [string]$ScriptRelativePath,
      [Parameter(ValueFromRemainingArguments = $true)]
      [object[]]$ScriptArguments
    )
    $repoRoot = Resolve-NucleusRepoRoot
    $scriptPath = Join-Path $repoRoot $ScriptRelativePath
    if (-not (Test-Path -Path $scriptPath -PathType Leaf)) {
      throw "managed script not found at $scriptPath"
    }
    & $scriptPath @ScriptArguments
  }
  function nucleus-ai {
    # check-suppress:SuppressMessageAttribute: PSUseApprovedVerbs -- intentional: wrapper function name is the fixed nucleus CLI contract
    [System.Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseApprovedVerbs', '')]
    param()
    Invoke-NucleusRepoScript 'scripts\ai.ps1' @Args
  }
  function nucleus-apply {
    # check-suppress:SuppressMessageAttribute: PSUseApprovedVerbs -- intentional: wrapper function name is the fixed nucleus CLI contract
    [System.Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseApprovedVerbs', '')]
    param()
    $repoRoot = Resolve-NucleusRepoRoot
    $scriptPath = Join-Path $repoRoot 'src\hosts\Windows\apply.ps1'
    $moduleDir = Join-Path $repoRoot 'src\platforms\Windows\modules'
    $username = [System.Environment]::UserName
    if (-not (Test-Path -Path $scriptPath -PathType Leaf)) {
      throw "nucleus-apply: script not found at $scriptPath"
    }
    & $scriptPath -ModuleDir $moduleDir -Users @($username) @Args
  }
  function nucleus-config {
    # check-suppress:SuppressMessageAttribute: PSUseApprovedVerbs -- intentional: wrapper function name is the fixed nucleus CLI contract
    [System.Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseApprovedVerbs', '')]
    param()
    Invoke-NucleusRepoScript 'scripts\config.ps1' @Args
  }
  function nucleus-gc {
    # check-suppress:SuppressMessageAttribute: PSUseApprovedVerbs -- intentional: wrapper function name is the fixed nucleus CLI contract
    [System.Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseApprovedVerbs', '')]
    param()
    $repoRoot = Resolve-NucleusRepoRoot
    # WHY dot-source from the repo root: this profile is read as a string at eval
    # time, so there is no file of its own to resolve a sibling helper against.
    . (Join-Path $repoRoot 'src\scripts\lib\python-handover.ps1')
    Invoke-NucleusPythonHandover -Command 'gc' -Module 'nucleus_gc' -RepoRoot $repoRoot -Arguments @($Args)
  }
  function nucleus-logs {
    # check-suppress:SuppressMessageAttribute: PSUseApprovedVerbs -- intentional: wrapper function name is the fixed nucleus CLI contract
    [System.Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseApprovedVerbs', '')]
    param()
    $repoRoot = Resolve-NucleusRepoRoot
    # WHY dot-source from the repo root: this profile is read as a string at eval
    # time, so there is no file of its own to resolve a sibling helper against.
    . (Join-Path $repoRoot 'src\scripts\lib\python-handover.ps1')
    Invoke-NucleusPythonHandover -Command 'logs' -Module 'nucleus_logs' -RepoRoot $repoRoot -Arguments @($Args)
  }
  function nucleus-update {
    # check-suppress:SuppressMessageAttribute: PSUseApprovedVerbs -- intentional: wrapper function name is the fixed nucleus CLI contract
    [System.Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseApprovedVerbs', '')]
    param()
    $repoRoot = Resolve-NucleusRepoRoot
    . (Join-Path $repoRoot 'src\scripts\lib\python-handover.ps1')
    $python = Find-NucleusPythonInterpreter
    if ($null -eq $python) {
      throw 'nucleus: needs Python 3.14 or newer on PATH; run nucleus-apply'
    }
    if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
      throw "nucleus-update: harness python not found at $python; run nucleus-apply"
    }
    $sourceRoot = Join-Path $repoRoot 'src'
    & $python -c 'import sys; sys.path.insert(0, sys.argv[1]); from nucleus import Invocation; from nucleus_update import main; raise SystemExit(main(Invocation("update", tuple(sys.argv[2:]), frozenset(), {})))' $sourceRoot @Args
  }
  function nucleus-bootstrap {
    # check-suppress:SuppressMessageAttribute: PSUseApprovedVerbs -- intentional: wrapper function name is the fixed nucleus CLI contract
    [System.Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseApprovedVerbs', '')]
    param()
    Invoke-NucleusRepoScript 'scripts\bootstrap.ps1' @Args
  }
  function nucleus-vm {
    # check-suppress:SuppressMessageAttribute: PSUseApprovedVerbs -- intentional: wrapper function name is the fixed nucleus CLI contract
    [System.Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseApprovedVerbs', '')]
    param()
    $repoRoot = Resolve-NucleusRepoRoot
    # WHY dot-source from the repo root: this profile is read as a string at eval
    # time, so there is no file of its own to resolve a sibling helper against.
    . (Join-Path $repoRoot 'src\scripts\lib\python-handover.ps1')
    Invoke-NucleusPythonHandover -Command 'vm' -Module 'nucleus_vm' -RepoRoot $repoRoot -Arguments @($Args)
  }
  function nucleus-svc {
    # check-suppress:SuppressMessageAttribute: PSUseApprovedVerbs -- intentional: wrapper function name is the fixed nucleus CLI contract
    [System.Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseApprovedVerbs', '')]
    param()
    $repoRoot = Resolve-NucleusRepoRoot
    # WHY dot-source from the repo root: this profile is read as a string at eval
    # time, so there is no file of its own to resolve a sibling helper against.
    . (Join-Path $repoRoot 'src\scripts\lib\python-handover.ps1')
    Invoke-NucleusPythonHandover -Command 'svc' -Module 'nucleus_svc' -RepoRoot $repoRoot -Arguments @($Args)
  }
  function nucleus-utils {
    # check-suppress:SuppressMessageAttribute: PSUseApprovedVerbs -- intentional: wrapper function name is the fixed nucleus CLI contract
    [System.Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseApprovedVerbs', '')]
    param()
    $repoRoot = Resolve-NucleusRepoRoot
    . (Join-Path $repoRoot 'src\scripts\lib\python-handover.ps1')
    $python = Find-NucleusPythonInterpreter
    if ($null -eq $python) {
      throw 'nucleus: needs Python 3.14 or newer on PATH; run nucleus-apply'
    }
    if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
      throw "nucleus-utils: harness python not found at $python; run nucleus-apply"
    }
    $sourceRoot = Join-Path $repoRoot 'src'
    & $python -c 'import sys; sys.path.insert(0, sys.argv[1]); from nucleus import Invocation; from nucleus_utils import main; raise SystemExit(main(Invocation("utils", tuple(sys.argv[2:]), frozenset(), {})))' $sourceRoot @Args
  }
}

$nucleusSvcCommands = @('list', 'status', 'start', 'stop', 'restart', 'enable', 'disable', 'unblock', 'verify', 'endpoint', 'logs', 'log-paths', 'log-config')
$nucleusConfigCommands = @('get', 'set', 'list')
$nucleusGcCommands = @('cleanup-nix', 'graveyard', 'logs', 'preferences')
$nucleusLogsCommands = @('append', 'expire', 'gc', 'label', 'rotate', 'show', 'stats', 'tail')
$nucleusPackagesCommands = @('init-rustup', 'install-bun-packages', 'install-cargo-binstall-packages', 'install-pi-packages', 'install-pwsh-module', 'install-uv-tools', 'install-vagrant-plugins', 'update-nix-index', 'verify-archiving-stack')
$nucleusPackagesFlags = @()
$nucleusUtilsCommands = @('optimize-pdf', 'strip-metadata', 'harness')
$nucleusHarnessCommands = @('send-notification', 'decide-call', 'request-approval', 'continue-turn', 'report-sandbox', 'check-deletion', 'merge-models')
$nucleusCloudCommands = @('setup', 'reset', 'sync', 'status', 'restart')
$nucleusUpdateCommands = @('update', 'lockfile')
$nucleusCheckCommands = @('packer', 'pwsh', 'sh')

function Get-NucleusCompletionItemList {
  param(
    [Parameter(Mandatory)]
    [string]$CommandName,
    [string[]]$Arguments = @()
  )
  try {
    $cmd = Get-Command -Name $CommandName -ErrorAction SilentlyContinue | Select-Object -First 1 # check-suppress:suppression_doc: dynamic completion probe; command may be absent
    if (-not $cmd) { return @() }
    $out = & $cmd.Source @Arguments 2>$null # check-suppress:suppression_doc: dynamic completion probe; provider stderr not useful
    if ($null -eq $out) { return @() }
    @($out | ForEach-Object { [string]$_ } | Where-Object { $_ -ne '' })
  } catch {
    @()
  }
}

function Get-NucleusServiceCompletionItemList {
  param([string]$WordToComplete)
  $vals = @(Get-NucleusCompletionItemList -CommandName 'nucleus-svc' -Arguments @('--list-services'))
  if ($vals.Count -eq 0) {
    $json = @(Get-NucleusCompletionItemList -CommandName 'nucleus-svc' -Arguments @('logs', '--json'))
    foreach ($line in $json) {
      try { $vals = @($line | ConvertFrom-Json) } catch { $null = $_ } # check-suppress:suppression_doc: dynamic completion probe; ignore parse failures
      if ($vals.Count -gt 0) { break }
    }
  }
  $vals | Where-Object { $_ -like "$WordToComplete*" }
}

function Get-NucleusEndpointCompletionItemList {
  param([string]$ServiceName, [string]$WordToComplete)
  if ([string]::IsNullOrWhiteSpace($ServiceName)) { return @() }
  $vals = @(Get-NucleusCompletionItemList -CommandName 'nucleus-svc' -Arguments @('endpoint', '--list-endpoints', $ServiceName))
  $vals | Where-Object { $_ -like "$WordToComplete*" }
}

function Get-NucleusLogNameCompletionItemList {
  param([string]$WordToComplete)
  @(Get-NucleusCompletionItemList -CommandName 'nucleus-logs' -Arguments @('--list-logs')) | Where-Object { $_ -like "$WordToComplete*" }
}

function Get-NucleusReplicaCompletionItemList {
  param([string]$WordToComplete)
  @(Get-NucleusCompletionItemList -CommandName 'nucleus-cloud' -Arguments @('--list-replicas')) | Where-Object { $_ -like "$WordToComplete*" }
}

function Get-NucleusStepCompletionItemList {
  param([string]$CommandName, [string]$WordToComplete)
  @(Get-NucleusCompletionItemList -CommandName $CommandName -Arguments @('--list-steps')) | Where-Object { $_ -like "$WordToComplete*" }
}

function Get-NucleusSectionCompletionItemList {
  param([string]$WordToComplete)
  @(Get-NucleusCompletionItemList -CommandName 'nucleus-update' -Arguments @('lockfile', '--list-sections')) | Where-Object { $_ -like "$WordToComplete*" }
}

function Get-NucleusVmIdCompletionItemList {
  param([string]$WordToComplete)
  $json = @(Get-NucleusCompletionItemList -CommandName 'nucleus-vm' -Arguments @('list', '--json'))
  $ids = @()
  foreach ($line in $json) {
    try {
      $obj = $line | ConvertFrom-Json
      $ids += @($obj | ForEach-Object { [string]$_.id } | Where-Object { $_ })
    } catch { $null = $_ } # check-suppress:suppression_doc: dynamic completion probe; ignore parse failures
  }
  $ids | Where-Object { $_ -like "$WordToComplete*" }
}

function Get-NucleusConfigKeyCompletionItemList {
  param([string]$WordToComplete)
  $json = @(Get-NucleusCompletionItemList -CommandName 'nucleus-config' -Arguments @('list', '--json'))
  $keys = @()
  foreach ($line in $json) {
    try {
      $obj = $line | ConvertFrom-Json
      if ($obj -is [System.Collections.IDictionary]) { $keys += @($obj.Keys | ForEach-Object { [string]$_ }) }
      else { $keys += @($obj.PSObject.Properties.Name) }
    } catch { $null = $_ } # check-suppress:suppression_doc: dynamic completion probe; ignore parse failures
  }
  $keys | Where-Object { $_ -like "$WordToComplete*" }
}

function Get-NucleusAiProfileCompletionItemList {
  param([string]$WordToComplete)
  $json = @(Get-NucleusCompletionItemList -CommandName 'nucleus-ai' -Arguments @('list', '--json'))
  $profiles = @()
  foreach ($line in $json) {
    try {
      $obj = $line | ConvertFrom-Json
      $profiles += @($obj.profiles | ForEach-Object { [string]$_.profile } | Where-Object { $_ })
    } catch { $null = $_ } # check-suppress:suppression_doc: dynamic completion probe; ignore parse failures
  }
  if ($profiles.Count -eq 0) { $profiles = @('MacBook', 'NixOS', 'Windows') }
  $profiles | Where-Object { $_ -like "$WordToComplete*" }
}

Register-ArgumentCompleter -CommandName nucleus-svc -ScriptBlock {
  param($commandName, $parameterName, $wordToComplete, $commandAst, $fakeBoundParameters)
  $null = $commandName, $parameterName, $fakeBoundParameters  # check-suppress:suppression_doc: parameter metadata variables, declared for introspection
  $nucleusSvcCommands | Where-Object { $_ -like "$wordToComplete*" }
  if ($commandAst.CommandElements.Count -ge 2) {
    $sub = [string]$commandAst.CommandElements[1].Extent.Text
    if ($sub -eq 'endpoint' -and $commandAst.CommandElements.Count -ge 3) {
      $svcName = [string]$commandAst.CommandElements[2].Extent.Text
      if ($wordToComplete -eq $svcName) {
        Get-NucleusServiceCompletionItemList -WordToComplete $wordToComplete
      } else {
        Get-NucleusEndpointCompletionItemList -ServiceName $svcName -WordToComplete $wordToComplete
      }
    } elseif ($nucleusSvcCommands -contains $sub) {
      Get-NucleusServiceCompletionItemList -WordToComplete $wordToComplete
    }
  }
  $nucleusSvcFlags | Where-Object { $_ -like "$wordToComplete*" }
}

Register-ArgumentCompleter -CommandName nucleus-config -ScriptBlock {
  param($commandName, $parameterName, $wordToComplete, $commandAst, $fakeBoundParameters)
  $null = $commandName, $parameterName, $fakeBoundParameters  # check-suppress:suppression_doc: parameter metadata variables, declared for introspection
  $nucleusConfigCommands | Where-Object { $_ -like "$wordToComplete*" }
  if ($commandAst.CommandElements.Count -ge 2) {
    $sub = [string]$commandAst.CommandElements[1].Extent.Text
    if ($sub -in @('get', 'set')) {
      Get-NucleusConfigKeyCompletionItemList -WordToComplete $wordToComplete
    }
  }
  $nucleusConfigFlags | Where-Object { $_ -like "$wordToComplete*" }
}

Register-ArgumentCompleter -CommandName nucleus-gc -ScriptBlock {
  param($commandName, $parameterName, $wordToComplete, $commandAst, $fakeBoundParameters)
  $null = $commandName, $parameterName, $commandAst, $fakeBoundParameters  # check-suppress:suppression_doc: parameter metadata variables, declared for introspection
  $nucleusGcCommands | Where-Object { $_ -like "$wordToComplete*" }
  $nucleusGcFlags | Where-Object { $_ -like "$wordToComplete*" }
}

Register-ArgumentCompleter -CommandName nucleus-logs -ScriptBlock {
  param($commandName, $parameterName, $wordToComplete, $commandAst, $fakeBoundParameters)
  $null = $commandName, $parameterName, $fakeBoundParameters  # check-suppress:suppression_doc: parameter metadata variables, declared for introspection
  $nucleusLogsCommands | Where-Object { $_ -like "$wordToComplete*" }
  if ($commandAst.CommandElements.Count -ge 2) {
    $sub = [string]$commandAst.CommandElements[1].Extent.Text
    $prev = [string]$commandAst.CommandElements[$commandAst.CommandElements.Count - 1].Extent.Text
    if ($prev -eq '--log' -or $sub -in @('append', 'show', 'tail')) {
      Get-NucleusLogNameCompletionItemList -WordToComplete $wordToComplete
    }
  } elseif ($wordToComplete -and $wordToComplete -notlike '-*') {
    Get-NucleusLogNameCompletionItemList -WordToComplete $wordToComplete
  }
  $nucleusLogsFlags | Where-Object { $_ -like "$wordToComplete*" }
}

Register-ArgumentCompleter -CommandName nucleus-packages -ScriptBlock {
  param($commandName, $parameterName, $wordToComplete, $commandAst, $fakeBoundParameters)
  $null = $commandName, $parameterName, $commandAst, $fakeBoundParameters  # check-suppress:suppression_doc: completer callback params are signature-required but unused
  $nucleusPackagesCommands | Where-Object { $_ -like "$wordToComplete*" }
  $nucleusPackagesFlags | Where-Object { $_ -like "$wordToComplete*" }
}

Register-ArgumentCompleter -CommandName nucleus-cloud -ScriptBlock {
  param($commandName, $parameterName, $wordToComplete, $commandAst, $fakeBoundParameters)
  $null = $commandName, $parameterName, $fakeBoundParameters  # check-suppress:suppression_doc: completer callback params are signature-required but unused
  $nucleusCloudCommands | Where-Object { $_ -like "$wordToComplete*" }
  $prev = ''
  if ($commandAst.CommandElements.Count -ge 1) { $prev = [string]$commandAst.CommandElements[$commandAst.CommandElements.Count - 1].Extent.Text }
  if ($prev -eq '--replica-id') {
    Get-NucleusReplicaCompletionItemList -WordToComplete $wordToComplete
  }
  $nucleusCloudFlags | Where-Object { $_ -like "$wordToComplete*" }
}

Register-ArgumentCompleter -CommandName nucleus-update -ScriptBlock {
  param($commandName, $parameterName, $wordToComplete, $commandAst, $fakeBoundParameters)
  $null = $commandName, $parameterName, $fakeBoundParameters  # check-suppress:suppression_doc: completer callback params are signature-required but unused
  $nucleusUpdateCommands | Where-Object { $_ -like "$wordToComplete*" }
  $prev = ''
  if ($commandAst.CommandElements.Count -ge 1) { $prev = [string]$commandAst.CommandElements[$commandAst.CommandElements.Count - 1].Extent.Text }
  if ($prev -eq '--sections') {
    Get-NucleusSectionCompletionItemList -WordToComplete $wordToComplete
  }
  $nucleusUpdateFlags | Where-Object { $_ -like "$wordToComplete*" }
}

Register-ArgumentCompleter -CommandName nucleus-check -ScriptBlock {
  param($commandName, $parameterName, $wordToComplete, $commandAst, $fakeBoundParameters)
  $null = $commandName, $parameterName, $fakeBoundParameters  # check-suppress:suppression_doc: completer callback params are signature-required but unused
  $nucleusCheckCommands | Where-Object { $_ -like "$wordToComplete*" }
  $prev = ''
  if ($commandAst.CommandElements.Count -ge 1) { $prev = [string]$commandAst.CommandElements[$commandAst.CommandElements.Count - 1].Extent.Text }
  if ($prev -eq '--only-steps' -or $prev -eq '--verbose') {
    Get-NucleusStepCompletionItemList -CommandName 'nucleus-check' -WordToComplete $wordToComplete
  }
  $nucleusCheckFlags | Where-Object { $_ -like "$wordToComplete*" }
}

Register-ArgumentCompleter -CommandName nucleus-ai -ScriptBlock {
  param($commandName, $parameterName, $wordToComplete, $commandAst, $fakeBoundParameters)
  $null = $commandName, $parameterName, $fakeBoundParameters  # check-suppress:suppression_doc: completer callback params are signature-required but unused
  $prev = ''
  if ($commandAst.CommandElements.Count -ge 1) { $prev = [string]$commandAst.CommandElements[$commandAst.CommandElements.Count - 1].Extent.Text }
  if ($IsWindows) {
    @('--ai-profile', '--dry-run', '--gc-only', '--help', '--json', '--ollama-profile', '--profile') |
      Where-Object { $_ -like "$wordToComplete*" }
    if ($prev -in @('--profile', '--ai-profile', '--ollama-profile')) {
      Get-NucleusAiProfileCompletionItemList -WordToComplete $wordToComplete
    }
  } else {
    @('--help', 'sync', 'list', 'status', 'endpoint', 'config') |
      Where-Object { $_ -like "$wordToComplete*" }
    if ($prev -in @('--profile', '--ai-profile', '--ollama-profile')) {
      Get-NucleusAiProfileCompletionItemList -WordToComplete $wordToComplete
    }
    $nucleusAiFlags | Where-Object { $_ -like "$wordToComplete*" }
  }
}

Register-ArgumentCompleter -CommandName nucleus-bootstrap -ScriptBlock {
  param($commandName, $parameterName, $wordToComplete, $commandAst, $fakeBoundParameters)
  $null = $commandName, $parameterName, $commandAst, $fakeBoundParameters  # check-suppress:suppression_doc: completer callback params are signature-required but unused
  $nucleusBootstrapFlags | Where-Object { $_ -like "$wordToComplete*" }
}

$nucleusVmCommands = @('setup', 'sync', 'build-system', 'list', 'status', 'start', 'stop', 'upgrade', 'reset', 'android-config', 'inject', 'resize', 'gc', 'pack', 'unpack')
# Setup accepts the vm.sh global flag set minus android-config-only flags.
# WHY: derived from the generated inventory so it can never go stale.
$nucleusVmSetupFlags = $nucleusVmFlags | Where-Object {
  $_ -notin @('--gapps', '--adb-keys', '--magisk', '--root', '--fake-wifi', '--fake-wifi-revert')
}

Register-ArgumentCompleter -CommandName nucleus-vm -ScriptBlock {
  param($commandName, $parameterName, $wordToComplete, $commandAst, $fakeBoundParameters)
  $null = $commandName, $parameterName, $fakeBoundParameters  # check-suppress:suppression_doc: completer callback params are signature-required but unused
  $nucleusVmCommands | Where-Object { $_ -like "$wordToComplete*" }
  if ($commandAst.CommandElements.Count -ge 2) {
    $subcommand = [string]$commandAst.CommandElements[1].Extent.Text
    if ($subcommand -eq 'setup') {
      $nucleusVmSetupFlags | Where-Object { $_ -like "$wordToComplete*" }
    }
    if ($subcommand -in @('sync', 'build-system', 'status', 'start', 'stop', 'upgrade', 'reset', 'android-config', 'inject', 'resize')) {
      Get-NucleusVmIdCompletionItemList -WordToComplete $wordToComplete
    }
  }
  $nucleusVmFlags | Where-Object { $_ -like "$wordToComplete*" }
}

Register-ArgumentCompleter -CommandName nucleus-apply -ScriptBlock {
  param($commandName, $parameterName, $wordToComplete, $commandAst, $fakeBoundParameters)
  $null = $commandName, $parameterName, $commandAst, $fakeBoundParameters  # check-suppress:suppression_doc: completer callback params are signature-required but unused
  $nucleusApplyFlags | Where-Object { $_ -like "$wordToComplete*" }
}

Register-ArgumentCompleter -CommandName nucleus-utils -ScriptBlock {
  param($commandName, $parameterName, $wordToComplete, $commandAst, $fakeBoundParameters)
  $null = $commandName, $parameterName, $fakeBoundParameters  # check-suppress:suppression_doc: completer callback params are signature-required but unused
  $tokens = @($commandAst.CommandElements | ForEach-Object { [string]$_.Extent.Text })
  $first = if ($tokens.Count -ge 2) { [string]$tokens[1] } else { '' }
  $second = if ($tokens.Count -ge 3) { [string]$tokens[2] } else { '' }
  if ($first -eq 'harness' -and ($tokens.Count -le 3 -or $wordToComplete -eq $second)) {
    $nucleusHarnessCommands | Where-Object { $_ -like "$wordToComplete*" }
    return
  }
  $nucleusUtilsCommands | Where-Object { $_ -like "$wordToComplete*" }
  $nucleusUtilsFlags | Where-Object { $_ -like "$wordToComplete*" }
}

Register-ArgumentCompleter -CommandName nucleus-test -ScriptBlock {
  param($commandName, $parameterName, $wordToComplete, $commandAst, $fakeBoundParameters)
  $null = $commandName, $parameterName, $fakeBoundParameters  # check-suppress:suppression_doc: completer callback params are signature-required but unused
  $prev = ''
  if ($commandAst.CommandElements.Count -ge 1) { $prev = [string]$commandAst.CommandElements[$commandAst.CommandElements.Count - 1].Extent.Text }
  if ($prev -eq '--only-steps' -or $prev -eq '--verbose') {
    Get-NucleusStepCompletionItemList -CommandName 'nucleus-test' -WordToComplete $wordToComplete
  }
  $nucleusTestFlags | Where-Object { $_ -like "$wordToComplete*" }
}
