<#
.SYNOPSIS
  Pester tests for the early privilege probe in the Windows apply entry point.

.DESCRIPTION
  The unelevated branch must re-launch through RunAs before the entry point
  imports helper modules or converges any state. These tests read apply.ps1 as
  source, because the probe cannot run unelevated on a Windows CI host.
#>

BeforeAll {
  $script:ApplyPath = Join-Path -Path $PSScriptRoot -ChildPath '../../../../src/hosts/Windows/apply.ps1'
  $script:Lines = @(Get-Content -LiteralPath $script:ApplyPath)

  function Find-Line {
    param([Parameter(Mandatory)][string]$Pattern)
    for ($i = 0; $i -lt $script:Lines.Count; $i++) {
      if ($script:Lines[$i].Contains($Pattern)) { return $i }
    }
    return -1
  }
}

Describe 'apply.ps1 privilege probe order' {
  It 'parses the entry point' {
    $tokens = $null
    $errors = $null
    $null = [System.Management.Automation.Language.Parser]::ParseFile($script:ApplyPath, [ref]$tokens, [ref]$errors)
    $errors.Count | Should -Be 0
  }

  It 'handles help before requesting elevation' {
    $help = Find-Line 'if ($Help) { Get-Help $PSCommandPath -Detailed; return }'
    $elevation = Find-Line 'if (-not $Elevated) {'
    $help | Should -BeGreaterOrEqual 0
    $elevation | Should -BeGreaterThan $help
  }

  It 'rejects an already-elevated caller before requesting elevation' {
    $admin = Find-Line '$isAdmin = [Security.Principal.WindowsPrincipal]'
    $elevation = Find-Line 'if (-not $Elevated) {'
    $admin | Should -BeGreaterOrEqual 0
    $admin | Should -BeLessThan $elevation
  }

  It 'requests elevation before importing helper modules' {
    $elevation = Find-Line 'if (-not $Elevated) {'
    $module = Find-Line 'Import-Module (Join-Path -Path $resolvedModuleDir -ChildPath "Format-NucleusOutput.psm1")'
    $elevation | Should -BeGreaterOrEqual 0
    $module | Should -BeGreaterThan $elevation
  }

  It 'requests elevation before the first state-changing command' {
    $elevation = Find-Line 'if (-not $Elevated) {'
    $mutations = @()
    for ($i = 0; $i -lt $elevation; $i++) {
      if ($script:Lines[$i] -match '^\s*(Set-Content|New-Item|Remove-Item|Copy-Item|Move-Item|SetEnvironmentVariable)\b') {
        $mutations += "$($i + 1): $($script:Lines[$i].Trim())"
      }
    }
    $mutations.Count | Should -Be 0
  }
}
