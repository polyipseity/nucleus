<#
.SYNOPSIS
  Converges the Windows user language list to en-US plus zh-HK Cangjie.

.DESCRIPTION
  Ensures the current user's Windows language/input list contains exactly
  English (United States) and Chinese (Traditional, Hong Kong SAR) with the
  Microsoft ChangJie (Cangjie) input method.  The step is idempotent: when the
  current list already matches the desired state, Set-WinUserLanguageList is
  not called, so a re-run does not rewrite an already-correct list.

  Desired input sources (mirrors MacBook defaults.nix inputMethods and NixOS
  fcitx5 Cangjie 5):
    - en-US keyboard (0409:00000409)
    - zh-Hant-HK with Microsoft ChangJie IME

  The zh-Hant-HK ChangJie InputMethodTip is
  0C04:{531FDEBF-9B4C-4A43-A2AA-960E8FCDC732}{4BDF9F03-C7D3-11D4-B2AB-0080C882687E}.
  Evidence: Microsoft "Default input profiles (input locales) in Windows"
  (language tag zh-Hant-HK, locale 0x0C04) and the Microsoft ChangJie IME TIP
  CLSID {531FDEBF-9B4C-4A43-A2AA-960E8FCDC732} with ChangJie profile
  {4BDF9F03-C7D3-11D4-B2AB-0080C882687E} (Quick uses profile
  {6024B45F-5C54-11D4-B921-0080C882687E}, not selected here).

  # WHY: Win+Space is the Windows input-source switch key because Windows
  # reserves it at the OS level; Ctrl+Space cannot be made the system-wide
  # switcher without third-party tooling. This is the single accepted
  # deviation from the Ctrl+Space input-source parity used on macOS and NixOS.

.PARAMETER Enabled
  When true, converge the user language list. When false, skip.

.EXAMPLE
  Sync-WinUserLanguageList -Enabled:$true
#>

function Get-DesiredWinUserLanguageList {
  <#
  .SYNOPSIS
    Returns the desired WinUserLanguage list: en-US plus zh-Hant-HK Cangjie.
  .DESCRIPTION
    Builds the list with New-WinUserLanguageList so the objects have the shape
    Set-WinUserLanguageList expects. The zh-Hant-HK entry is narrowed to the
    ChangJie IME tip only; other default tips for the locale are removed.
    The returned collection is a typed generic List[T] matching the
    WinUserLanguage element type so Set-WinUserLanguageList accepts it.
  #>
  [CmdletBinding()]
  [OutputType([System.Collections.IList])]
  param()

  $enItems = @(New-WinUserLanguageList -Language 'en-US')
  $zhItems = @(New-WinUserLanguageList -Language 'zh-Hant-HK')
  $zhLanguage = $zhItems[0]
  $zhLanguage.InputMethodTips.Clear()
  # Microsoft ChangJie IME for zh-Hant-HK (0C04). See module .DESCRIPTION for
  # evidence and the reason Quick ({6024B45F-...}) is not selected.
  $null = $zhLanguage.InputMethodTips.Add('0C04:{531FDEBF-9B4C-4A43-A2AA-960E8FCDC732}{4BDF9F03-C7D3-11D4-B2AB-0080C882687E}') # check-suppress:suppression_doc: List.Add returns index, intentionally discarded.

  $desiredItems = @($enItems[0], $zhLanguage)
  $itemType = $desiredItems[0].GetType()
  # PSCustomObject/PSObject mocks cannot be added to List[PSCustomObject]
  # via .Add() in pwsh; fall back to List[object] for test doubles while
  # keeping the typed List[T] for real WinUserLanguage objects on Windows.
  $listItemType = if (
    $itemType -eq [System.Management.Automation.PSCustomObject] -or
    $itemType -eq [System.Management.Automation.PSObject]
  ) { [object] } else { $itemType }
  $typedList = [System.Activator]::CreateInstance(
    [System.Collections.Generic.List``1].MakeGenericType($listItemType)
  )
  foreach ($item in $desiredItems) {
    $null = $typedList.Add($item) # check-suppress:suppression_doc: List.Add returns index, intentionally discarded.
  }
  $PSCmdlet.WriteObject($typedList, $false)
  return
}

function Test-WinUserLanguageListMatch {
  <#
  .SYNOPSIS
    Tests whether the current language list matches the desired language list.
  .DESCRIPTION
    Compares language tags and ordered input method tips. The comparison is
    order-sensitive for both languages and tips so "already correct" means the
    list does not need rewriting.
  #>
  [CmdletBinding()]
  [OutputType([bool])]
  param(
    [Parameter(Mandatory = $true)]
    [AllowEmptyCollection()]
    [object[]]$Current,

    [Parameter(Mandatory = $true)]
    [AllowEmptyCollection()]
    [object[]]$Desired
  )

  if ($Current.Count -ne $Desired.Count) {
    return $false
  }

  for ($i = 0; $i -lt $Desired.Count; $i++) {
    $currentLanguage = $Current[$i]
    $desiredLanguage = $Desired[$i]

    if ([string]$currentLanguage.LanguageTag -ne [string]$desiredLanguage.LanguageTag) {
      return $false
    }

    $currentTips = @($currentLanguage.InputMethodTips)
    $desiredTips = @($desiredLanguage.InputMethodTips)
    if ($currentTips.Count -ne $desiredTips.Count) {
      return $false
    }

    for ($j = 0; $j -lt $desiredTips.Count; $j++) {
      if ([string]$currentTips[$j] -ne [string]$desiredTips[$j]) {
        return $false
      }
    }
  }

  return $true
}

function Sync-WinUserLanguageList {
  [CmdletBinding()]
  param(
    [Parameter(Mandatory = $true)]
    [bool]$Enabled
  )

  if (-not $Enabled) {
    return
  }

  $desiredList = Get-DesiredWinUserLanguageList
  $desired = @($desiredList)
  $current = @(Get-WinUserLanguageList)

  if (Test-WinUserLanguageListMatch -Current $current -Desired $desired) {
    Write-NucleusInfo -CommandName 'input-language' 'WinUserLanguageList already matches en-US + zh-Hant-HK Cangjie'
    return
  }

  Set-WinUserLanguageList -LanguageList $desiredList -Force
  Write-NucleusInfo -CommandName 'input-language' 'set WinUserLanguageList to en-US + zh-Hant-HK Cangjie'
}
