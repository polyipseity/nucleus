Register-Step -Id "repo-policy-pattern" -Name "Repository policy (pattern-based)" -Platform windows -Mode any -Requires none -Action {
  param([Parameter(Mandatory)][PSObject]$Context)

  $HasArgs = $Context.HasArgs
  $RepoRoot = $Context.RepoRoot
  $PositionalArgs = $Context.PositionalArgs

  $r = if ($RepoRoot) { $RepoRoot } else { Split-Path -Parent (Split-Path -Parent $PSScriptRoot) }
  $selfLeaf = if ($PSCommandPath) { Split-Path -Leaf $PSCommandPath } else { '12-repo-policy-pattern.ps1' }
  # WHY: the .sh twin carries the same literal pattern text and must be excluded from scans too
  $selfShLeaf = $selfLeaf -replace '\.ps1$', '.sh'
  # WHY: all repo-policy step files must be excluded from pattern scans to avoid self-referencing literal pattern text
  $allStepLeaves = @('11-repo-policy-grep.ps1', '12-repo-policy-pattern.ps1', '13-repo-policy-data.ps1')
  $allStepShLeaves = @('11-repo-policy-grep.sh', '12-repo-policy-pattern.sh', '13-repo-policy-data.sh')
  $failed = $false

  Write-Message "--- config method compliance ---"

  $cfgDir = Join-Path -Path $r -ChildPath "src\modules\configs"
  $cfgErrors = 0

  $cfgFiles = Get-ChildItem -LiteralPath $cfgDir -Recurse -File
  $srcFiles = Get-ChildItem -LiteralPath (Join-Path $r "src") -Recurse -Include '*.nix', '*.ps1', '*.sh' |
    Where-Object { $_.FullName -notmatch '[\/]vendor[\/]' -and $_.FullName -notmatch '[\/]configs[\/]' } |
    Select-GitIgnored  # ref: allow-and-deny-lists.instructions.md#B1 -- structural invariants; vendored code and config methods are different concerns; gitignore filter applied on top
  # WHY: basenames stay raw in this list and each is [regex]::Escape'd when it enters the alternation below, so dotted basenames (e.g. system.gitconfig) match literally, mirroring the .sh twin's grep -Fi -f fixed-string semantics
  $cfgPatterns = @($cfgFiles | ForEach-Object { $_.Name } | Sort-Object -Unique)
  if ($cfgPatterns.Count -eq 0) {
    # WHY: -match '' matches every line, so an empty list must not run the scan
    # or the per-config loop; mirrors the .sh empty-list early return.
    Write-Message "config method compliance passed (0 configs)."
  } else {
  # One read pass builds the three lists the per-config loop below reads:
  # every config basename as one escaped alternation (raw basenames stay
  # literal substrings, mirroring the .sh twin's grep -F), the annotation
  # marker, and the ${hostName} template form. Entries keep Select-String's
  # Path/LineNumber/Line shape and its file-then-line order, so the loop is
  # unchanged; this replaces three sweeps that each re-read every source file.
  # Case-insensitive -match is the stricter reading, agreed with the .sh twin
  # (grep -Fi): a case-variant reference to a config basename is still a real
  # reference, so this flags deployments a case-sensitive read skips; annotation
  # ids are machine-parsed in exact form, so nothing hides on that side.
  $cfgCombinedPattern = ($cfgPatterns | ForEach-Object { [regex]::Escape($_) }) -join '|'
  $cfgTemplatePattern = [regex]::Escape('${hostName}')
  $cfgSelectOutput = [System.Collections.Generic.List[pscustomobject]]::new()
  $cfgMethodOutput = [System.Collections.Generic.List[pscustomobject]]::new()
  $cfgTemplateOutput = [System.Collections.Generic.List[pscustomobject]]::new()
  foreach ($cfgSrc in $srcFiles) {
    $cfgLines = @(Get-Content -LiteralPath $cfgSrc)
    for ($cfgI = 0; $cfgI -lt $cfgLines.Count; $cfgI++) {
      $cfgLine = $cfgLines[$cfgI]
      $cfgHitSelect = $cfgLine -match $cfgCombinedPattern
      $cfgHitMethod = $cfgLine -match '# check-suppress:config-method'
      $cfgHitTemplate = $cfgLine -match $cfgTemplatePattern
      if ($cfgHitSelect -or $cfgHitMethod -or $cfgHitTemplate) {
        $cfgEntry = [pscustomobject]@{ Path = $cfgSrc; LineNumber = $cfgI + 1; Line = $cfgLine }
        if ($cfgHitSelect) { $cfgSelectOutput.Add($cfgEntry) }
        if ($cfgHitMethod) { $cfgMethodOutput.Add($cfgEntry) }
        if ($cfgHitTemplate) { $cfgTemplateOutput.Add($cfgEntry) }
      }
    }
  }

  $parallelJobs = [Environment]::ProcessorCount

  # WHY: $using: is only valid inside the -Parallel scriptblock; -ThrottleLimit is
  # evaluated in the caller scope, so it takes the plain variable (canonical order:
  # scriptblock first, then -ThrottleLimit)
  # WHY the index wrapper: -Parallel emits results in completion order (a slow
  # first input prints last), so each result carries its input index and the
  # report below sorts by it, restoring $cfgFiles order deterministically.
  $cfgIndexed = @(for ($cfgIdx = 0; $cfgIdx -lt $cfgFiles.Count; $cfgIdx++) {
      [pscustomobject]@{ Index = $cfgIdx; File = $cfgFiles[$cfgIdx] }
    })
  $cfgFileErrors = $cfgIndexed | ForEach-Object -Parallel {
    $cfgEntry = $_
    $basename = $cfgEntry.File.Name

    # Skip infrastructure files and Nix modules inside configs/  # ref: allow-and-deny-lists.instructions.md#A2 -- infrastructure files are not configs
    if ($basename -in '.gitkeep', '.gitignore') { return $null }
    if ($basename -like '*.schema.json') { return $null }
  # Skip Nix modules: they are imported as directories, and basename 'default.nix'
  # matches hundreds of unrelated references.
    if ($basename -like '*.nix') { return $null }

    # Skip agent customization files (consumed as a directory via Method 4)  # ref: allow-and-deny-lists.instructions.md#A2 -- agents/* consumed as directory
    $relPath = $cfgEntry.File.FullName.Substring($using:cfgDir.Length + 1) -replace '\\', '/'
    if ($relPath -like 'agents/*') { return $null }

    # Skip configs deployed via provisionDataDirectory or flake inputs (not direct src/ references)
    # ref: allow-and-deny-lists.instructions.md#A2 -- non-standard deployment mechanisms
    if ($relPath -in 'harness-capabilities.json', 'harness-models.json', 'hermes-agent/SOUL.md', 'ollama/models.json') { return $null }

    # Relative path first, then basename.
    $refs = @($using:cfgSelectOutput | Where-Object { $_.Line -match [regex]::Escape($relPath) })
    if ($refs.Count -eq 0) {
      $refs = @($using:cfgSelectOutput | Where-Object { $_.Line -match [regex]::Escape($basename) })
    }
    if ($refs.Count -eq 0) {
      # check-suppress:config-method: self-reference -- this is the step's own explanatory comment, not a config deployment
      # WHY: ${hostName}.gitconfig references every host's config (MacBook/NixOS/Windows.gitconfig);
      # match template lines by the basename's extension suffix.
      $dotIndex = $basename.IndexOf('.')
      if ($dotIndex -gt 0) {
        $templateSuffix = [regex]::Escape($basename.Substring($dotIndex))
        $refs = @($using:cfgTemplateOutput | Where-Object { $_.Line -match ('\$\{hostName\}' + $templateSuffix) })
      }
    }

    if ($refs.Count -eq 0) {
      return [pscustomobject]@{ Index = $cfgEntry.Index; Message = "$relPath : no references found in src/ (excluding configs/) -- orphaned config?" }
    }

    $hasMethod = $false
    foreach ($ref in $refs) {
      if ($ref.Line -match '# check-suppress:config-method') {
        $hasMethod = $true
        break
      }
      if ($ref.LineNumber -gt 1) {
        $searchLimit = [Math]::Max(1, $ref.LineNumber - 10)
        for ($pn = $ref.LineNumber - 1; $pn -ge $searchLimit; $pn--) {
          $prevMatch = $using:cfgMethodOutput | Where-Object { $_.Path -eq $ref.Path -and $_.LineNumber -eq $pn }
          if ($prevMatch) {
            $hasMethod = $true
            break
          }
        }
        if ($hasMethod) { break }
      }
    }
    if (-not $hasMethod) {
      return [pscustomobject]@{ Index = $cfgEntry.Index; Message = "$relPath : referenced but no '# check-suppress:config-method' comment found on or before reference lines" }
    }

    return $null
  } -ThrottleLimit $parallelJobs

  foreach ($cfe in ($cfgFileErrors | Where-Object { $null -ne $_ } | Sort-Object Index)) {
    Write-ErrorMessage $cfe.Message
    $cfgErrors++
  }

  if ($cfgErrors -gt 0) {
    Write-ErrorMessage "config method compliance check failed with $cfgErrors error(s)"
    $failed = $true
  } else {
    Write-Message "config method compliance passed."
  }

  }

  Write-Message "--- activation naming policy ---"

  $nsRegex = '(home\.activation|system\.activationScripts|nucleus\.terminalActivations)'
  # Nested-content lines (config = {, Unit = {, bundle_id = "...") never match.
  # WHY: group 1 captures the entry name (mirrors the .sh sed s/^[[:space:]]*([a-zA-Z0-9_-]+).*/\1/); group 2 is the optional .sub suffix and must not be used for the name
  $entryRegex = '^\s*([a-zA-Z0-9_-]+)(\.[a-zA-Z0-9_-]+)?\s*=\s*(lib\.(mkIf|mkAfter|mkBefore|mkForce|mkOverride|mkOrder|hm\.dag\.entry(A|Before|Order|After))|\s*$)'
  $dottedRegex = '([^a-zA-Z0-9_.]|^)(home\.activation|system\.activationScripts|nucleus\.terminalActivations)\.[a-zA-Z0-9_-]+'
  # -cmatch: the casing rule is case-sensitive. A repo-owned key starts lowercase
  # and continues with alphanumeric characters; uppercase marks later words.
  $lowerCamelRegex = '^[a-z][a-zA-Z0-9]*$'
  $macosDirRegex = '^(src[\\/]platforms[\\/]macOS[\\/]|src[\\/]hosts[\\/]MacBook[\\/])'
  $namingErrors = 0
  # WHY: List rather than += on an array: += copies the whole array per append, and a repo this size defines thousands of entries
  $definitions = [System.Collections.Generic.List[string]]::new()

  # WHY: if-expression output is pipeline-enumerated: an empty branch yields $null, crashing the .Count check below under StrictMode; the @() wrapper forces an array
  # WHY: paths are made repo-relative (mirroring the .sh twin's `find src` output) so the ^src/... anchor in $macosDirRegex matches; full paths would never match and silently disable the macos prefix rule
  $nixFiles = @(if ($HasArgs) {
    if ($Context.NixFiles) { $Context.NixFiles } else { @($PositionalArgs | Where-Object { $_ -like 'src/*.nix' }) }
  } else {
    @(Get-ChildItem -Recurse -Path (Join-Path $r 'src') -Include '*.nix' |
        Where-Object { $_.FullName -notmatch '[\\/]vendor[\\/]' } |
        ForEach-Object { [IO.Path]::GetRelativePath($r, $_.FullName) } |
        Select-GitIgnored)  # ref: allow-and-deny-lists.instructions.md#B6 -- structural invariant; gitignore filter applied on top
  })

  if ($nixFiles.Count -gt 0) {
    foreach ($file in $nixFiles) {
      $lines = @(Get-Content -Path $file)
      $inBlock = $false
      $depth = 0
      for ($i = 0; $i -lt $lines.Count; $i++) {
        $line = $lines[$i]
        if ($line -match '^\s*#') { continue }

        if ($line -match $dottedRegex) {
          $definitions.Add("$file`:$($i + 1):$(($Matches[0] -split '\.')[-1])")
        }

        if (-not $inBlock -and $line -match ($nsRegex + '\s*=[^;]*\{')) {
          $inBlock = $true
          $depth = 0
        }
        if ($inBlock -and $line -match $entryRegex) {
          $definitions.Add("$file`:$($i + 1):$($Matches[1])")
        }
        if ($inBlock) {
          $depth += ([regex]::Matches($line, '\{')).Count - ([regex]::Matches($line, '\}')).Count
          if ($depth -le 0) { $inBlock = $false; $depth = 0 }
        }
      }
    }
  }
  $definitions = @($definitions | Sort-Object -Unique)

  # Names defined outside macOS paths are cross-platform and need no macos prefix.
  $sharedNames = @($definitions | Where-Object { $_ -notmatch $macosDirRegex } | ForEach-Object { ($_ -split ':')[-1] } | Sort-Object -Unique)

  # Exempt classes: Home Manager built-ins, upstream-owned and sops-owned names,
  # and config-utils generated names (see activation-scripts.instructions.md).
  # The list is exact: a wildcard would exempt nucleus-owned keys.
  $exemptNames = @('linkGeneration', 'writeBoundary', 'checkLinkTargets', 'setupLaunchAgents', 'installPackages', 'preActivation', 'extraActivation', 'postActivation', 'checkFilesChanged', 'onFilesChange', 'hermesAgentSetup', 'sops-nix')

  foreach ($def in $definitions) {
    $parts = $def -split ':'
    $file = $parts[0]
    $lineNum = $parts[1]
    $name = $parts[2]

    # -cin/-clike keep the exemptions case-sensitive, like the .sh twin's case patterns.
    if ($name -cin $exemptNames) { continue }
    if ($name -clike 'unprotectSymlink_*' -or $name -clike 'protectSymlink_*' -or $name -clike 'mergeConfig_*') { continue }

    if ($name -cnotmatch $lowerCamelRegex) {
      Write-ErrorMessage "activation name '$name' at $file`:$lineNum is not lowerCamelCase; kebab-case names are reserved for external and upstream entries (see .agents/instructions/activation-scripts.instructions.md)"
      $namingErrors++
    }
    if ($name -like 'nucleus-*') {
      Write-ErrorMessage "activation name '$name' at $file`:$lineNum uses the forbidden nucleus- prefix (see .agents/instructions/activation-scripts.instructions.md)"
      $namingErrors++
    }
    # macOS-scoped keys carry the macos prefix in lowerCamelCase, so the
    # check matches macosX rather than macos-x.
    if ($file -match $macosDirRegex -and $name -cnotmatch '^macos[A-Z]' -and $sharedNames -notcontains $name) {
      Write-ErrorMessage "macOS-only activation name '$name' at $file`:$lineNum lacks the lowerCamelCase macos prefix (see .agents/instructions/activation-scripts.instructions.md)"
      $namingErrors++
    }
  }

  if ($namingErrors -gt 0) {
    Write-ErrorMessage "activation naming policy check failed with $namingErrors error(s)"
    $failed = $true
  } else {
    Write-Message "activation naming policy passed."
  }

  Write-Message "--- logging format policy ---"

  $lfErrors = 0
  # ref: allow-and-deny-lists.instructions.md#C5 -- self-refs are dynamic
  $lfSelfLeaf = $selfLeaf
  $lfSelfShLeaf = $selfShLeaf

  # Logging-format policy scope: tracked script files outside vendored code,
  # secrets, and test fixtures (fixtures deliberately hold violation samples).
  # ref: allow-and-deny-lists.instructions.md#B6 -- structural invariants; vendored and secret files are separate concerns
  $lfFiles = @(if ($HasArgs) {
    @($PositionalArgs | Where-Object {
        $_ -notmatch '(^|[\\/])(vendor[\\/]|src[\\/]secrets[\\/]|tests[\\/]fixtures[\\/])' -and
        $_ -match '\.(sh|zsh|ps1|psm1)$' -and
        (Split-Path -Leaf $_) -notin @($lfSelfLeaf, $lfSelfShLeaf) + $allStepLeaves
      })
  } else {
    @(git ls-files | Select-GitIgnored | Where-Object {
        $_ -notmatch '(^|[\\/])(vendor[\\/]|src[\\/]secrets[\\/]|tests[\\/]fixtures[\\/])' -and
        $_ -match '\.(sh|zsh|ps1|psm1)$' -and
        (Split-Path -Leaf $_) -notin @($lfSelfLeaf, $lfSelfShLeaf) + $allStepLeaves
      })  # ref: allow-and-deny-lists.instructions.md#B6 -- structural invariant; gitignore filter applied on top
  })

  if ($lfFiles.Count -gt 0) {
    # WHY: Invoke-LogManagement.ps1 is the log sanitizer and its tests feed ESC
    # input, so both must reference ESC patterns; the color helpers and their tests
    # are the other sanctioned emitters.
    $lfAllowlisted = @('lib.sh', 'step-runner.sh', 'step-runner.ps1', 'test-lib.sh', 'test-lib.ps1',
      'Format-NucleusOutput.psm1', 'Format-NucleusOutput.Tests.ps1', 'Invoke-LogManagement.ps1', 'log-management.Tests.ps1')
    $lfScanned = @($lfFiles | Where-Object { (Split-Path -Leaf $_) -notin $lfAllowlisted })

    # WHY seven buckets: the old code ran one Select-String sweep per rule over
    # its file list, so every sweep re-read every file; this reads each file
    # once and flushes the buckets in the same sweep order below, keeping the
    # report byte-identical.
    $lfAnsiSh = [System.Collections.Generic.List[string]]::new()
    $lfTputSh = [System.Collections.Generic.List[string]]::new()
    $lfEcho = [System.Collections.Generic.List[string]]::new()
    $lfAnsiPs = [System.Collections.Generic.List[string]]::new()
    $lfTputPs = [System.Collections.Generic.List[string]]::new()
    $lfChar27 = [System.Collections.Generic.List[string]]::new()
    $lfBacktick = [System.Collections.Generic.List[string]]::new()

    foreach ($lfFile in $lfScanned) {
      $lfIsPs = $lfFile -match '\.(ps1|psm1)$'
      $lfLines = @(Get-Content -LiteralPath $lfFile)
      for ($lfI = 0; $lfI -lt $lfLines.Count; $lfI++) {
        $lfLine = $lfLines[$lfI]
        $lfLoc = "$($lfFile):$($lfI + 1)"
        if ($lfLine -match '\\033\[' -or $lfLine -match '\\e\[' -or $lfLine -match '\\x1b\[') {
          if ($lfIsPs) { $lfAnsiPs.Add("$lfLoc`: raw ANSI escape literal (use shared color helpers)") } else { $lfAnsiSh.Add("$lfLoc`: raw ANSI escape literal (use shared color helpers)") }
        }
        if ($lfLine -match '\btput\b') {
          if ($lfIsPs) { $lfTputPs.Add("$lfLoc`: terminal capability query (use shared color helpers)") } else { $lfTputSh.Add("$lfLoc`: terminal capability query (use shared color helpers)") }
        }
        if (-not $lfIsPs -and $lfFile -match '\.sh$' -and $lfLine -match '(^|[^A-Za-z0-9_])echo\s+-e([^A-Za-z0-9_]|$)') {
          $lfEcho.Add("$lfLoc`: echo dash-e flag (use printf with %b)")
        }
        if ($lfIsPs) {
          if ($lfLine -match '\[char\]27') { $lfChar27.Add("$lfLoc`: char-27 escape literal (use PSStyle helpers)") }
          # WHY the token-end group: an ESC escape is a backtick-e that ends the
          # token; inline code such as `enable` continues with an identifier
          # character. -cmatch is parity with the awk twin
          # (repository-policy.awk), whose regex is case-sensitive, so both twins
          # report the same lines.
          if ($lfLine -cmatch '`e([^A-Za-z0-9_]|$)') { $lfBacktick.Add("$lfLoc`: backtick-e escape literal (use PSStyle helpers)") }
        }
      }
    }

    # Flush in the sweep order the Select-String version used: sh ANSI, sh
    # tput, echo, ps ANSI, ps tput, char-27, backtick-e.
    foreach ($lfGroup in @($lfAnsiSh, $lfTputSh, $lfEcho, $lfAnsiPs, $lfTputPs, $lfChar27, $lfBacktick)) {
      foreach ($lfMsg in $lfGroup) {
        Write-ErrorMessage $lfMsg
        $lfErrors++
      }
    }
  }

  # The spec requires NO_COLOR handling in both helpers; the probe is guarded on
  # existence so fixture trees skip it.
  $libShPath = Join-Path $r 'src\scripts\lib\lib.sh'
  if ((Test-Path -LiteralPath $libShPath) -and -not (Select-String -LiteralPath $libShPath -Pattern 'NO_COLOR' -Quiet)) {
    Write-ErrorMessage "src/scripts/lib/lib.sh does not reference NO_COLOR (logging-format self-check)"
    $lfErrors++
  }
  $psm1Path = Join-Path $r 'src\platforms\Windows\modules\Format-NucleusOutput.psm1'
  if ((Test-Path -LiteralPath $psm1Path) -and -not (Select-String -LiteralPath $psm1Path -Pattern 'NO_COLOR' -Quiet)) {
    Write-ErrorMessage "src/platforms/Windows/modules/Format-NucleusOutput.psm1 does not reference NO_COLOR (logging-format self-check)"
    $lfErrors++
  }

  if ($lfErrors -gt 0) {
    Write-ErrorMessage "logging format policy check failed with $lfErrors error(s)"
    $failed = $true
  } else {
    Write-Message "logging format policy passed."
  }

  # --- removed skip mechanism ---
  # ref: step-runner.instructions.md -- declared applicability replaces step-level skipping
  Write-Message "--- removed skip mechanism ---"
  $skipErrors = 0
  # WHY: the runners document the declared-applicability contract, and
  # repository-policy.awk plus both gate steps carry the pattern list itself.
  $skipScopeExcluded = @('step-runner.sh', 'step-runner.ps1', 'repository-policy.awk', 'store-lock.sh', 'service-liveness.sh', $selfLeaf, $selfShLeaf) + $allStepLeaves + $allStepShLeaves
  $skipConstructPattern = '\bskip_step\b|\bSkip-Step\b|\bInvoke-SkippedStep\b|--skip-steps|-SkipStep|\breturn[ \t]+2\b|\bSKIPPED\b|-SkipMessage|\bassert_skip\b|\bTESTS_SKIPPED\b'
  # WHY: if-expression output is pipeline-enumerated: an empty branch yields $null, crashing the .Count check below under StrictMode; the @() wrapper forces an array
  $skipFiles = @(if ($HasArgs) {
    @($PositionalArgs | Where-Object {
        $_ -match '^(src[\\/]scripts|scripts|tests)[\\/]' -and
        (Split-Path -Leaf $_) -notin $skipScopeExcluded -and
        (Test-Path -LiteralPath $_)
      })
  } else {
    @(git ls-files 'src/scripts' 'scripts' 'tests' | Select-GitIgnored | Where-Object {
        (Split-Path -Leaf $_) -notin $skipScopeExcluded -and
        (Test-Path -LiteralPath $_)
      })  # ref: allow-and-deny-lists.instructions.md#B6 -- structural invariant; gitignore filter applied on top
  })

  if ($skipFiles.Count -gt 0) {
    # WHY: -CaseSensitive mirrors the awk twin; without it Select-String's
    # case-insensitive default would flag prose that merely says "skipped".
    foreach ($m in (Select-String -Path $skipFiles -Pattern $skipConstructPattern -CaseSensitive)) {
      Write-ErrorMessage "$($m.Path):$($m.LineNumber): removed skip mechanism '$($m.Matches[0].Value)'; declare applicability at registration (-Platform/-Mode/-Requires)"
      $skipErrors++
    }
  }

  if ($skipErrors -gt 0) {
    Write-ErrorMessage "skip mechanism removal check failed with $skipErrors error(s)"
    $failed = $true
  } else {
    Write-Message "no removed skip mechanism found."
  }

  # --- nix file structure ---
  Write-Message "--- nix file structure ---"
  $nfsErrors = 0

  $nixSearchDirs = @(
    (Join-Path -Path $r -ChildPath 'src'),
    (Join-Path -Path $r -ChildPath 'tests')
  )
  $nixFiles = @()
  foreach ($dir in $nixSearchDirs) {
    if (Test-Path -LiteralPath $dir) {
      $nixFiles += Get-ChildItem -Path $dir -Recurse -Include '*.nix' |
        Where-Object { $_.FullName -notmatch '[\/](vendor)[\/]' } |
        Select-GitIgnored
    }
  }

  foreach ($f in $nixFiles) {
    $fullPath = $f  # WHY: $f is a string from Select-GitIgnored, not a FileInfo object
    # Pattern 1: <name>.nix alongside <name>/ directory
    $dirPath = [System.IO.Path]::ChangeExtension($fullPath, $null)
    if ($dirPath -and (Test-Path -LiteralPath $dirPath -PathType Container)) {
      Write-ErrorMessage "nix file structure: '$($fullPath.Substring($r.Length + 1))' exists alongside directory '$($dirPath.Substring($r.Length + 1))/' -- move to '$($dirPath.Substring($r.Length + 1))/default.nix' (nix-authoring.instructions.md)"
      $nfsErrors++
    }

    # Pattern 2: <name>/<name>.nix (should be default.nix)
    $baseName = [System.IO.Path]::GetFileNameWithoutExtension($fullPath)
    $parentName = Split-Path -Leaf (Split-Path -Parent $fullPath)
    if ($baseName -eq $parentName) {
      Write-ErrorMessage "nix file structure: '$($fullPath.Substring($r.Length + 1))' has same name as parent directory -- rename to 'default.nix' (nix-authoring.instructions.md)"
      $nfsErrors++
    }
  }

  if ($nfsErrors -gt 0) {
    Write-ErrorMessage "nix file structure check failed with $nfsErrors error(s)"
    $failed = $true
  } else {
    Write-Message "nix file structure passed."
  }

  # Service log-capture pair policy: a captured service stream always goes to its own
  # file, <dir>/stdout.log and <dir>/stderr.log (output-handling.instructions.md).
  # Merging the streams, capturing only one, and discarding one to /dev/null are all
  # prohibited, on every host.
  # WHY the narrow scope: this targets SERVICE capture points only -- launchd/systemd
  # capture directives and the wrappers that redirect a service's output. Ad-hoc
  # `2>$null`/`2>/dev/null` on a single command is the suppression-audit concern (step 11).
  Write-Message "--- log capture pair policy ---"
  $lcpErrors = 0
  # POSIX roots: the whole tracked repo (git ls-files | filter_gitignored,
  # 12-repo-policy-pattern.sh:494), extension-narrowed by _lcp_ext_re (.sh:484)
  # and filtered by _policy_scan_target (.sh:310-324: vendor, src/secrets,
  # tests/fixtures, self twins). Scanning $r gives the same roots, so a capture
  # point under scripts/ is caught like one under src/; Select-GitIgnored
  # applies the gitignore filter on top.
  $lcpSearchDirs = @($r)
  $lcpFiles = @()
  foreach ($dir in $lcpSearchDirs) {
    if (Test-Path -LiteralPath $dir) {
      # Scope excludes test fixtures, which deliberately hold violation samples.
      # ref: allow-and-deny-lists.instructions.md#B6 -- structural invariants; vendored and secret files are separate concerns
      $lcpFiles += Get-ChildItem -LiteralPath $dir -Recurse -Include '*.nix', '*.sh', '*.ps1', '*.psm1', '*.yml' |
        Where-Object { $_.FullName -notmatch '(^|[\\\/])(vendor|secrets|tests[\\\/]fixtures)([\\\/]|$)' } |
        Select-GitIgnored
    }
  }

  $lcpDiscardPattern = '(StandardOutPath|StandardErrorPath|StandardOutput|StandardError)\s*=\s*"/dev/null"'
  # WHY one read per file instead of two Select-String calls plus a -Raw read:
  # the .sh twin batches this family into a single awk pass, and one Get-Content
  # matches that cost while preserving per-file, per-rule report order.
  foreach ($f in $lcpFiles) {
    # Exclude this check's own twins: their source contains the literal pattern text.
    if ((Split-Path -Leaf $f) -in ($allStepLeaves + $allStepShLeaves)) { continue }  # WHY: $f is a string from Select-GitIgnored, not a FileInfo object
    $lcpRel = $f.Substring($r.Length + 1) -replace '\\', '/'

    $lcpLines = @(Get-Content -LiteralPath $f)

    # Rule 1: no capture directive may discard a stream. One finding per matching
    # line, matching Select-String's one-MatchInfo-per-line emission.
    for ($lcpI = 0; $lcpI -lt $lcpLines.Count; $lcpI++) {
      if ($lcpLines[$lcpI] -match $lcpDiscardPattern) {
        Write-ErrorMessage "log capture pair: '$lcpRel`:$($lcpI + 1)' discards a stream to /dev/null; capture stdout.log and stderr.log instead (output-handling.instructions.md)"
        $lcpErrors++
      }
    }

    # Rule 2: no merged-stream redirection. Literal '*>>' substring, the same
    # search Select-String -SimpleMatch and the POSIX twin's index($0, "*>>") do,
    # one finding per line.
    for ($lcpI = 0; $lcpI -lt $lcpLines.Count; $lcpI++) {
      if ($lcpLines[$lcpI].Contains('*>>')) {
        Write-ErrorMessage "log capture pair: '$lcpRel`:$($lcpI + 1)' merges stdout and stderr; use 1>> and 2>> into stdout.log and stderr.log"
        $lcpErrors++
      }
    }

    # Rule 3: capture is both-or-neither per file, per directive family.
    # WHY boolean presence: a file may own several services, so only the lone-stream case
    # is a violation -- with one stream captured and the other discarded, the discarded
    # stream lands in whatever the platform default is.
    # Presence over the whole file, derived from the same read; joining with LF
    # keeps every -match pattern equivalent to the old -Raw read.
    $lcpRaw = $lcpLines -join "`n"
    if (($lcpRaw -match 'StandardOutPath') -ne ($lcpRaw -match 'StandardErrorPath')) {
      Write-ErrorMessage "log capture pair: '$lcpRel' declares only one of StandardOutPath/StandardErrorPath; declare both or neither"
      $lcpErrors++
    }
    if (($lcpRaw -match 'StandardOutput\s*=') -ne ($lcpRaw -match 'StandardError\s*=')) {
      Write-ErrorMessage "log capture pair: '$lcpRel' declares only one of StandardOutput/StandardError; declare both or neither"
      $lcpErrors++
    }
  }

  if ($lcpErrors -gt 0) {
    Write-ErrorMessage "log capture pair policy check failed with $lcpErrors error(s)"
    $failed = $true
  } else {
    Write-Message "log capture pair policy passed."
  }

  # A repo-local .envrc is banned outright: direnv would inject a devShell env
  # into every shell entering the tree, and once the store closure is garbage
  # collected that env points at dead paths (builds and links fail). The scan
  # walks the working tree because .envrc is gitignored, so a git-tracked-file
  # list can never see it.
  # ref: allow-and-deny-lists.instructions.md#A14 -- .envrc ban
  Write-Message "--- envrc ban policy ---"
  $envrcErrors = 0

  $envrcOffenders = @(if ($HasArgs) {
    @($PositionalArgs | Where-Object { (Split-Path -Leaf $_) -eq '.envrc' })
  } else {
    @(Get-ChildItem -Path $r -Recurse -Force -File -Filter '.envrc' |
        Where-Object { $_.FullName -notmatch '[\\/]\.git[\\/]' -and $_.FullName -notmatch '[\\/]vendor[\\/]' } |
        ForEach-Object { [IO.Path]::GetRelativePath($r, $_.FullName) })
  })

  foreach ($envrcOffender in $envrcOffenders) {
    $envrcErrors++
    Write-ErrorMessage "envrc ban: '$envrcOffender' exists; delete it (a repo-local .envrc would inject a devShell env at cd; see allow-and-deny-lists.instructions.md)"
  }

  if ($envrcErrors -gt 0) {
    Write-ErrorMessage "envrc ban policy check failed with $envrcErrors error(s)"
    $failed = $true
  } else {
    Write-Message "envrc ban policy passed."
  }

  # A prompt template is expanded by a substituter that understands only $1, $2,
  # $@, $ARGUMENTS, ${N:-default}, and ${@:N}. A template without a slot silently
  # discards everything typed after the command name.
  # ref: allow-and-deny-lists.instructions.md#C5 -- pattern literals live in this file
  Write-Message "--- prompt template contract ---"
  $ptDirs = @('.agents/prompts', 'src/users/default/agents/prompts')
  $ptFiles = @(if ($HasArgs) {
      @($PositionalArgs | Where-Object {
          $ptNorm = $_ -replace '\\', '/'
          # Prefix match, mirroring filter_scoped_files in check-lib.sh: a scoped run
          # accepts any file nested under a scanned directory.
          $ptInScope = $false
          foreach ($ptDir in $ptDirs) {
            if ($ptNorm.StartsWith("$ptDir/", [StringComparison]::Ordinal)) { $ptInScope = $true; break }
          }
          $ptInScope -and ((Split-Path -Leaf $ptNorm) -like '*.md')
        } | Where-Object { Test-Path -LiteralPath (Join-Path $r $_) } |
        ForEach-Object { Get-Item -LiteralPath (Join-Path $r $_) })
    } else {
      @($ptDirs | ForEach-Object { Get-ChildItem -LiteralPath (Join-Path $r $_) -Filter '*.md' -File -Recurse })
    })
  $ptErrors = 0
  if (-not $HasArgs -and $ptFiles.Count -eq 0) {
    $ptErrors++
    Write-ErrorMessage "no prompt templates found under .agents/prompts or src/users/default/agents/prompts"
  }
  foreach ($pt in $ptFiles) {
    $ptText = Get-Content -Raw -LiteralPath $pt.FullName
    if ($ptText -match '\$\{input:') {
      $ptErrors++
      Write-ErrorMessage "$($pt.FullName): VS Code input variable cannot expand; use a positional slot"
    }
    if ($ptText -notmatch '\$(ARGUMENTS|@|\d)|\$\{\d+:-') {
      $ptErrors++
      Write-ErrorMessage "$($pt.FullName): no argument slot; text typed after the command is discarded"
    }
  }

  $ptPolicy = Join-Path $r 'src/users/default/agents/instructions/standing-orders.instructions.md'
  if ((Test-Path -LiteralPath $ptPolicy) -and
    (Select-String -LiteralPath $ptPolicy -Pattern 'child-prompt-block:begin' -SimpleMatch -Quiet) -and
    -not (Select-String -LiteralPath $ptPolicy -Pattern 'child-prompt-block:end' -SimpleMatch -Quiet)) {
    $ptErrors++
    Write-ErrorMessage "standing-orders.instructions.md: child-prompt-block markers are unbalanced"
  }
  if ($ptErrors -gt 0) {
    Write-ErrorMessage "prompt template contract failed with $ptErrors error(s)"
    $failed = $true
  } else {
    Write-Message "prompt template contract passed."
  }

  # Python interpreter policy: Python sources use the plain `python` entry
  # point, and a future annotations import needs a reason on its own line.
  Write-Message "--- python interpreter policy ---"
  $pyErrors = 0
  $pyExcluded = @($selfLeaf, $selfShLeaf) + $allStepLeaves + $allStepShLeaves
  $pyCandidates = @(if ($HasArgs) {
      @($PositionalArgs)
    } else {
      @(git ls-files | Select-GitIgnored)
    })
  # WHY: List rather than += on an array: a repo-wide candidate set is large.
  $pySources = [System.Collections.Generic.List[string]]::new()
  foreach ($pyCandidate in $pyCandidates) {
    $pyNorm = $pyCandidate -replace '\\', '/'
    if ($pyNorm -match '(^|/)(vendor|src/secrets|tests/fixtures)(/|$)' -or $pyNorm -match '\.md$') { continue }
    $pyLeaf = Split-Path -Leaf $pyNorm
    if ($pyLeaf -in $pyExcluded) { continue }
    $pyFull = if ([IO.Path]::IsPathRooted($pyCandidate)) { $pyCandidate } else { Join-Path $r $pyCandidate }
    if (-not (Test-Path -LiteralPath $pyFull -PathType Leaf)) { continue }
    if ($pyLeaf -like '*.py') { $pySources.Add($pyFull); continue }
    if ($pyLeaf -like '*.*') { continue }
    # WHY: extensionless scripts are Python sources only when they start with
    # a Python shebang; other extensionless files are shell or data files.
    $pyFirst = Get-Content -LiteralPath $pyFull -TotalCount 1
    if ($pyFirst -match '^#!.*python') { $pySources.Add($pyFull) }
  }

  foreach ($pySource in $pySources) {
    $pyRel = if ($pySource.StartsWith($r, [StringComparison]::Ordinal)) {
      ([IO.Path]::GetRelativePath($r, $pySource) -replace '\\', '/')
    } else {
      ($pySource -replace '\\', '/')
    }
    $pyLines = @(Get-Content -LiteralPath $pySource)
    for ($pyI = 0; $pyI -lt $pyLines.Count; $pyI++) {
      $pyLine = $pyLines[$pyI]
      $pyLoc = "$pyRel`:$($pyI + 1)"
      if ($pyLine -match '^#!.*env\s+python3([^A-Za-z0-9_]|$)') {
        Write-ErrorMessage "python interpreter policy: '$pyLoc' uses a python3 shebang; use '#!/usr/bin/env python'"
        $pyErrors++
      } elseif ($pyLine -match '^\s*from\s+__future__\s+import\s+annotations([^A-Za-z0-9_]|$)' -and $pyLine -notmatch '# WHY:') {
        Write-ErrorMessage "python interpreter policy: '$pyLoc' imports annotations from __future__ without a '# WHY:' reason; remove the import or name the forward reference"
        $pyErrors++
      }
    }
  }

  if ($pyErrors -gt 0) {
    Write-ErrorMessage "python interpreter policy check failed with $pyErrors error(s)"
    $failed = $true
  } else {
    Write-Message "python interpreter policy passed."
  }

  # Project instructions cite project-scope bundles. One stale path proves the
  # split regressed, so the scan reads every instruction in both modes.
  Write-Message "--- instruction skill scope ---"
  $issErrors = 0
  $issDir = Join-Path $r '.agents\instructions'
  $issFiles = @()
  if (Test-Path -LiteralPath $issDir -PathType Container) {
    $issFiles = @(Get-ChildItem -LiteralPath $issDir -File -Filter '*.md' | Select-GitIgnored)
  }
  $issPattern = [regex]::Escape('src/users/default/agents/skills/')
  foreach ($issFile in $issFiles) {
    $issRel = $issFile.Substring($r.Length + 1) -replace '\\', '/'
    $issLines = @(Get-Content -LiteralPath $issFile)
    for ($issI = 0; $issI -lt $issLines.Count; $issI++) {
      if ($issLines[$issI] -match $issPattern) {
        Write-ErrorMessage "instruction skill scope: '$issRel`:$($issI + 1)' references src/users/default/agents/skills/; use .agents/skills/ instead (agents-and-skills.instructions.md)"
        $issErrors++
      }
    }
  }
  if ($issErrors -gt 0) {
    Write-ErrorMessage "instruction skill scope check failed with $issErrors error(s)"
    $failed = $true
  } else {
    Write-Message "instruction skill scope passed."
  }

  # Artifact provisioning under src/scripts/agents uses pkgs.fetchurl with an
  # SRI pin, so a fetch or hash failure breaks the build before activation.
  # There are no exemptions.
  Write-Message "--- curl provisioning policy ---"
  $cpErrors = 0
  $cpCandidates = @()
  if ($HasArgs) {
    foreach ($cpArg in @($PositionalArgs)) {
      $cpNormArg = ($cpArg -replace '\\', '/')
      if ($cpNormArg -like 'src/scripts/agents/*.sh') { $cpCandidates += $cpArg }
    }
  } else {
    $cpCandidates = @(git ls-files -- 'src/scripts/agents/*.sh' | Select-GitIgnored)
  }
  foreach ($cpCandidate in $cpCandidates) {
    $cpRel = if ([IO.Path]::IsPathRooted($cpCandidate)) {
      ([IO.Path]::GetRelativePath($r, $cpCandidate) -replace '\\', '/')
    } else {
      ($cpCandidate -replace '\\', '/')
    }
    $cpFull = if ([IO.Path]::IsPathRooted($cpCandidate)) { $cpCandidate } else { Join-Path $r $cpCandidate }
    if (-not (Test-Path -LiteralPath $cpFull -PathType Leaf)) { continue }
    $cpLines = @(Get-Content -LiteralPath $cpFull)
    for ($cpI = 0; $cpI -lt $cpLines.Count; $cpI++) {
      $cpLine = $cpLines[$cpI]
      if ($cpLine -match '^\s*#') { continue }
      $cpTokens = @([regex]::Split($cpLine, '[\s;|&()"${}]+') | Where-Object { $_ -and $_ -match 'curl' })
      if ($cpTokens.Count -gt 0) {
        $cpErrors++
        Write-ErrorMessage "curl provisioning: '$cpRel`:$($cpI + 1)' invokes curl in src/scripts/agents/; use pkgs.fetchurl with a pinned SRI hash in src/lockfiles/lockfile.json (nix-authoring.instructions.md)"
      }
    }
  }
  if ($cpErrors -gt 0) {
    Write-ErrorMessage "curl provisioning policy check failed with $cpErrors error(s)"
    $failed = $true
  } else {
    Write-Message "curl provisioning policy passed."
  }

  # Repository-owned YAML uses .yml. .sops.yaml is the required exception; any
  # other upstream-default .yaml must carry a `# WHY:` line in the file itself.
  Write-Message "--- yaml extension policy ---"
  $yeErrors = 0
  $yeCandidates = @(if ($HasArgs) {
    @($PositionalArgs | Where-Object { $_ -like '*.yaml' })
  } else {
    @(git ls-files -- '*.yaml' | Select-GitIgnored)
  })
  foreach ($yeCandidate in $yeCandidates) {
    $yeFull = if ([IO.Path]::IsPathRooted($yeCandidate)) { $yeCandidate } else { Join-Path $r $yeCandidate }
    if (-not (Test-Path -LiteralPath $yeFull -PathType Leaf)) { continue }
    if ((Split-Path -Leaf $yeFull) -eq '.sops.yaml') { continue }
    $yeContent = Get-Content -LiteralPath $yeFull -Raw
    if ($yeContent -notmatch '(?m)^\s*# WHY:') {
      $yeErrors++
      Write-ErrorMessage "yaml extension policy: '$yeCandidate' is repo-owned .yaml; rename to .yml or add a # WHY: exception comment"
    }
  }
  if ($yeErrors -gt 0) {
    Write-ErrorMessage "yaml extension policy check failed with $yeErrors error(s)"
    $failed = $true
  } else {
    Write-Message "yaml extension policy passed."
  }

    Write-Message "--- fixture shape policy ---"
    $fxErrors = 0
    $fxCandidates = if ($HasArgs) { $PositionalArgs } else { @(git ls-files 'tests/fixtures/*' | Select-GitIgnored) }
    foreach ($fxCandidate in $fxCandidates) {
        $fxNorm = $fxCandidate -replace '\\', '/'
        if ($fxNorm -notmatch '^tests/fixtures/') { continue }
        $fxLeaf = Split-Path -Leaf $fxNorm
        if ($fxLeaf -match '=') {
            Write-ErrorMessage "$fxNorm`: fixture name contains '=', which awk reads as a variable assignment; generate it at runtime instead"
            $fxErrors++
        }
        $fxFull = if ([IO.Path]::IsPathRooted($fxCandidate)) { $fxCandidate } else { Join-Path $r $fxCandidate }
        if (Test-Path -LiteralPath $fxFull -PathType Leaf) {
            $fxFirst = Get-Content -LiteralPath $fxFull -TotalCount 1
            if ($fxFirst -cmatch '/Users/|/home/') {
                Write-ErrorMessage "$fxNorm`: fixture contains an absolute home path; store a repo-relative form"
                $fxErrors++
            }
        }
    }
    if ($fxErrors -gt 0) {
        Write-ErrorMessage "fixture shape policy check failed with $fxErrors error(s)"
        $failed = $true
    } else {
        Write-Message "fixture shape policy passed."
    }

  if ($failed) {
    Write-ErrorMessage "repository policy (pattern-based) check failed"
    return $false
  }

  Write-Message "repository policy (pattern-based) passed."
  return $true
}

Register-StepToolManifest -Id "repo-policy-pattern" -Tool "git"
