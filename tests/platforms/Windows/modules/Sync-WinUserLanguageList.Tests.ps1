<#
.SYNOPSIS
    Pester coverage for the Windows user language/input list convergence module.
.DESCRIPTION
    Verifies Sync-WinUserLanguageList converges the current user's Windows
    language list to en-US plus zh-Hant-HK Microsoft ChangJie (Cangjie).
    Covers the idempotent no-op case (already-correct list must not be
    rewritten), convergence when the list is missing or wrong, and the
    -Enabled:$false skip path. Windows International cmdlets are mocked so the
    suite runs on macOS pwsh without the International module.
.NOTES
    Environment variables: (none)
    Exit codes: 0 on success; 1 on failure
#>

Describe 'Sync-WinUserLanguageList' {
    BeforeAll {
        $script:moduleRoot = Join-Path -Path $PSScriptRoot -ChildPath '..\..\..\..\src\platforms\Windows\modules'
        Import-Module (Join-Path -Path $script:moduleRoot -ChildPath 'Format-NucleusOutput.psm1') -Force

        # Windows International cmdlets are not present on macOS pwsh; define
        # stubs so Pester -Mock can intercept them before the module is loaded.
        # Param blocks are required so Pester ParameterFilter can bind named args.
        function global:Get-WinUserLanguageList { param() throw 'stub; mock in tests' }
        function global:Set-WinUserLanguageList { param($LanguageList, [switch]$Force) $null = $LanguageList, $Force; throw 'stub; mock in tests' }
        function global:New-WinUserLanguageList { param([string]$Language) $null = $Language; throw 'stub; mock in tests' }

        . (Join-Path -Path $script:moduleRoot -ChildPath 'user\Sync-WinUserLanguageList.ps1')

        $script:EnUsTip = '0409:00000409'
        $script:ZhHkCangjieTip = '0C04:{531FDEBF-9B4C-4A43-A2AA-960E8FCDC732}{4BDF9F03-C7D3-11D4-B2AB-0080C882687E}'

        function script:New-MockLanguage {
            param(
                [Parameter(Mandatory = $true)][string]$LanguageTag,
                [string[]]$InputMethodTips = @()
            )
            $tips = [System.Collections.Generic.List[string]]::new()
            foreach ($tip in $InputMethodTips) {
                $null = $tips.Add($tip) # check-suppress:suppression_doc: List.Add returns index, intentionally discarded in test helper.
            }
            return [pscustomobject]@{
                LanguageTag      = $LanguageTag
                InputMethodTips  = $tips
            }
        }

        function script:New-MockLanguageList {
            param([Parameter(Mandatory = $true)][object[]]$Languages)
            $list = [System.Collections.Generic.List[object]]::new()
            foreach ($language in $Languages) {
                $null = $list.Add($language) # check-suppress:suppression_doc: List.Add returns index, intentionally discarded in test helper.
            }
            # Emit items like the real New-WinUserLanguageList cmdlet does.
            $list
        }
    }

    BeforeEach {
        Mock Write-NucleusInfo {}

        Mock New-WinUserLanguageList {
            param([string]$Language)
            switch ($Language) {
                'en-US' {
                    $items = @(script:New-MockLanguageList -Languages @(
                        (script:New-MockLanguage -LanguageTag 'en-US' -InputMethodTips @($script:EnUsTip))
                    ))
                }
                'zh-Hant-HK' {
                    $items = @(script:New-MockLanguageList -Languages @(
                        (script:New-MockLanguage -LanguageTag 'zh-Hant-HK' -InputMethodTips @($script:ZhHkCangjieTip))
                    ))
                }
                default {
                    $items = @(script:New-MockLanguageList -Languages @(
                        (script:New-MockLanguage -LanguageTag $Language)
                    ))
                }
            }
            foreach ($item in $items) { $item }
        }
    }

    Context 'when the language list already matches' {
        It 'does not call Set-WinUserLanguageList' {
            Mock Get-WinUserLanguageList {
                return @(
                    (script:New-MockLanguage -LanguageTag 'en-US' -InputMethodTips @($script:EnUsTip))
                    (script:New-MockLanguage -LanguageTag 'zh-Hant-HK' -InputMethodTips @($script:ZhHkCangjieTip))
                )
            }
            Mock Set-WinUserLanguageList {}

            Sync-WinUserLanguageList -Enabled:$true

            Should -Invoke Set-WinUserLanguageList -Times 0 -Exactly
        }
    }

    Context 'when the language list is missing or wrong' {
        It 'sets the desired list when zh-Hant-HK Cangjie is missing' {
            Mock Get-WinUserLanguageList {
                return @(
                    (script:New-MockLanguage -LanguageTag 'en-US' -InputMethodTips @($script:EnUsTip))
                )
            }
            Mock Set-WinUserLanguageList {}

            Sync-WinUserLanguageList -Enabled:$true

            Should -Invoke Set-WinUserLanguageList -Times 1 -Exactly -ParameterFilter {
                $LanguageList.Count -eq 2 -and
                [string]$LanguageList[0].LanguageTag -eq 'en-US' -and
                [string]$LanguageList[1].LanguageTag -eq 'zh-Hant-HK' -and
                @($LanguageList[1].InputMethodTips).Count -eq 1 -and
                [string]$LanguageList[1].InputMethodTips[0] -eq '0C04:{531FDEBF-9B4C-4A43-A2AA-960E8FCDC732}{4BDF9F03-C7D3-11D4-B2AB-0080C882687E}'
            }
        }

        It 'sets the desired list when zh-Hant-HK has the wrong input method tip' {
            Mock Get-WinUserLanguageList {
                return @(
                    (script:New-MockLanguage -LanguageTag 'en-US' -InputMethodTips @($script:EnUsTip))
                    (script:New-MockLanguage -LanguageTag 'zh-Hant-HK' -InputMethodTips @('0C04:{531FDEBF-9B4C-4A43-A2AA-960E8FCDC732}{6024B45F-5C54-11D4-B921-0080C882687E}'))
                )
            }
            Mock Set-WinUserLanguageList {}

            Sync-WinUserLanguageList -Enabled:$true

            Should -Invoke Set-WinUserLanguageList -Times 1 -Exactly
        }

        It 'sets the desired list when the language order is wrong' {
            Mock Get-WinUserLanguageList {
                return @(
                    (script:New-MockLanguage -LanguageTag 'zh-Hant-HK' -InputMethodTips @($script:ZhHkCangjieTip))
                    (script:New-MockLanguage -LanguageTag 'en-US' -InputMethodTips @($script:EnUsTip))
                )
            }
            Mock Set-WinUserLanguageList {}

            Sync-WinUserLanguageList -Enabled:$true

            Should -Invoke Set-WinUserLanguageList -Times 1 -Exactly
        }
    }

    Context 'when disabled' {
        It 'does not read or write the language list' {
            Mock Get-WinUserLanguageList {}
            Mock Set-WinUserLanguageList {}

            Sync-WinUserLanguageList -Enabled:$false

            Should -Invoke Get-WinUserLanguageList -Times 0 -Exactly
            Should -Invoke Set-WinUserLanguageList -Times 0 -Exactly
        }
    }
}
